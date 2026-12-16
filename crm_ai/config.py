from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

AI_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = AI_DIR.parent / "CRM-Studio-backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=AI_DIR / ".env", extra="ignore")

    llm_provider: Literal["mock", "vertex", "openai"] = "mock"
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_temperature: float = 0.9
    llm_disable_thinking: bool = True
    llm_timeout: float = 45
    llm_concurrency: int = 6

    image_provider: Literal["placeholder", "pool", "vertex"] = "placeholder"
    image_pool_dir: Path = AI_DIR / "assets" / "image_pool"

    google_cloud_project: str = ""
    google_cloud_location: str = "global"
    vertex_text_model: str = "gemini-3.5-flash"
    vertex_thinking_level: str = "low"
    vertex_image_model: str = "gemini-3.1-flash-image"
    vertex_image_fallback_model: str = "gemini-2.5-flash-image"
    image_fallback_minutes: float = 10
    image_concurrency: int = 1
    image_timeout: float = 120

    num_options: int = 3
    image_daily_limit: int = 100

    data_dir: Path = BACKEND_DIR / "data" / "runs"
    upload_dir: Path = BACKEND_DIR / "data" / "uploads"
    product_image_dir: Path = BACKEND_DIR / "assets" / "product"
    db_path: Path = BACKEND_DIR / "data" / "app.db"


settings = Settings()
