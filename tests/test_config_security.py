from types import SimpleNamespace

import pytest

from app.config import validate_runtime_secrets


def settings(**overrides):
    values = {
        "jwt_secret": "j" * 64,
        "agent_token": "a" * 64,
        "public_origin": "http://127.0.0.1:8080",
        "cookie_secure": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_placeholder_secrets_are_rejected():
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        validate_runtime_secrets(settings(jwt_secret="change-me-in-env"))
    with pytest.raises(RuntimeError, match="AGENT_TOKEN"):
        validate_runtime_secrets(settings(agent_token="change-me-in-env"))


def test_short_or_reused_secrets_are_rejected():
    with pytest.raises(RuntimeError, match="at least 32"):
        validate_runtime_secrets(settings(jwt_secret="short"))
    shared = "s" * 64
    with pytest.raises(RuntimeError, match="must not be the same"):
        validate_runtime_secrets(settings(jwt_secret=shared, agent_token=shared))


def test_worker_can_validate_without_jwt_secret():
    validate_runtime_secrets(settings(jwt_secret="change-me-in-env"), require_jwt=False)


def test_https_origin_requires_cookie_secure():
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        validate_runtime_secrets(settings(public_origin="https://course.example", cookie_secure=False))
    validate_runtime_secrets(settings(public_origin="https://course.example", cookie_secure=True))
