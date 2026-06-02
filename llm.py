"""Sağlayıcı-bağımsız LLM katmanı.

Hangi API anahtarı tanımlıysa onu kullanır:
    - ANTHROPIC_API_KEY  -> Claude
    - GEMINI_API_KEY / GOOGLE_API_KEY -> Gemini
LLM_PROVIDER (anthropic|gemini) ile elle de seçilebilir.

Her sağlayıcı tek bir arayüz sunar:  complete(system, user, max_tokens, cache)
"""

from __future__ import annotations

import os


class LLM:
    """Tüm sağlayıcıların uyguladığı ortak arayüz."""

    name: str = "llm"
    model: str = ""

    def complete(
        self, system: str, user: str, max_tokens: int = 2000, cache: bool = False
    ) -> str:
        raise NotImplementedError


class AnthropicLLM(LLM):
    name = "Claude"

    def __init__(self, api_key: str, model: str) -> None:
        from anthropic import Anthropic  # lazy import

        self.client = Anthropic(api_key=api_key)
        self.model = model

    def complete(
        self, system: str, user: str, max_tokens: int = 2000, cache: bool = False
    ) -> str:
        system_block = [{"type": "text", "text": system}]
        if cache:
            # Aynı sistem talimatı tekrar tekrar gönderildiğinde önbellekten okunur.
            system_block[0]["cache_control"] = {"type": "ephemeral"}
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system_block,
            messages=[{"role": "user", "content": user}],
        )
        return msg.content[0].text.strip()


class GeminiLLM(LLM):
    name = "Gemini"

    def __init__(self, api_key: str, model: str) -> None:
        from google import genai  # lazy import (paket: google-genai)

        self.genai = genai
        self.client = genai.Client(api_key=api_key)
        self.model = model

    def complete(
        self, system: str, user: str, max_tokens: int = 2000, cache: bool = False
    ) -> str:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
            # 2.5 modelleri varsayılan "thinking" modunda token bütçesini
            # düşünmeye harcayıp yanıtı kesebiliyor. Çeviri için gerekmiyor.
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )
        resp = self.client.models.generate_content(
            model=self.model, contents=user, config=config
        )
        return (resp.text or "").strip()


# Sağlayıcı seçilmediğinde kullanılacak varsayılan modeller.
_DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-4-6",
    "gemini": "gemini-2.5-flash",
}


def make_llm() -> LLM:
    """Ortam değişkenlerine bakarak uygun LLM örneğini kurar."""
    provider = os.environ.get("LLM_PROVIDER", "").strip().lower()
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")

    if not provider:
        if anthropic_key:
            provider = "anthropic"
        elif gemini_key:
            provider = "gemini"
        else:
            raise SystemExit(
                "HATA: Ne ANTHROPIC_API_KEY ne de GEMINI_API_KEY tanımlı "
                "(.env dosyasına ekle)."
            )

    model = os.environ.get("LLM_MODEL") or _DEFAULT_MODELS.get(provider, "")

    if provider == "anthropic":
        if not anthropic_key:
            raise SystemExit("HATA: LLM_PROVIDER=anthropic ama ANTHROPIC_API_KEY yok.")
        return AnthropicLLM(anthropic_key, model)
    if provider == "gemini":
        if not gemini_key:
            raise SystemExit("HATA: LLM_PROVIDER=gemini ama GEMINI_API_KEY yok.")
        return GeminiLLM(gemini_key, model)
    raise SystemExit(f"HATA: bilinmeyen LLM_PROVIDER: {provider}")
