"""Unit test environment isolation fixtures."""

from __future__ import annotations

import pytest

from playwright_heal import cli

_ISOLATED_ENV_VARS: tuple[str, ...] = (
    "GITHUB_STEP_SUMMARY",
    "GITHUB_TOKEN",
    "GITHUB_REPOSITORY",
    "PLAYWRIGHT_HEAL_MODEL",
    "PLAYWRIGHT_HEAL_CREATE_ISSUES",
    "PLAYWRIGHT_HEAL_ARTIFACT_DIR",
    "OLLAMA_API_BASE",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_ci_and_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent CI/LLM environment variables and local .env files from leaking into unit tests."""
    for env_var in _ISOLATED_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: False)
