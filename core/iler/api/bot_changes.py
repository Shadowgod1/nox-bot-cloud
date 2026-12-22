"""Changing the bot with one phrase (engine.bot_change): preview with a sample reply, apply, undo.

The preview saves nothing and spends coins like two test chat replies. `apply` gets back the actions of the
preview, so what is saved is exactly what the owner saw; removing a rule by hand goes the same way."""

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from iler.auth.deps import User, audit, csrf_protect, current_user
from iler.config import brand_company, brand_name, gateway_mode
from iler.engine.bot_change import ACTIONS_MAX, ChangeAction
from iler.errors import ApiError
from iler.settings_models import BotSettings

log = logging.getLogger("iler.api.bot_changes")

router = APIRouter(tags=["bot-changes"])


class PreviewRequest(BaseModel):
    text: str = Field(min_length=3, max_length=1000)

    @field_validator("text", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class PreviewResponse(BaseModel):
    understood: str
    actions: list[ChangeAction]
    question: str  # a client's question the change matters for
    reply: str  # what the changed bot answers to it; '' = no sample
    handed_over: bool = False
    clarify: str  # nothing to apply: a question to the owner, or where this is changed instead
    coins: float


class ApplyRequest(BaseModel):
    actions: list[ChangeAction] = Field(min_length=1, max_length=ACTIONS_MAX)
    summary: str = Field("", max_length=600)


class UndoInfo(BaseModel):
    summary: str
    at: str


class ChangesState(BaseModel):
    undo: UndoInfo | None


class ChangeResult(BaseModel):
    bot: BotSettings
    undo: UndoInfo | None


async def _undo_info() -> UndoInfo | None:
    from iler.engine import bot_change

    u = await bot_change.last_undo()
    return UndoInfo(summary=u.summary, at=u.at.isoformat()) if u and u.at else None


@router.get("/api/bot-changes", response_model=ChangesState)
async def get_bot_changes(_: User = Depends(current_user)):
    return ChangesState(undo=await _undo_info())


@router.post("/api/bot-changes/preview", response_model=PreviewResponse, dependencies=[Depends(csrf_protect)])
async def post_bot_changes_preview(body: PreviewRequest, _: User = Depends(current_user)):
    from iler import settings_store
    from iler.engine import bot_change
    from iler.engine.prompt import BotNotConfigured
    from iler.engine.turn import run_turn
    from iler.llm.base import ChatMessage, LlmError, public_error, rejected_providers
    from iler.usage import AccessSuspended, CoinsExhausted

    reply, handed_over = "", False
    try:
        p = await bot_change.propose(body.text)
        coins = p.coins
        if p.actions:
            bot = bot_change.changed(await settings_store.get("bot", BotSettings), p.actions)
            if p.question:
                outcome = await run_turn(None, dry_run=True, bot_override=bot,
                                         history=[ChatMessage(role="user", content=p.question)])
                reply, handed_over = "\n\n".join(outcome.reply_parts), outcome.handed_over
                coins += outcome.coins
    except bot_change.ChangeError as e:
        raise ApiError(409, "change_conflict", str(e)) from e
    except BotNotConfigured as e:
        raise ApiError(409, "bot_not_configured", "Бот ещё не настроен: сначала выберите шаблон") from e
    except AccessSuspended as e:
        raise ApiError(409, "llm_access_suspended",
                       f"Доступ к моделям приостановлен — обратитесь в {brand_company()}") from e
    except CoinsExhausted as e:
        raise ApiError(409, "coins_exhausted", f"Коины {brand_name()} закончились" if gateway_mode()
                       else f"Лимит коинов {brand_name()} на этот месяц исчерпан") from e
    except LlmError as e:
        # 503 / 424, never 502 / 504: see api.test_chat
        raise ApiError(424 if rejected_providers(str(e)) else 503, "llm_error", public_error(str(e))) from e
    return PreviewResponse(understood=p.understood, actions=p.actions, question=p.question, reply=reply,
                           handed_over=handed_over, clarify=p.clarify, coins=round(coins, 3))


@router.post("/api/bot-changes/apply", response_model=ChangeResult, dependencies=[Depends(csrf_protect)])
async def post_bot_changes_apply(body: ApplyRequest, user: User = Depends(current_user)):
    from iler.engine import bot_change

    try:
        bot = await bot_change.apply(body.actions, " ".join(body.summary.split()))
    except bot_change.ChangeError as e:
        raise ApiError(409, "change_conflict", str(e)) from e
    await audit(user.id, "settings.bot_changed", {"actions": [a.type for a in body.actions]})
    return ChangeResult(bot=bot, undo=await _undo_info())


@router.post("/api/bot-changes/undo", response_model=ChangeResult, dependencies=[Depends(csrf_protect)])
async def post_bot_changes_undo(user: User = Depends(current_user)):
    from iler.engine import bot_change

    try:
        bot = await bot_change.undo_last()
    except bot_change.ChangeError as e:
        raise ApiError(409, "undo_unavailable", str(e)) from e
    await audit(user.id, "settings.bot_change_undone", {})
    return ChangeResult(bot=bot, undo=None)
