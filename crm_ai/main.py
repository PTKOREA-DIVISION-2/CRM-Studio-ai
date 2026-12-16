import logging

from fastapi import FastAPI

from crm_ai.api import pages, steps
from crm_ai.config import settings
from crm_ai.core.usage import images_used_today
from crm_ai.llm import llm
from crm_ai.providers.image import active_image_model
from crm_ai.schemas import Health

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="CRM Studio AI", version="0.1.0")
app.include_router(steps.router)
app.include_router(pages.router)


@app.get("/health", response_model=Health)
def health() -> Health:
    return Health(
        status="ok",
        llm_provider=settings.llm_provider,
        llm_model=llm.model_name,
        image_provider=settings.image_provider,
        image_model=active_image_model() if settings.image_provider == "vertex" else "-",
        images_today=images_used_today(),
    )
