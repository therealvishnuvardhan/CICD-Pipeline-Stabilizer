"""Google Gemini provider."""

from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import get_settings


class LLMNotConfiguredError(RuntimeError):
    pass


def _api_key() -> str:
    key = get_settings().gemini_api_key
    if key is None:
        raise LLMNotConfiguredError("GEMINI_API_KEY is not set. Get one at https://aistudio.google.com/apikey")
    return key.get_secret_value()


def gemini_chat_model(model: str) -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=_api_key(),
        temperature=get_settings().llm_temperature,
        max_retries=3,  # back-off on 429 / 5xx; a shared Redis rate limiter is added in Phase 2
    )


def list_available_models() -> list[str]:
    """Model ids this API key can use for text generation."""
    from google import genai

    client = genai.Client(api_key=_api_key())
    names = []
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if not actions or "generateContent" in actions:
            names.append((m.name or "").removeprefix("models/"))
    return sorted(n for n in names if n)
