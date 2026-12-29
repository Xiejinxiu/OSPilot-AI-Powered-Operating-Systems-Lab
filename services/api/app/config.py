from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://ospilot:ospilot@postgres:5432/ospilot"
    jwt_secret: str = "change-me-in-env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    refresh_token_days: int = 7
    # A refresh token that was rotated moments ago may be presented again by a
    # concurrent request (parallel 401 retries, or another browser tab sharing
    # the same cookie).  Within this window the server returns the same
    # successor token instead of treating the request as token theft.  Set to
    # 0 to disable the grace window and enforce strict single-use rotation.
    refresh_reuse_grace_seconds: int = 15
    login_max_failures: int = 5
    login_lock_minutes: int = 15

    agent_url: str = "http://agent:8100"
    agent_url_b: str = ""
    agent_token: str = "change-me-in-env"
    agent_upstream_a: str = "127.0.0.1:8100"
    agent_upstream_b: str = ""
    ide_quota: int = 4
    node_session_capacity: int = 30
    node_health_ttl_seconds: int = 10
    node_health_timeout_seconds: float = 2.0
    data_root: str = "/data/oslab"
    labs_root: str = "/data/oslab/labs"

    refresh_cookie_name: str = "oslab_refresh"
    terminal_cookie_name: str = "oslab_terminal"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    public_origin: str = "http://127.0.0.1:8080"

    idempotency_ttl_hours: int = 24
    session_default_quota_bytes: int = 1024 * 1024 * 1024

    # Per-student action throttling for the experiment workbench.  Frontend
    # countdowns are advisory; these values are enforced server-side.
    student_run_cooldown_seconds: int = 3
    student_compile_cooldown_seconds: int = 3
    student_submit_cooldown_seconds: int = 15
    student_submit_max_in_flight: int = 1
    student_action_lock_seconds: int = 180


def _is_weak_secret(value: str, minimum_length: int) -> bool:
    return (
        not value
        or len(value) < minimum_length
        or value.lower().startswith(("change-me", "replace-with-"))
    )


def validate_runtime_secrets(settings: Settings, *, require_jwt: bool = True) -> None:
    """Fail fast when a service is about to run with placeholder credentials."""
    if require_jwt and _is_weak_secret(settings.jwt_secret, 32):
        raise RuntimeError("JWT_SECRET must be set to a strong random value (at least 32 characters)")
    if _is_weak_secret(settings.agent_token, 32):
        raise RuntimeError("AGENT_TOKEN must be set to a strong random value (at least 32 characters)")
    if require_jwt and settings.jwt_secret == settings.agent_token:
        raise RuntimeError("JWT_SECRET and AGENT_TOKEN must not be the same value")
    if settings.public_origin.lower().startswith("https://") and not settings.cookie_secure:
        raise RuntimeError("COOKIE_SECURE must be true when PUBLIC_ORIGIN uses https")


@lru_cache
def get_settings() -> Settings:
    return Settings()
