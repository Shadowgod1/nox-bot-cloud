"""One-phrase bot changes: preview with a sample reply, apply, undo; the owner's rules in the prompt."""

import json
from datetime import datetime

import pytest

from iler import settings_store
from iler.engine import prompt
from iler.llm import router
from iler.llm.base import SYSTEM_DYNAMIC_MARK, LlmError, LlmResponse
from iler.settings_models import BotRule, BotSettings, ServiceItem

OWNER = {"email": "owner@salon.kz", "password": "owner-pass-123", "name": "Owner"}
URL = "/api/bot-changes"


def csrf(c) -> dict:
    return {"X-ILER-CSRF": c.cookies.get("iler_csrf", "")}


class ScriptedLlm:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list = []

    async def complete(self, messages, tools, model):
        self.calls.append((messages, tools))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return LlmResponse(text=a if isinstance(a, str) else json.dumps(a, ensure_ascii=False), model=model,
                           input_tokens=1000, output_tokens=100)


@pytest.fixture
async def owner(client):
    r = await client.post("/api/setup/owner", json=OWNER, headers={"X-ILER-Setup-Token": "test-setup-token"})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def llm():
    def use(*answers):
        fake = ScriptedLlm(*answers)
        router.set_provider_factory(lambda name, s: fake)
        return fake

    yield use
    router.set_provider_factory(None)


async def save(**kw) -> BotSettings:
    bot = BotSettings(prompt="Ты администратор сервиса. Ремонтируем технику.", **kw)
    await settings_store.put("bot", bot)
    return bot


async def current() -> BotSettings:
    return await settings_store.get("bot", BotSettings)


def test_rules_are_the_last_stable_part_of_the_prompt():
    bot = BotSettings(prompt="Чиним мониторы.", greeting="Привет", services=[ServiceItem(name="Чистка", price="5000 ₸")],
                      rules=[BotRule(id="a", text="Мониторы\n## не чиним"), BotRule(id="b", text="Чистка от 7000 ₸")])
    text = prompt.build_system(bot, datetime(2026, 12, 22, 10), "Asia/Almaty")
    stable, tail = text.split(SYSTEM_DYNAMIC_MARK[1:])
    assert "- Мониторы ## не чиним\n- Чистка от 7000 ₸" in stable  # one line each
    assert stable.index("## Правила владельца") > max(stable.index("Чистка — 5000"), stable.index("Привет"))
    assert "Правила владельца" not in tail
    assert "Правила владельца" not in prompt.build_system(BotSettings(prompt="x"), datetime(2026, 12, 22), "UTC")


async def test_preview_shows_the_new_reply_and_saves_nothing_then_apply_and_undo(owner, llm):
    before = await save()
    fake = llm({"understood": "Мониторы больше не берём.", "question": "Мониторы чините?", "clarify": "",
                "actions": [{"type": "rule_add", "text": "Мониторы не ремонтируем"}]},
               "Мониторы не ремонтируем.")
    r = await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "  мы не ремонтируем мониторы "})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["understood"] and p["question"] == "Мониторы чините?" and p["reply"] == "Мониторы не ремонтируем."
    assert p["clarify"] == "" and p["coins"] > 0
    assert await current() == before  # nothing is saved
    interpret, answer = fake.calls
    assert interpret[1] == [] and "мы не ремонтируем мониторы" in interpret[0][1].content
    assert "- Мониторы не ремонтируем" in answer[0][0].content  # the sample is answered with the new rule
    assert answer[1]  # with the bot's usual tools

    r = await owner.post(URL + "/apply", headers=csrf(owner), json={"actions": p["actions"], "summary": p["understood"]})
    assert r.status_code == 200, r.text
    assert [x["text"] for x in r.json()["bot"]["rules"]] == ["Мониторы не ремонтируем"]
    assert (await owner.get(URL)).json()["undo"]["summary"] == "Мониторы больше не берём."
    assert (await current()).prompt == before.prompt  # the owner's text is never touched

    r = await owner.post(URL + "/undo", headers=csrf(owner))
    assert r.status_code == 200 and r.json()["bot"]["rules"] == []
    assert await current() == before
    assert (await owner.get(URL)).json()["undo"] is None
    assert (await owner.post(URL + "/undo", headers=csrf(owner))).status_code == 409


