"""WhatsApp gateway contract and the parsed inbound message type."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


@dataclass
class IncomingMessage:
    evo_id: str
    jid: str            # e.g. 77010000000@s.whatsapp.net or ...@g.us
    phone: str          # digits only
    push_name: str
    text: str
    from_me: bool
    is_group: bool
    media: dict | None
    ts: datetime
    # WhatsApp's own timestamp of the message (messageTimestamp); None when absent. Used only to tell
    # history (written before the bot was linked) from live messages; `ts` stays our receive time.
    sent_at: datetime | None = None


class WhatsAppGateway(Protocol):
    async def send_text(self, jid: str, text: str) -> str: ...  # returns evo message id

    async def send_presence(self, jid: str, state: Literal["composing", "paused"], ms: int) -> None: ...

    async def connection_state(self) -> str: ...  # close | connecting | open

    async def connect(self) -> dict: ...  # {"qr_base64": "..."} when a QR is available

    async def pairing_code(self, phone: str) -> str: ...

    async def logout(self) -> None: ...

    async def ensure_instance(self, webhook_url: str) -> None: ...

    async def set_online(self, online: bool) -> None: ...  # our own presence, seen by everyone

    async def subscribe_presence(self, jid: str) -> None: ...  # ask for online / typing of a chat

    # the other id of a person: ...@lid (hidden) of ...@s.whatsapp.net and back; None when not known
    async def other_jid(self, jid: str) -> str | None: ...

    # file of an incoming media message: (bytes, mime) from the message's download handle
    async def download_media(self, handle: dict) -> tuple[bytes, str]: ...
