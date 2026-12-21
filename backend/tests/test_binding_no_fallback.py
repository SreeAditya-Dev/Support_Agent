"""A configured-but-broken model binding fails loudly; it never falls back to .env.

Offline: the database is replaced by a tiny fake whose queries return fixed rows.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.providers import resolver
from app.providers.base import ModelBindingError, ProviderUnavailableError

ORG = uuid4()


class _Result:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def scalars(self) -> list[object]:
        return self._items


class _Db:
    def __init__(self, *items: object) -> None:
        self._items = list(items)

    async def execute(self, *_: object, **__: object) -> _Result:
        return _Result(self._items)


def _binding(purpose: str = "generation") -> SimpleNamespace:
    return SimpleNamespace(
        purpose=purpose,
        model_id="glm-5.3-flash",
        credential_id=uuid4(),
        active=True,
        params={},
        fallback_credential_id=None,
        fallback_model_id=None,
        input_price_per_mtok=None,
        output_price_per_mtok=None,
    )


def _credential(**overrides: object) -> SimpleNamespace:
    base = {
        "id": uuid4(),
        "kind": "openai_compatible",
        "label": "OpenAI-compatible",
        "status": "ok",
        "base_url": "https://llm.example/v1",
        "api_key_ciphertext": "not-a-valid-token",  # cannot be decrypted
        "key_version": 0,
        "extra": {},
        "last_error": None,
    }
    return SimpleNamespace(**{**base, **overrides})


@pytest.fixture(autouse=True)
def _env_must_not_be_used(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def forbidden(purpose: str) -> None:
        calls.append(purpose)

    monkeypatch.setattr(resolver, "_resolve_from_env", forbidden)
    return calls


def _load(monkeypatch: pytest.MonkeyPatch, credential: object | None) -> None:
    async def load(*_: object, **__: object) -> object | None:
        return credential

    monkeypatch.setattr(resolver, "_load_credential", load)


@pytest.mark.parametrize(
    ("credential", "reason"),
    [
        (None, "was deleted"),
        (_credential(status="disabled"), "is disabled"),
        (_credential(), "cannot be read"),
    ],
)
async def test_a_broken_binding_raises_and_never_reaches_the_env_provider(
    monkeypatch: pytest.MonkeyPatch,
    _env_must_not_be_used: list[str],
    credential: object | None,
    reason: str,
) -> None:
    _load(monkeypatch, credential)

    with pytest.raises(ModelBindingError) as excinfo:
        await resolver._resolve_fresh(_Db(_binding()), ORG, "generation")  # type: ignore[arg-type]

    assert "generation model (glm-5.3-flash)" in str(excinfo.value)
    assert reason in str(excinfo.value)
    assert "Admin > Models" in str(excinfo.value)
    assert _env_must_not_be_used == []
    assert isinstance(excinfo.value, ProviderUnavailableError)  # existing handlers still apply


async def test_an_org_with_no_binding_never_gets_a_live_env_provider(
    monkeypatch: pytest.MonkeyPatch, _env_must_not_be_used: list[str]
) -> None:
    monkeypatch.setattr(resolver, "_env_is_live", lambda purpose: True)

    with pytest.raises(ModelBindingError, match="No decision model is configured"):
        await resolver._resolve_fresh(_Db(), ORG, "decision")  # type: ignore[arg-type]

    assert _env_must_not_be_used == []


async def test_an_org_with_no_binding_uses_the_fake_when_the_env_switch_is_fake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resolver, "_env_is_live", lambda purpose: False)

    resolved = await resolver._resolve_fresh(_Db(), ORG, "decision")  # type: ignore[arg-type]

    assert resolved.source == "fake"


async def test_a_purpose_with_no_binding_is_reported_to_the_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resolver, "_env_is_live", lambda purpose: True)

    problems = await resolver.binding_problems(_Db(), ORG)  # type: ignore[arg-type]

    assert {p["purpose"] for p in problems} == {
        "decision", "generation", "embedding", "groundedness"
    }


async def test_a_healthy_binding_resolves_from_the_database(
    monkeypatch: pytest.MonkeyPatch, _env_must_not_be_used: list[str]
) -> None:
    _load(monkeypatch, _credential())
    monkeypatch.setattr(resolver, "_decrypt_credential", lambda credential: ("secret", True))

    resolved = await resolver._resolve_fresh(_Db(_binding()), ORG, "generation")  # type: ignore[arg-type]

    assert resolved.source == "db"
    assert resolved.model_id == "glm-5.3-flash"
    assert _env_must_not_be_used == []


async def test_the_owner_notice_lists_each_unusable_binding_without_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load(monkeypatch, _credential())

    problems = await resolver.binding_problems(_Db(_binding()), ORG)  # type: ignore[arg-type]

    assert problems == [
        {
            "purpose": "generation",
            "model_id": "glm-5.3-flash",
            "provider": "OpenAI-compatible",
            "reason": resolver._UNREADABLE_KEY,
        }
    ]


async def test_a_failed_connection_test_is_reported_too(monkeypatch: pytest.MonkeyPatch) -> None:
    _load(monkeypatch, _credential(status="error", last_error="HTTP 401"))
    monkeypatch.setattr(resolver, "_decrypt_credential", lambda credential: ("secret", True))

    problems = await resolver.binding_problems(_Db(_binding()), ORG)  # type: ignore[arg-type]

    assert "last connection test failed: HTTP 401" in problems[0]["reason"]


async def test_a_working_binding_is_not_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    _load(monkeypatch, _credential())
    monkeypatch.setattr(resolver, "_decrypt_credential", lambda credential: ("secret", True))

    assert await resolver.binding_problems(_Db(_binding()), ORG) == []  # type: ignore[arg-type]


async def test_the_escalation_summary_uses_the_plain_template_not_the_env_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.v1 import tickets

    def env_provider() -> None:
        raise AssertionError("the .env provider must not be used")

    monkeypatch.setattr(tickets, "get_generation_provider", env_provider)
    ticket = SimpleNamespace(subject="Charged twice", body="two charges")

    summary = await tickets._build_escalation_summary(
        ticket,  # type: ignore[arg-type]
        reason="other",
        note=None,
        latest_suggestion_status=None,
        latest_groundedness=None,
        provider=tickets._NoModel(),  # type: ignore[arg-type]
    )

    assert summary == tickets._FALLBACK_SUMMARY
