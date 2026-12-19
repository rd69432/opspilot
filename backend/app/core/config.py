from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    # Pydantic validates these values at startup, so missing or malformed
    # configuration fails before requests reach application endpoints.
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str
    DATABASE_URL: str
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    GEMINI_API_KEY: str
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    N8N_WEBHOOK_URL: str = ""
    LLM_PROVIDER: str = "gemini"

    model_config = SettingsConfigDict(
        env_file=PROJECT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def llm_provider(self) -> str:
        provider = self.LLM_PROVIDER.lower().strip()
        if provider not in {"gemini", "fixture", "auto"}:
            raise ValueError("LLM_PROVIDER must be gemini, fixture, or auto")
        return provider

    @property
    def LANGGRAPH_DB_URL(self) -> str:
        return self.DATABASE_URL.replace(
            "postgresql+asyncpg://",
            "postgresql://",
            1,
        )


settings = Settings()