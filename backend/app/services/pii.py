"""PII (personally identifiable information) redaction.

Redacts sensitive entities from text before it is sent to any model provider,
so customer PII never leaves the service in a prompt, a completion, or a log.
See PLAN.md section 12 ("PII in prompts/logs").

The redactor is regex-driven and dependency-free.  When the optional
``presidio`` package is installed its detections are merged in for better
recognition; the module degrades gracefully when it is absent.

Public API
----------
redact_pii(text) -> (redacted_text, records)
unredact_pii(text, records) -> original_text

A *record* is a dict with ``entity_type``, ``start``, ``end`` (positions in
the **original** text), ``replacement`` (the placeholder inserted) and
``original`` (the original PII value, kept only so ``unredact_pii`` can
restore it for authorised display).
"""

from __future__ import annotations

import logging
import re
from typing import Any, TypedDict

logger = logging.getLogger(__name__)


class _Match(TypedDict):
    """A detected PII span before a replacement placeholder is chosen."""

    entity_type: str
    start: int
    end: int
    original: str


class Record(TypedDict):
    """One redaction record: entity, span, placeholder, and original value."""

    entity_type: str
    start: int
    end: int
    replacement: str
    original: str

# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #

# Placeholder inserted for each entity type.  Bracketed so the placeholder can
# never be mistaken for a real value and is easy to spot in logs / audits.
_REPLACEMENT: dict[str, str] = {
    "EMAIL_ADDRESS": "[EMAIL_ADDRESS]",
    "PHONE_NUMBER": "[PHONE_NUMBER]",
    "SSN": "[SSN]",
    "CREDIT_CARD": "[CREDIT_CARD]",
    "IP_ADDRESS": "[IP_ADDRESS]",
    "API_KEY": "[API_KEY]",
    "JWT_TOKEN": "[JWT_TOKEN]",
    "URL_WITH_CREDENTIALS": "[URL_WITH_CREDENTIALS]",
}

ENTITY_TYPES = frozenset(_REPLACEMENT)

# --------------------------------------------------------------------------- #
# regex detectors (dependency-free core)
# --------------------------------------------------------------------------- #

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s\-]?)?(?:\(\d{3}\)|\d{3})[\s\-]?\d{3}[\s\-]?\d{4}(?!\d)"
)
_SSN = re.compile(r"\b\d{3}[\s\-]?\d{2}[\s\-]?\d{4}\b")
# 13-19 digits with optional internal separators; the pattern cannot start or
# end with a separator (trailing space would otherwise be swallowed).
_CC = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
_IP = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
_API_KEY = re.compile(
    r"\b(?:sk|pk|api|ghp|glpat|xoxb|ya29|AIza)[A-Za-z0-9_\-]{16,}\b"
)
_JWT = re.compile(
    r"\b[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"
)
_URL_WITH_CREDENTIALS = re.compile(r"https?://[^\s/@:]+:[^\s/@]+@[^\s/]+")

# (entity_type, compiled pattern) in priority order.  When two matches overlap
# the earlier/longer one wins (see _dedupe).
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL_ADDRESS", _EMAIL),
    ("PHONE_NUMBER", _PHONE),
    ("SSN", _SSN),
    ("CREDIT_CARD", _CC),
    ("IP_ADDRESS", _IP),
    ("API_KEY", _API_KEY),
    ("JWT_TOKEN", _JWT),
    ("URL_WITH_CREDENTIALS", _URL_WITH_CREDENTIALS),
]


# Shared mailboxes (billing@, support@) are company contact points, not a person's data, and
# redacting them breaks answers that quote the knowledge base ("email billing@... with...").
_ROLE_MAILBOXES = frozenset(
    {
        "abuse", "admin", "billing", "contact", "hello", "help", "info", "legal", "noreply",
        "no-reply", "partners", "privacy", "sales", "security", "support",
    }
)


def _luhn_valid(digits: str) -> bool:
    """Luhn mod-10 check for credit-card numbers."""
    total = 0
    for i, ch in enumerate(digits[::-1]):
        d = ord(ch) - 48
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _valid_ip(candidate: str) -> bool:
    """True when every octet is 0-255."""
    parts = candidate.split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part.isdigit():
            return False
        if len(part) > 1 and part[0] == "0":
            # Reject zero-padded octets such as 01.
            return False
        value = int(part)
        if value < 0 or value > 255:
            return False
    return True


def _find_regex_matches(text: str) -> list[_Match]:
    """Return every regex-detected PII match as a record dict."""
    matches: list[_Match] = []
    for entity_type, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            start, end = m.span()
            original = text[start:end]
            if entity_type == "CREDIT_CARD":
                digits = "".join(ch for ch in original if ch.isdigit())
                if not (13 <= len(digits) <= 16) or not _luhn_valid(digits):
                    continue
            if entity_type == "IP_ADDRESS" and not _valid_ip(original):
                continue
            if entity_type == "EMAIL_ADDRESS" and original.split("@")[0].lower() in _ROLE_MAILBOXES:
                continue
            matches.append(
                {
                    "entity_type": entity_type,
                    "start": start,
                    "end": end,
                    "original": original,
                }
            )
    return matches


