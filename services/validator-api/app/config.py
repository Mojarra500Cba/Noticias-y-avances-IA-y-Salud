from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SOURCES_PATH = Path(__file__).resolve().parents[3] / "config" / "sources.yaml"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "AI & Medical Newsroom Validator API"
    validator_api_token: str = ""
    validator_fail_closed: bool = True
    default_locale: str = "es-ES"
    voice_mode: str = "human_owner_recording"
    initial_kill_switch_active: bool = True
    sources_yaml_path: str = str(DEFAULT_SOURCES_PATH)
    crossref_mailto: str = "editorial@example.com"
    openalex_mailto: str = "editorial@example.com"
    ncbi_api_key: str = ""
    ncbi_tool_name: str = "ai-medical-newsroom"
    ncbi_contact_email: str = "editorial@example.com"
    openfda_api_key: str = ""


settings = Settings()
