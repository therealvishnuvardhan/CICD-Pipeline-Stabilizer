"""Provider-agnostic LLM access.

The rest of the code asks for a model by *tier* ("fast" or "smart") and gets a LangChain chat
model back, so LangGraph nodes never depend on a specific provider. Adding Ollama, Claude or
another provider later means adding a branch here and a setting, nothing else.
"""

from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel

from app.config import get_settings

ModelTier = Literal["fast", "smart"]


def llm_configured() -> bool:
    settings = get_settings()
    if settings.llm_provider == "gemini":
        return settings.gemini_api_key is not None and bool(settings.gemini_api_key.get_secret_value())
    return False


def get_chat_model(tier: ModelTier = "fast") -> BaseChatModel:
    settings = get_settings()
    if settings.llm_provider == "gemini":
        from app.llm.gemini import gemini_chat_model

        model = settings.gemini_model_fast if tier == "fast" else settings.gemini_model_smart
        return gemini_chat_model(model)
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider}")