# --------------------------------------------------------------------------- #
# optional Presidio integration
# --------------------------------------------------------------------------- #

_PRESIDIO_ENTITY_MAP: dict[str, str | None] = {
    "EMAIL_ADDRESS": "EMAIL_ADDRESS",
    "PHONE_NUMBER": "PHONE_NUMBER",
    "US_SSN": "SSN",
    "US_PASSPORT": None,  # not in our taxonomy
    "CREDIT_CARD": "CREDIT_CARD",
    "IP_ADDRESS": "IP_ADDRESS",
    "IBAN_CODE": None,
    "US_DRIVER_LICENSE": None,
    "US_ITIN": None,
}


def _presidio_available() -> bool:
    try:
        import presidio_analyzer  # noqa: F401  (import guard only)
        return True
    except ImportError:
        return False


_analyzer: Any = None
_analyzer_tried: bool = False


def _get_presidio_analyzer() -> Any:
    """Lazily build a single Presidio AnalyzerEngine (cached)."""
    global _analyzer, _analyzer_tried
    if _analyzer_tried:
        return _analyzer
    _analyzer_tried = True
    if not _presidio_available():
        return None
    try:
        from presidio_analyzer import AnalyzerEngine

        _analyzer = AnalyzerEngine()
    except Exception as exc:  # pragma: no cover - depends on optional package
        logger.debug("Presidio AnalyzerEngine initialisation failed: %s", exc)
        _analyzer = None
    return _analyzer


def _find_presidio_matches(text: str) -> list[_Match]:
    """Return Presidio detections mapped to our entity taxonomy."""
    analyzer = _get_presidio_analyzer()
    if analyzer is None:
        return []
    try:
        results = analyzer.analyze(text=text, language="en")
    except Exception as exc:  # pragma: no cover - runtime Presidio failure
        logger.warning("Presidio analysis failed: %s", exc)
        return []
    matches: list[_Match] = []
    for r in results:
        entity_type = _PRESIDIO_ENTITY_MAP.get(r.entity_type)
        if entity_type is None:
            continue
        matches.append(
            {
                "entity_type": entity_type,
                "start": int(r.start),
                "end": int(r.end),
                "original": text[int(r.start) : int(r.end)],
            }
        )
    return matches


# --------------------------------------------------------------------------- #
# overlap resolution
# --------------------------------------------------------------------------- #

def _dedupe(matches: list[_Match]) -> list[_Match]:
    """Drop overlapping matches, keeping the earliest / longest one.

    Matches are sorted by (start asc, length desc) so that when several
    patterns match at the same position the most specific one is kept; any
    later match that overlaps a kept match is discarded.
    """
    ordered = sorted(matches, key=lambda m: (m["start"], -(m["end"] - m["start"])))
    selected: list[_Match] = []
    last_end = -1
    for m in ordered:
        if m["start"] < last_end:
            continue
        selected.append(m)
        last_end = m["end"]
    return selected


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #

def redact_pii(text: str) -> tuple[str, list[Record]]:
    """Return ``(redacted_text, records)``.

    ``records`` describes every PII entity that was replaced, with positions
    referring to the *original* text.  The redacted text is safe to send to a
    model provider or write to a log.
    """
    if not text:
        return text, []

    matches = _find_regex_matches(text)
    matches.extend(_find_presidio_matches(text))
    matches = _dedupe(matches)

    if not matches:
        return text, []

    records: list[Record] = []
    out: list[str] = []
    cursor = 0
    for m in matches:
        entity_type = m["entity_type"]
        start, end = m["start"], m["end"]
        out.append(text[cursor:start])
        replacement = _REPLACEMENT[entity_type]
        out.append(replacement)
        records.append(
            {
                "entity_type": entity_type,
                "start": start,
                "end": end,
                "replacement": replacement,
                "original": m["original"],
            }
        )
        cursor = end
    out.append(text[cursor:])
    return "".join(out), records


def unredact_pii(text: str, records: list[Record]) -> str:
    """Restore the original PII values in ``text`` using ``records``.

    ``text`` is expected to be the output of :func:`redact_pii`.  Records are
    restored in reverse start order so that earlier placeholders are never
    shifted by later restorations.
    """
    if not records:
        return text

    # Position of each replacement inside the redacted text: original start
    # plus the cumulative length delta of every earlier match.
    ordered = sorted(records, key=lambda r: r["start"])
    slots: list[tuple[Record, int, int]] = []  # (record, repl_start, repl_len)
    prefix = 0
    for r in ordered:
        slots.append((r, r["start"] + prefix, len(r["replacement"])))
        prefix += len(r["replacement"]) - (r["end"] - r["start"])

    result = text
    # Restore highest start first: each restoration sits at or after every
    # not-yet-restored slot, so it never shifts a slot we still need to touch.
    for record, p, length in reversed(slots):
        replacement = record["replacement"]
        current = result[p : p + length]
        if current != replacement:
            # Fall back to a search from this position onward.
            idx = result.find(replacement, p)
            if idx == -1:
                continue
            p = idx
        result = result[:p] + record["original"] + result[p + length:]
    return result
