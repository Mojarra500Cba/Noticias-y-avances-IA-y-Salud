from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "AI & Medical Newsroom Validator API"
    validator_api_token: str = ""
    validator_fail_closed: bool = True
    default_locale: str = "es-ES"
    initial_kill_switch_active: bool = True
    crossref_mailto: str = "editorial@example.com"
    openalex_mailto: str = "editorial@example.com"


settings = Settings()
