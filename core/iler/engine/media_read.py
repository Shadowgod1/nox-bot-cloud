"""The client's voice messages and photos, read before a turn.

- voice message (``voice_mode="transcribe"``): downloaded from WhatsApp (Evolution) and transcribed by
  Gemini (llm.transcribe); the text is kept in the message's media (``transcript``) so the admin sees it and
  later turns do not pay for it again. The model then gets "[голосовое сообщение, расшифровка] ...".
- photo (``photo_mode="read"``): downloaded and passed to the model with the client's message (not stored).

Whatever cannot be read (no Gemini key, too long, too big, a download error) stays unread, and
engine.media answers it the old way: ask to write in text / thank and hand over to the operator.
Only the unanswered client messages (since the bot's / operator's last message) are read.
"""

import logging
from dataclasses import dataclass, field

from iler import usage
from iler.engine import store
from iler.llm import transcribe
from iler.llm.base import ChatImage
from iler.settings_models import LlmSettings
from iler.whatsapp.evolution import EvolutionError
from iler.whatsapp.parse import WA_HANDLE

log = logging.getLogger("iler.engine.media_read")

VOICE_MAX_SECONDS = 180  # longer voice notes go the old way (a 10-minute monologue is the operator's)
IMAGE_MAX_BYTES = 5 * 1024 * 1024  # Anthropic's per-image limit; keeps the gateway body under 10 MB
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGES = 3  # photos per turn; more than that in one burst goes to the operator
SEEN = "seen"  # transient mark on a photo the model gets in this turn (never stored)


@dataclass
class Prepared:
    rows: list[dict]
    images: list[ChatImage] = field(default_factory=list)


def _pending_start(rows: list[dict]) -> int:
    idx = len(rows)
    while idx > 0 and rows[idx - 1]["author"] == "client":
        idx -= 1
    return idx


async def _transcribe(row: dict, media: dict, llm: LlmSettings, conversation_id: int, gw) -> dict:
    """The media with ``transcript`` or ``transcript_failed``; {} when it should not be tried now."""
    if not transcribe.available():
        return {}
    try:
        seconds = int(media.get("seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds > VOICE_MAX_SECONDS:
        return {**media, "transcript_failed": "too_long"}
    handle = media.get(WA_HANDLE)
    if not isinstance(handle, dict):
        return {**media, "transcript_failed": "no_file"}
    try:
        data, mime = await gw.download_media(handle)
        text = await transcribe.transcribe(data, mime or "audio/ogg", llm, conversation_id)
    except usage.CoinsExhausted:
        raise
    except (EvolutionError, transcribe.TranscribeError) as e:
        log.warning("conversation %s: voice message %s not transcribed: %s", conversation_id, row["id"],
                    type(e).__name__)
        return {**media, "transcript_failed": "error"}
    if not text:
        return {**media, "transcript_failed": "no_speech"}
    return {**media, "transcript": text}


async def _image(row: dict, media: dict, conversation_id: int, gw) -> ChatImage | None:
    handle = media.get(WA_HANDLE)
    if not isinstance(handle, dict):
        return None
    try:
        data, mime = await gw.download_media(handle)
    except EvolutionError as e:
        log.warning("conversation %s: photo %s not downloaded: %s", conversation_id, row["id"], type(e).__name__)
        return None
    mime = mime or str(media.get("mimetype") or "").split(";", 1)[0].strip().lower()
    if mime not in IMAGE_MIMES or not data or len(data) > IMAGE_MAX_BYTES:
        log.info("conversation %s: photo %s skipped (%s, %d bytes)", conversation_id, row["id"], mime, len(data))
        return None
    return ChatImage(mime=mime, data=data)


async def prepare(conversation_id: int, rows, bot, llm: LlmSettings) -> Prepared:
    """Read the unanswered voice messages and photos of ``rows`` (DB rows, oldest first).

    Returns the rows as dicts with the transcripts in place and photos marked ``seen``, and the photos for
    the model. Raises usage.CoinsExhausted when the coins ran out during a transcription."""
    out = [dict(r) for r in rows]
    voice_on = getattr(bot, "voice_mode", "transcribe") == "transcribe"
    photo_on = getattr(bot, "photo_mode", "read") == "read"
    if not (voice_on or photo_on):
        return Prepared(out)
    from iler.whatsapp import get_gateway

    gw = get_gateway()
    start = _pending_start(out)
    photo_rows = [r for r in out[start:] if isinstance(r["media"], dict) and r["media"].get("type") == "image"]
    images: list[ChatImage] = []
    for r in out[start:]:
        media = r["media"]
        if not isinstance(media, dict):
            continue
        kind = media.get("type")
        if kind == "audio" and voice_on and not media.get("transcript") and not media.get("transcript_failed"):
            updated = await _transcribe(r, media, llm, conversation_id, gw)
            if updated:
                await store.update_media(r["id"], updated)
                r["media"] = updated
        elif kind == "image" and photo_on and len(photo_rows) <= MAX_IMAGES:
            image = await _image(r, media, conversation_id, gw)
            if image is not None:
                images.append(image)
                r["media"] = {**media, SEEN: True}
    return Prepared(out, images)
