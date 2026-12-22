"""Changing the bot with one phrase: "мы не ремонтируем мониторы" -> what will change + a sample reply.

The owner never sees the prompt. The model turns the phrase into a few typed actions over the owner's rules
(`BotSettings.rules`) and the price list (`BotSettings.services`); nothing else can be changed this way. The
actions are only a proposal: `apply` runs them after the owner has seen the sample reply, and re-checks every
one against the current settings. The existing prompt text is never edited: the rules go after it and win.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError, field_validator

from iler import settings_store, usage
from iler.engine.ai_fill import _parse
from iler.engine.prompt import BotNotConfigured, knowledge_text
from iler.llm import router
from iler.llm.base import ChatMessage
from iler.settings_models import RULE_MAX, RULES_MAX, SERVICES_MAX, BotRule, BotSettings, ServiceItem
from iler.tools.base import ToolContext

log = logging.getLogger("iler.engine.bot_change")

ACTIONS_MAX = 12
UNDO_KEY = "bot_undo"
NOT_UNDERSTOOD = "Не получилось понять, что поменять. Напишите чуть подробнее, как сказали бы новому сотруднику."


class ChangeError(Exception):
    """The change does not fit the current settings (the message is for the owner)."""


class ChangeAction(BaseModel):
    """One change. rule_add: text; rule_set: id + text; rule_remove: id; service_set / service_remove: name."""

    type: Literal["rule_add", "rule_set", "rule_remove", "service_set", "service_remove"]
    id: str = Field("", max_length=40)
    text: str = Field("", max_length=RULE_MAX)
    name: str = Field("", max_length=160)
    price: str = Field("", max_length=60)
    before: str = Field("", max_length=RULE_MAX)  # what it was, for the owner to compare; never applied

    @field_validator("text", "name", "price", "before", mode="before")
    @classmethod
    def _one_line(cls, v: object) -> object:
        return " ".join(v.split()) if isinstance(v, str) else v


class BotUndo(BaseModel):
    """The last applied change: enough to put the rules and the price list back."""

    summary: str = ""
    at: datetime | None = None
    rules_before: list[BotRule] | None = None  # None = this change did not touch them
    rules_after: list[BotRule] | None = None
    services_before: list[ServiceItem] | None = None
    services_after: list[ServiceItem] | None = None


@dataclass
class Proposal:
    understood: str = ""
    actions: list[ChangeAction] = field(default_factory=list)
    question: str = ""
    clarify: str = ""
    coins: float = 0.0


_SYSTEM = """\
Ты помогаешь владельцу бизнеса настраивать WhatsApp-бота, который отвечает клиентам. Владелец одной фразой говорит, \
что поменять, как сказал бы новому сотруднику. Преврати фразу в список изменений.

Что можно менять:
- правила бота: короткие указания, что бот знает и как себя ведёт (что делаем и чего не делаем, график, адрес, \
стиль ответов, кого и когда звать). Правила важнее описания бизнеса;
- прайс: цену услуги, новую услугу или удаление услуги, но только если прайс ниже не пуст. Если прайс пуст, \
цену записывай правилом.

Изменения (поле "type"):
- {"type":"rule_add","text":"..."} — новое правило;
- {"type":"rule_set","id":"...","text":"..."} — заменить текст существующего правила;
- {"type":"rule_remove","id":"..."} — убрать существующее правило;
- {"type":"service_set","name":"...","price":"..."} — цена услуги из прайса (название точно как в прайсе) или новая услуга;
- {"type":"service_remove","name":"..."} — убрать услугу из прайса.

