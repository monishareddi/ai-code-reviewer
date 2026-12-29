from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    github_app_id: str = ""
    github_private_key_path: str = "github-app.pem"
    github_private_key: str = ""
    github_webhook_secret: str = ""
    github_api_url: str = "https://api.github.com"

    llm_provider: str = "anthropic"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_base_url: str = ""
    llm_max_output_tokens: int = 4096
    llm_timeout_seconds: float = 180
    llm_input_cost_per_mtok: float = 0.0
    llm_output_cost_per_mtok: float = 0.0

    embedding_provider: str = ""
    embedding_api_key: str = ""
    embedding_model: str = ""

    redis_url: str = "redis://localhost:6379/0"
    database_url: str = "postgresql://reviewer:reviewer@localhost:5432/reviewer"
    review_queue: str = "reviews"

    max_files: int = 50
    max_file_patch_chars: int = 20000
    batch_chars: int = 30000
    max_comments: int = 10
    context_chars: int = 12000
    reviews_per_hour: int = 30

    dashboard_token: str = ""
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
