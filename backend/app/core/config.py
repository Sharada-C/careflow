from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from the environment (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Required: no defaults, so a missing secret fails loudly at startup.
    database_url: str
    jwt_secret: str

    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    ollama_url: str = "http://localhost:11434"
    model_name: str = "llama3.2"
    embedding_model: str = "nomic-embed-text"   # Ollama embedding model; hashing fallback if absent
    ollama_timeout_seconds: float = 30.0
    model_dir: str = "models"                    # trained ML artefacts (not committed)
    documents_dir: str = "hospital_documents"    # synthetic policy documents shipped with the repo

    # Used only by the seed script; empty means "generate random passwords".
    seed_demo_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