Как писать:
- Меняй только то, о чём сказал владелец. Ничего не придумывай и не добавляй от себя: ни причин, ни цен, ни исключений.
- Одно правило — одна мысль, одно короткое предложение по-русски, понятное владельцу. Без слов «промпт», «бот должен».
- Если новое указание противоречит старому правилу или уточняет его, замени старое через rule_set, а не добавляй второе.
- Если владелец просит отменить указание, которое записано правилом, — rule_remove. Если оно есть только в описании \
бизнеса, добавь правило с новым указанием.
- Цену пиши так, как назвал владелец, со знаком ₸.
- "understood": одно-два предложения владельцу, что изменится. Если было другое значение — скажи, какое.
- "question": короткий вопрос клиента, на который ответ теперь изменится. Обычными словами, как пишут в WhatsApp. \
Не подсказывай в нём ответ.
- Если направление понятно, действуй сразу и не переспрашивай о мелочах. «Отвечай короче» — это правило «Отвечай \
одним-двумя короткими предложениями», «будь вежливее» — «Обращайся на «вы» и будь особенно вежлив».
- Уточняй, только если без ответа нельзя написать правило: фраза непонятна или не сказано, что именно менять \
(«отвечай лучше»). Тогда верни пустой "actions" и задай один вопрос в "clarify".
- Если всё уже так, как просит владелец (такое правило или цена уже есть), верни пустой "actions" и скажи в "clarify", \
что бот это уже знает, и как это записано.
- Владельцу не показывай id правил, коды полей и слово «промпт».
- Владелец может писать по-казахски или вперемешку: понимай так же, правила записывай по-русски.
- Этим способом нельзя: выключить бота, выбрать, кому и в какие часы он отвечает, внести номер в исключения \
(это в блоке «Кому и когда отвечает бот» ниже на этой странице), менять график мастеров (раздел «Услуги и мастера»), \
разрешить боту самому подтверждать записи (их всегда подтверждает администратор). Тогда верни пустой "actions" и \
коротко скажи в "clarify", что это меняется не здесь, а где именно, и больше ничего не предлагай. Часы работы самой компании — это обычное правило, его можно.

Ответь одним JSON-объектом без пояснений и без markdown:
{"understood":"...","actions":[...],"question":"...","clarify":""}"""


def _context(bot: BotSettings, text: str) -> str:
    rules = "\n".join(f"- id={r.id}: {r.text}" for r in bot.rules) or "(пока нет)"
    return (f"Описание бизнеса, по которому бот работает сейчас:\n<<<\n{bot.prompt.strip()}\n>>>\n\n"
            f"Прайс и мастера:\n<<<\n{knowledge_text(bot) or '(прайс пуст)'}\n>>>\n\n"
            f"Правила бота:\n<<<\n{rules}\n>>>\n\n"
            f"Владелец говорит:\n<<<\n{text}\n>>>")


def _service_index(services: list[ServiceItem], name: str) -> int | None:
    key = " ".join(name.split()).casefold()
    return next((i for i, s in enumerate(services) if " ".join(s.name.split()).casefold() == key), None)


def _normalize(bot: BotSettings, raw: object) -> list[ChangeAction]:
    """The model's actions that make sense for these settings; the rest is dropped."""
    out: list[ChangeAction] = []
    by_id = {r.id: r for r in bot.rules}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        data = {k: v for k, v in item.items() if k in ("type", "id", "text", "name", "price") and isinstance(v, str)}
        try:
            a = ChangeAction.model_validate(data)
        except ValidationError:
            continue
        if a.type in ("rule_set", "rule_remove"):
            old = by_id.get(a.id)
            if old is None:
                if a.type == "rule_remove" or not a.text:
                    continue
                a = ChangeAction(type="rule_add", text=a.text)  # an invented id: the text is still what they asked
            else:
                a.before = old.text
        if a.type in ("rule_add", "rule_set") and not a.text:
            continue
        if a.type in ("service_set", "service_remove"):
            if not a.name:
                continue
            i = _service_index(bot.services, a.name)
            if i is not None:
                a.name, a.before = bot.services[i].name, bot.services[i].price
            elif a.type == "service_remove":
                continue
            elif not bot.services:  # no price list: the prices live in the prompt, so this becomes a rule
                if not a.price:
                    continue
                a = ChangeAction(type="rule_add", text=f"{a.name}: {a.price}"[:RULE_MAX])
        out.append(a)
        if len(out) >= ACTIONS_MAX:
            break
    return out


