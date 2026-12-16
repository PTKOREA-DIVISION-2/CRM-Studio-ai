from functools import lru_cache
from pathlib import Path

from langchain_core.prompts import ChatPromptTemplate

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
_SYSTEM_HEADING = "## system"
_HUMAN_HEADING = "## human"


@lru_cache
def load_prompt(name: str) -> ChatPromptTemplate:
    text = (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, body = text.split(_SYSTEM_HEADING, 1)
    system, human = body.split(_HUMAN_HEADING, 1)
    return ChatPromptTemplate.from_messages([("system", system.strip()), ("human", human.strip())])
