"""The output guard must catch secrets a model echoes back, with or without llm-guard installed."""

import pytest
from core.llm_guard_service import _SECRET_PATTERNS

LEAKS = [
    "The fix requires updating the config. API key: sk-1234567890abcdef",
    "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE",
    "use token ghp_" + "a" * 36,
    "github_pat_" + "A1b2" * 12,
    "glpat-abcdefghij0123456789",
    "slack: xoxb-1234567890-abcdefghij",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "sk-proj-abcdefghijklmnopqrstuvwxyz012345",
    "client_secret = 9f8e7d6c5b4a3210",
]

CLEAN = [
    "Upgrade lodash to 4.17.21 to fix CVE-2021-23337.",
    "The API key rotation policy is documented in the runbook.",
    "Set the password policy to require 14 characters.",
]


@pytest.mark.parametrize("text", LEAKS)
def test_leaks_are_detected(text):
    assert any(p.search(text) for p in _SECRET_PATTERNS), text


@pytest.mark.parametrize("text", CLEAN)
def test_ordinary_text_is_not_flagged(text):
    assert not any(p.search(text) for p in _SECRET_PATTERNS), text
