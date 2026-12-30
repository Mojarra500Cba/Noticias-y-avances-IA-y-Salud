from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SOURCES_PATH = REPO_ROOT / "config" / "sources.yaml"
DEFAULT_PANEL_DIR = REPO_ROOT / "services" / "editorial-panel" / "public"
DEFAULT_UPLOAD_DIR = REPO_ROOT / "media-output" / "voiceovers"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "AI & Medical Newsroom Validator API"
    log_level: str = "INFO"
    validator_api_token: str = ""
    validator_fail_closed: bool = True
    default_locale: str = "es-ES"
    voice_mode: str = "human_owner_recording"
    initial_kill_switch_active: bool = True
    daily_llm_budget_usd: float = 10.0

    # Storage backend: "memory" for zero-DB local/unit runs, "postgres" in Docker/production
    storage_backend: str = "memory"
    database_url: str = ""
    redis_url: str = ""
    seed_demo_stories: bool = True
    serve_panel_static: bool = True

    sources_yaml_path: str = str(DEFAULT_SOURCES_PATH)
    panel_static_dir: str = str(DEFAULT_PANEL_DIR)
    voiceover_upload_dir: str = str(DEFAULT_UPLOAD_DIR)

    # Verification authorities & feeds
    crossref_mailto: str = "editorial@example.com"
    openalex_mailto: str = "editorial@example.com"
    ncbi_api_key: str = ""
    ncbi_tool_name: str = "ai-medical-newsroom"
    ncbi_contact_email: str = "editorial@example.com"
    openfda_api_key: str = ""

    # Cloudflare R2 object storage (optional dry-run when empty)
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_media: str = "newsroom-media"
    r2_public_base_url: str = ""

    # AES-256-GCM OAuth token vault key (32-byte base64)
    oauth_tokens_encryption_key_base64: str = ""

    # Telegram Kill Switch
    telegram_admin_chat_id: str = ""
    telegram_webhook_secret: str = ""


settings = Settings()
