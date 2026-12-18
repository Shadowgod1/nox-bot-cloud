"""Voice message -> text, through Gemini (it hears Kazakh, Russian and the two mixed).

The request goes the same way as the bot's replies: through the LLM gateway (``/llm/gemini/...:generateContent``)
or directly with ILER's key. It is logged to ``ai_requests`` with the conversation, so its coins count
towards the monthly spend and the gateway balance; the coin limit / gateway block is checked first.
Anthropic does not take audio, so without a Gemini key the bot keeps the old behaviour (engine.media).
"""

import logging
import time

from iler import config, usage
from iler.llm import gateway, router
from iler.llm.base import ChatImage, ChatMessage, LlmResponse
from iler.settings_models import LlmSettings

log = logging.getLogger("iler.llm.transcribe")

PROVIDER = "gemini"
MAX_AUDIO_BYTES = 8 * 1024 * 1024  # a 3-minute WhatsApp voice note is ~0.5 MB; inline data must stay small
NO_SPEECH = "НЕТ РЕЧИ"
PROMPT = (
    "Это голосовое сообщение клиента в WhatsApp. Расшифруй его дословно, на том языке, на котором говорят: "
    "казахский — кириллицей с казахскими буквами (ә, ғ, қ, ң, ө, ұ, ү, һ, і), русский — по-русски, смесь "
    "оставь смесью. Расставь знаки препинания. Не переводи, не отвечай на сообщение и не добавляй ничего от "
    f"себя: только текст расшифровки. Если речи не слышно, ответь: {NO_SPEECH}"
)
FAKE_TEXT = "Сәлеметсіз бе! Ертең кешке жазылуға бола ма?"


class TranscribeError(Exception):
    """The voice message could not be transcribed (the bot falls back to its fixed reply)."""


def available() -> bool:
    return config.get_settings().llm_fake or PROVIDER in router.available_providers()


async def transcribe(data: bytes, mime: str, settings: LlmSettings, conversation_id: int | None) -> str:
    """The text of the voice message ('' when there is no speech). Raises TranscribeError, or
    usage.CoinsExhausted / usage.AccessSuspended when the coins are used up."""
    if len(data) > MAX_AUDIO_BYTES:
        raise TranscribeError("audio too large")
    if config.get_settings().llm_fake:
        return FAKE_TEXT
    if not available():
        raise TranscribeError("no Gemini key")
    if gateway.enabled():
        kind = await gateway.blocked()
        if kind:
            raise usage.AccessSuspended() if kind == gateway.KEY_REVOKED else usage.CoinsExhausted()
    elif await usage.limit_reached():
        raise usage.CoinsExhausted()
    model = settings.gemini_model
    started = time.monotonic()
    message = ChatMessage(role="user", content=PROMPT, images=[ChatImage(mime=mime or "audio/ogg", data=data)])
    try:
        provider = router._make_provider(PROVIDER, settings)
        resp: LlmResponse = await provider.complete([message], [], model)
    except Exception as e:  # noqa: BLE001 - SDK errors never leak (they may echo key fragments)
        latency = int((time.monotonic() - started) * 1000)
        await router._log_request(conversation_id, PROVIDER, model, None, latency, f"{PROVIDER}: voice: {type(e).__name__}")
        await usage.after_spend()
        kind = gateway.blocking_error(e)
        if kind:
            gateway.mark_blocked(kind)
            raise router._exhausted(kind) from None
        log.warning("voice transcription failed: %s", type(e).__name__)
        raise TranscribeError(type(e).__name__) from None
    resp.latency_ms = resp.latency_ms or int((time.monotonic() - started) * 1000)
    await router._log_request(conversation_id, PROVIDER, model, resp, resp.latency_ms, None)
    await usage.after_spend()
    text = (resp.text or "").strip()
    if not text or NO_SPEECH in text.upper():
        return ""
    return text
