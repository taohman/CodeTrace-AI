import os
from pathlib import Path
from typing import Optional
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent
DEFAULT_DATA_DIR = BACKEND_ROOT / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Codebase Understanding Agent"
    data_dir: Path = DEFAULT_DATA_DIR
    llm_provider: str = "auto"  # "auto" | "gemini" | "openai"
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    openai_model: str = "gpt-4o-mini"
    max_agent_iterations: int = 7
    max_file_size_bytes: int = 1_048_576  # 1 MB

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "knowledge_index.sqlite"

    @property
    def vectors_dir(self) -> Path:
        return self.data_dir / "vectors"

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

    @property
    def sample_app_dir(self) -> Path:
        return PROJECT_ROOT / "sample_target_app"


class RuntimeLLMConfig(BaseModel):
    provider: str = "auto"
    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    openai_model: str = "gpt-4o-mini"


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.vectors_dir.mkdir(parents=True, exist_ok=True)
settings.repos_dir.mkdir(parents=True, exist_ok=True)

_runtime_llm_override = RuntimeLLMConfig(
    provider=settings.llm_provider,
    gemini_api_key=settings.gemini_api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"),
    gemini_model=settings.gemini_model,
    openai_api_key=settings.openai_api_key or os.environ.get("OPENAI_API_KEY"),
    openai_base_url=settings.openai_base_url or os.environ.get("OPENAI_BASE_URL"),
    openai_model=settings.openai_model,
)


def get_llm_config() -> RuntimeLLMConfig:
    return _runtime_llm_override


def update_llm_config(update: RuntimeLLMConfig) -> RuntimeLLMConfig:
    global _runtime_llm_override
    _runtime_llm_override = RuntimeLLMConfig(
        provider=update.provider or _runtime_llm_override.provider,
        gemini_api_key=update.gemini_api_key if update.gemini_api_key is not None else _runtime_llm_override.gemini_api_key,
        gemini_model=update.gemini_model or _runtime_llm_override.gemini_model,
        openai_api_key=update.openai_api_key if update.openai_api_key is not None else _runtime_llm_override.openai_api_key,
        openai_base_url=update.openai_base_url if update.openai_base_url is not None else _runtime_llm_override.openai_base_url,
        openai_model=update.openai_model or _runtime_llm_override.openai_model,
    )
    return _runtime_llm_override