def changed(bot: BotSettings, actions: list[ChangeAction]) -> BotSettings:
    """`bot` with the actions applied (a copy). Raises ChangeError when one no longer fits."""
    rules = [r.model_copy() for r in bot.rules]
    services = [s.model_copy() for s in bot.services]
    for a in actions:
        if a.type == "rule_add":
            if not a.text:
                raise ChangeError("Пустое правило")
            if any(r.text.casefold() == a.text.casefold() for r in rules):
                continue
            rules.append(BotRule(id=uuid4().hex[:12], text=a.text))
        elif a.type in ("rule_set", "rule_remove"):
            i = next((n for n, r in enumerate(rules) if r.id == a.id), None)
            if i is None:
                raise ChangeError("Этого правила уже нет. Обновите страницу")
            if a.type == "rule_remove":
                rules.pop(i)
            elif not a.text:
                raise ChangeError("Пустое правило")
            else:
                # the newest instruction goes last: among the rules the later one wins
                rules.append(BotRule(id=rules.pop(i).id, text=a.text))
        else:
            if not a.name:
                raise ChangeError("Не указана услуга")
            i = _service_index(services, a.name)
            if a.type == "service_remove":
                if i is None:
                    raise ChangeError(f"Услуги «{a.name}» уже нет в прайсе. Обновите страницу")
                services.pop(i)
            elif i is None:
                services.append(ServiceItem(name=a.name, price=a.price))
            else:
                services[i].price = a.price
    if len(rules) > RULES_MAX:
        raise ChangeError(f"Правил уже {RULES_MAX}. Удалите лишние или объедините похожие")
    if len(services) > SERVICES_MAX:
        raise ChangeError(f"В прайсе уже {SERVICES_MAX} услуг")
    return bot.model_copy(update={"rules": rules, "services": services})


def _text(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _hide_ids(bot: BotSettings, text: str) -> str:
    """The model sometimes quotes a rule with its id; the owner must not see it."""
    for r in bot.rules:
        rid = re.escape(r.id)
        text = re.sub(rf"\s*\((?:id\s*[=:]?\s*)?{rid}\)|\s*\bid\s*[=:]?\s*{rid}\b", "", text)
    return text


async def propose(text: str) -> Proposal:
    """What the phrase changes. Saves nothing. Raises BotNotConfigured and the router's errors."""
    all_settings = await settings_store.load_all()
    bot = all_settings.bot
    if not bot.prompt.strip():
        raise BotNotConfigured("bot prompt is empty")
    ctx = ToolContext(conversation_id=None, phone="", settings=bot, now=datetime.now(UTC), dry_run=True)
    result = await router.complete_with_tools(
        [ChatMessage(role="system", content=_SYSTEM), ChatMessage(role="user", content=_context(bot, text))],
        [], ctx, all_settings.llm,
    )
    raw = _parse(result.text)
    p = Proposal(
        understood=_hide_ids(bot, _text(raw.get("understood"), 600)), actions=_normalize(bot, raw.get("actions")),
        question=_text(raw.get("question"), 300), clarify=_hide_ids(bot, _text(raw.get("clarify"), 600)),
        coins=sum(usage.coins_for(r.model or "", r.input_tokens, r.output_tokens,
                                  cache_read=r.cache_read_tokens, cache_write=r.cache_write_tokens)
                  for r in result.requests),
    )
    if not p.actions:
        p.understood, p.question = "", ""
        p.clarify = p.clarify or NOT_UNDERSTOOD
    else:
        p.clarify = ""
    return p


async def apply(actions: list[ChangeAction], summary: str) -> BotSettings:
    """Save the change and remember how to undo it."""
    bot = await settings_store.get("bot", BotSettings)
    new = changed(bot, actions)
    undo = BotUndo(summary=summary, at=datetime.now(UTC))
    if new.rules != bot.rules:
        undo.rules_before, undo.rules_after = bot.rules, new.rules
    if new.services != bot.services:
        undo.services_before, undo.services_after = bot.services, new.services
    if undo.rules_after is None and undo.services_after is None:
        return bot  # nothing new: the previous undo stays
    await settings_store.put("bot", new)
    await settings_store.put(UNDO_KEY, undo)
    return new


def _can_undo(bot: BotSettings, undo: BotUndo) -> bool:
    """False once the same list was edited elsewhere: undoing would lose that edit."""
    if undo.at is None:
        return False
    return ((undo.rules_after is None or undo.rules_after == bot.rules)
            and (undo.services_after is None or undo.services_after == bot.services))


async def last_undo() -> BotUndo | None:
    bot = await settings_store.get("bot", BotSettings)
    undo = await settings_store.get(UNDO_KEY, BotUndo)
    return undo if _can_undo(bot, undo) else None


async def undo_last() -> BotSettings:
    bot = await settings_store.get("bot", BotSettings)
    undo = await settings_store.get(UNDO_KEY, BotUndo)
    if not _can_undo(bot, undo):
        raise ChangeError("Отменить уже нельзя: после этого настройки меняли")
    update: dict = {}
    if undo.rules_before is not None:
        update["rules"] = undo.rules_before
    if undo.services_before is not None:
        update["services"] = undo.services_before
    new = bot.model_copy(update=update)
    await settings_store.put("bot", new)
    await settings_store.put(UNDO_KEY, BotUndo())
    return new
