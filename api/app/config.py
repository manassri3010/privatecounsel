from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo-root .env, found from this file so it loads whichever directory uvicorn starts in.
# Real environment variables still win, so Docker Compose and CI are unaffected.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # extra="ignore": .env also holds keys for other services (POSTGRES_*, HF_TOKEN).
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen2.5:7b"
    vllm_api_key: str = "not-needed-for-ollama"
    database_url: str = ""
    # Connections kept open to Postgres (#83). Each request holds one while it runs, so max is the number of
    # requests that can touch the database at once; the rest wait up to db_pool_timeout seconds.
    db_pool_min: int = 1
    db_pool_max: int = 10
    db_pool_timeout: float = 10.0
    # Sessions (#80, decision 017): logged out after this long without a request, and this long after login.
    session_idle_minutes: int = 240
    session_hours: int = 12
    # Dev mode: the session cookie is sent without Secure, so logins work over plain http://localhost (Safari
    # needs it). Logins are then refused from anywhere but this machine.
    dev_insecure_cookies: bool = False
    # Uploads (#85, decision 020): stored as <upload_dir>/<matter>/<sha256>.pdf, outside anything served.
    # A relative path is read from the repository root. Compose sets /data/uploads, the uploads volume.
    upload_dir: str = "data/uploads"
    upload_max_mb: int = 50
    upload_worker: bool = True  # the background thread that ingests uploads; off only in tests
    # Audit entries older than this are deleted once a day (decision 022). 0 keeps them for ever.
    audit_retention_days: int = 365
    # Conversations with no message for this many days are deleted once a day (#116, decision 025). 0 keeps them.
    conversation_retention_days: int = 90
    # The built web UI (#87, decision 024), served under /app/. A relative path is read from the repository root;
    # the Docker image sets /srv/web/dist.
    web_dist: str = "web/dist"


settings = Settings()
