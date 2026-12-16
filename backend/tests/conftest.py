"""Hermetic test environment: providers are always ``fake`` under pytest.

Settings read the repo-root ``.env``, which on a developer machine points the
decision/generation providers at live endpoints with real (or dead) keys. Two
routing tests then made real HTTP calls and failed for environmental reasons
rather than code reasons. Real environment variables take precedence over the
``.env`` files in pydantic-settings, so pinning them here — conftest is loaded
before any test module imports the app — keeps the whole suite offline and
zero-key, exactly as CI runs it.
"""

from __future__ import annotations

import os

for _var in ("DECISION_PROVIDER", "EMBEDDING_PROVIDER", "GENERATION_PROVIDER"):
    os.environ[_var] = "fake"

# Defensive: if anything imported the app before this conftest ran, drop the
# cached settings/provider singletons so the fake pin above takes effect.
try:
    from app.core.config import get_settings
    from app.providers.registry import (
        get_decision_provider,
        get_embedding_provider,
        get_generation_provider,
    )

    get_settings.cache_clear()
    get_decision_provider.cache_clear()
    get_embedding_provider.cache_clear()
    get_generation_provider.cache_clear()
except Exception:  # noqa: BLE001 - conftest must never fail collection over this
    pass
