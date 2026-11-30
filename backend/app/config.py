import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = BASE_DIR / "app" / "storage"
STORAGE_DIR.mkdir(parents=True, exist_ok=True)
ARCHIVE_FILE = STORAGE_DIR / "archive.json"
EXECUTIONS_FILE = STORAGE_DIR / "executions.json"
PLOTS_DIR = BASE_DIR / "evaluation" / "plots"
PLOTS_DIR.mkdir(parents=True, exist_ok=True)


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).lower() in ("true", "1", "yes")


@dataclass
class Settings:
    PROJECT_NAME: str = "HyperAgent Self-Improving System"
    API_V1_STR: str = ""
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    # LLM configuration. MOCK_MODE=true means "no LLM": tool intents still work,
    # but anything needing a language model fails honestly.
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    MOCK_MODE: bool = _bool("MOCK_MODE", "true")

    # CORS: comma-separated origins. "*" is only acceptable for local development.
    ALLOWED_ORIGINS: str = os.getenv("ALLOWED_ORIGINS", "*")

    SELECTION_TEMPERATURE: float = 0.7
    MUTATION_RATE: float = 0.5
    MAX_GENERATIONS: int = 20

    ARCHIVE_PATH: str = os.getenv("ARCHIVE_PATH", str(ARCHIVE_FILE))
    EXECUTIONS_PATH: str = os.getenv("EXECUTIONS_PATH", str(EXECUTIONS_FILE))
    PLOTS_PATH: str = os.getenv("PLOTS_PATH", str(PLOTS_DIR))

    @property
    def llm_ready(self) -> bool:
        """True only when a *supported* provider is configured and mock mode is off."""
        return (not self.MOCK_MODE) and bool(self.OPENAI_API_KEY)


settings = Settings()
