from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg2://ospilot:ospilot@postgres:5432/ospilot"
    jwt_secret: str = "change-me-in-env"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    refresh_token_days: int = 7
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
    question_root: str = "/questions"
    labs_root: str = "/data/oslab/labs"

    refresh_cookie_name: str = "oslab_refresh"
    terminal_cookie_name: str = "oslab_terminal"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    public_origin: str = "http://127.0.0.1:8080"

    idempotency_ttl_hours: int = 24
    session_default_quota_bytes: int = 1024 * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
