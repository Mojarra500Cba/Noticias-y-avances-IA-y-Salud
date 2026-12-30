from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SOURCES_PATH = REPO_ROOT / "config" / "sources.yaml"
DEFAULT_PANEL_DIR = REPO_ROOT / "services" / "editorial-panel" / "public"
DEFAULT_UPLOAD_DIR = REPO_ROOT / "media-output" / "voiceovers"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "AI & Medical Newsroom Validator API"
    validator_api_token: str = ""
    validator_fail_closed: bool = True
    default_locale: str = "es-ES"
    voice_mode: str = "human_owner_recording"
    initial_kill_switch_active: bool = True
    seed_demo_stories: bool = True
    serve_panel_static: bool = True
    sources_yaml_path: str = str(DEFAULT_SOURCES_PATH)
    panel_static_dir: str = str(DEFAULT_PANEL_DIR)
    voiceover_upload_dir: str = str(DEFAULT_UPLOAD_DIR)
    crossref_mailto: str = "editorial@example.com"
    openalex_mailto: str = "editorial@example.com"
    ncbi_api_key: str = ""
    ncbi_tool_name: str = "ai-medical-newsroom"
    ncbi_contact_email: str = "editorial@example.com"
    openfda_api_key: str = ""
    telegram_admin_chat_id: str = ""
    telegram_webhook_secret: str = ""


settings = Settings()