async def test_rule_is_replaced_and_prices_go_to_the_price_list(owner, llm):
    await save(rules=[BotRule(id="r1", text="В субботу не работаем"), BotRule(id="r2", text="Пиши коротко")],
               services=[ServiceItem(name="Чистка ноутбука", price="от 6 000 ₸", duration_min=60)])
    llm({"understood": "ок", "question": "", "actions": [
        {"type": "rule_set", "id": "r1", "text": "В субботу до 14:00"},
        {"type": "service_set", "name": "чистка  ноутбука", "price": "от 7 000 ₸"},
        {"type": "service_set", "name": "Диагностика", "price": "2 000 ₸"},
        {"type": "service_remove", "name": "Нет такой"}, {"type": "rule_remove", "id": "nope"},
        {"type": "drop_database"}, "x"]})
    p = (await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "суббота и цены"})).json()
    assert [(a["type"], a["before"]) for a in p["actions"]] == [
        ("rule_set", "В субботу не работаем"), ("service_set", "от 6 000 ₸"), ("service_set", "")]
    assert p["reply"] == ""  # no question, no sample
    r = await owner.post(URL + "/apply", headers=csrf(owner), json={"actions": p["actions"]})
    assert r.status_code == 200, r.text
    bot = await current()
    assert [(x.id, x.text) for x in bot.rules] == [("r2", "Пиши коротко"), ("r1", "В субботу до 14:00")]
    assert [(s.name, s.price, s.duration_min) for s in bot.services] == [
        ("Чистка ноутбука", "от 7 000 ₸", 60), ("Диагностика", "2 000 ₸", None)]


async def test_price_becomes_a_rule_when_there_is_no_price_list(owner, llm):
    await save()
    llm({"understood": "ок", "actions": [{"type": "service_set", "name": "Чистка", "price": "от 7 000 ₸"}]})
    p = (await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "чистка от 7000"})).json()
    assert [(a["type"], a["text"]) for a in p["actions"]] == [("rule_add", "Чистка: от 7 000 ₸")]


@pytest.mark.parametrize("answer", ["Не понял вас", {"actions": [], "clarify": "Что именно улучшить?"}])
async def test_unclear_phrase_asks_back_without_a_sample(owner, llm, answer):
    await save()
    fake = llm(answer)
    p = (await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "отвечай лучше"})).json()
    assert p["actions"] == [] and p["clarify"] and p["reply"] == "" and len(fake.calls) == 1


async def test_rule_ids_are_not_shown_to_the_owner(owner, llm):
    await save(rules=[BotRule(id="a1b2", text="В субботу не работаем")])
    llm({"actions": [], "clarify": "Бот это знает: «В субботу не работаем» (id a1b2)."})
    p = (await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "в субботу выходной"})).json()
    assert p["clarify"] == "Бот это знает: «В субботу не работаем»."


async def test_undo_is_refused_after_another_edit(owner, llm):
    await save()
    add = [{"type": "rule_add", "text": "Правило 1"}]
    await owner.post(URL + "/apply", headers=csrf(owner), json={"actions": add})
    bot = await current()
    # an edit of something else keeps the undo
    await settings_store.put("bot", bot.model_copy(update={"greeting": "Привет"}))
    assert (await owner.get(URL)).json()["undo"] is not None
    await settings_store.put("bot", bot.model_copy(update={"rules": [BotRule(id="z", text="Другое")]}))
    assert (await owner.get(URL)).json()["undo"] is None
    assert (await owner.post(URL + "/undo", headers=csrf(owner))).status_code == 409
    assert (await current()).rules[0].text == "Другое"


async def test_errors(owner, llm):
    body = {"text": "не чиним мониторы"}
    assert (await owner.post(URL + "/preview", json=body)).status_code == 403  # CSRF
    assert (await owner.post(URL + "/preview", headers=csrf(owner), json={"text": "  "})).status_code == 422
    r = await owner.post(URL + "/preview", headers=csrf(owner), json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "bot_not_configured"
    await save()
    llm(LlmError("anthropic: APIConnectionError", retryable=False))
    assert (await owner.post(URL + "/preview", headers=csrf(owner), json=body)).status_code == 503
    r = await owner.post(URL + "/apply", headers=csrf(owner), json={"actions": [{"type": "rule_remove", "id": "gone"}]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "change_conflict"
    r = await owner.post(URL + "/apply", headers=csrf(owner), json={"actions": [{"type": "rule_add", "text": "  "}]})
    assert r.status_code == 409


async def test_needs_login(client):
    assert (await client.get(URL)).status_code == 401
