"""Check that the Gemini API key works and the configured models exist.

Usage (from backend/):  uv run python -m scripts.gemini_smoke
"""

import sys
import time

from app.config import get_settings
from app.llm import get_chat_model
from app.llm.gemini import LLMNotConfiguredError, list_available_models


def main() -> int:
    settings = get_settings()
    try:
        available = list_available_models()
    except LLMNotConfiguredError as exc:
        print(f"[FAIL] {exc}")
        return 1

    print(f"[OK] API key works; {len(available)} text models available.")
    flash = [m for m in available if "flash" in m]
    print("     Flash models:", ", ".join(flash) or "(none)")

    ok = True
    for tier, model in (("fast", settings.gemini_model_fast), ("smart", settings.gemini_model_smart)):
        if model not in available:
            print(f"[FAIL] {tier} model '{model}' is not available to this key. Set GEMINI_MODEL_{tier.upper()}.")
            ok = False
    if not ok:
        return 1

    start = time.perf_counter()
    reply = get_chat_model("fast").invoke(
        "A CI job failed with: `ModuleNotFoundError: No module named 'requests'`. "
        "In one sentence, what is the most likely fix?"
    )
    elapsed = time.perf_counter() - start
    print(f"[OK] {settings.gemini_model_fast} answered in {elapsed:.1f}s:\n     {str(reply.text).strip()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
