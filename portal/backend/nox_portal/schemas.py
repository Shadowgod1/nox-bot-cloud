"""Request / response models. Responses never carry password hashes, codes, LLM keys or sealed blobs."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from nox_portal import slugs
from nox_portal.security import MAX_PASSWORD, validate_password

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[0-9 ()-]{7,24}$")
_LLM_KEY_RE = re.compile(r"^sk-ant-[A-Za-z0-9._-]{16,240}$")


def _email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("неверный e-mail")
    return value


def _phone(value: str) -> str:
    value = value.strip()
    if not _PHONE_RE.match(value) or sum(c.isdigit() for c in value) < 7:
        raise ValueError("неверный номер телефона")
    return value


def _slug(value: str) -> str:
    value = slugs.normalize(value)
    err = slugs.check(value)
    if err:
        raise ValueError(err)
    return value


def _text(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("поле не может быть пустым")
    return value


def _consent(value: bool) -> bool:
    if value is not True:
        raise ValueError("нужно согласие на обработку персональных данных")
    return value


def _code(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[0-9]{6}", value):
        raise ValueError("код — 6 цифр")
    return value


def _llm_key(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if not _LLM_KEY_RE.match(value):
        raise ValueError("ключ Anthropic должен начинаться с sk-ant- и содержать только латиницу, цифры, . _ -")
    return value


Email = Annotated[str, AfterValidator(_email)]
LoginEmail = Annotated[str, Field(max_length=320), AfterValidator(lambda v: v.strip().lower())]
NewPassword = Annotated[str, AfterValidator(validate_password)]
Slug = Annotated[str, Field(max_length=64), AfterValidator(_slug)]
Code = Annotated[str, Field(max_length=12), AfterValidator(_code)]
Text200 = Annotated[str, Field(max_length=200), AfterValidator(_text)]


class Register(BaseModel):
    company: Text200
    contact_name: Text200
    email: Email
    phone: Annotated[str, Field(max_length=32), AfterValidator(_phone)]
    slug: Slug
    password: NewPassword
    consent: Annotated[bool, AfterValidator(_consent)]


class EmailOnly(BaseModel):
    email: LoginEmail


class Verify(BaseModel):
    email: LoginEmail
    code: Code


class Credentials(BaseModel):
    email: LoginEmail
    password: str = Field(max_length=MAX_PASSWORD)


class ResetConfirm(BaseModel):
    email: LoginEmail
    code: Code
    password: NewPassword


class Ok(BaseModel):
    ok: bool = True


class SlugCheck(BaseModel):
    slug: str
    available: bool
    message: str | None = None
    # a free address close to the requested one (slug-2, slug-3, ...) when it is taken or reserved
    suggestion: str | None = None


Status = Literal["new", "verified", "awaiting_invoice", "payment_pending", "awaiting_payment", "approved",
                 "provisioning", "active", "failed", "rejected", "suspended", "removed"]
PayMethod = Literal["invoice", "online"]
InvoiceKind = Literal["subscription", "renewal", "topup", "upgrade"]


class ClientMe(BaseModel):
    kind: Literal["client"] = "client"
    email: str
    company: str
    contact_name: str
    phone: str
    slug: str
    bot_host: str
    status: Status
    admin_url: str | None
    reject_reason: str | None
    setup_link_available: bool
    tariff: str | None
    invoice_no: str | None
    invoice_amount: int | None
    created_at: datetime
    # the bot uses the Nox LLM gateway: balance, usage and top-ups are shown in the cabinet
    llm_enabled: bool = False
    local_install: bool = False
    # invoice | online | free | None (chosen before this field existed)
    pay_method: str | None = None
    # checkout page of the latest pending online payment for the subscription / upgrade
    payment_url: str | None = None
    # Free trial: suspended at this moment unless moved to a paid tariff
    free_until: datetime | None = None
    # unpaid (renewal overdue) | trial_ended | None
    suspend_reason: str | None = None
    # a Free account asked a manager for an invoice for this paid tariff
    upgrade_tariff: str | None = None
    # "Попросить помочь с настройкой": when asked, and when a manager marked that they got in touch
    setup_help_requested_at: datetime | None = None
    setup_help_contacted_at: datetime | None = None
    # the bot panel's owner was created from this account: log in there with the cabinet e-mail and password
    owner_preset: bool = False


class SetupLink(BaseModel):
    setup_url: str


class StaffMe(BaseModel):
    kind: Literal["staff"] = "staff"
    id: int
    email: str
    name: str
    role: Literal["admin", "viewer"] = "admin"


class BotStats(BaseModel):
    """What the bot itself reports (via the provisioner): WhatsApp and activity of the last 30 days."""
    collected_at: datetime
    reachable: bool
    error: str | None = None
    wa_status: Literal["open", "connecting", "close", "degraded"] | None = None
    wa_phone: str | None = None
    wa_linked_at: datetime | None = None
    wa_last_seen_at: datetime | None = None
    wa_error: str | None = None
    conversations: int = 0
    conversations_30d: int = 0
    needs_operator: int = 0
    msgs_in_30d: int = 0
    msgs_bot_30d: int = 0
    msgs_operator_30d: int = 0
    bookings_30d: int = 0
    bookings_confirmed_30d: int = 0
    last_inbound_at: datetime | None = None
    inbound_failed_24h: int = 0


class BotRow(BaseModel):
    """One bot in the staff overview. Coins of the current period come from the LLM gateway wallet (None when
    the account has no period: a per-client key, or the bot is not created yet)."""
    id: int
    company: str
    slug: str
    status: Status
    tariff: str | None
    admin_url: str | None
    local_install: bool
    monthly_limit: int | None
    coins_left: int | None
    spent: float | None
    period_end: datetime | None
    trial_end: datetime | None
    coins_30d: float
    requests_30d: int
    last_used_at: datetime | None
    stats: BotStats | None = None


class BotTotals(BaseModel):
    bots: int
    active: int
    coins_30d: float
    usd_30d: float
    wa_connected: int = 0
    conversations_30d: int = 0
    msgs_in_30d: int = 0
    msgs_bot_30d: int = 0
    msgs_operator_30d: int = 0
    bookings_30d: int = 0
    needs_operator: int = 0


class DayCoins(BaseModel):
    day: str  # YYYY-MM-DD, Asia/Almaty
    coins: float


class Funnel(BaseModel):
    """Applications registered in the last 30 days and how far they got."""
    registered: int
    verified: int
    tariff_chosen: int
    bot_created: int
    wa_connected: int
    paid: int


class BotsOverview(BaseModel):
    bots: list[BotRow]
    totals: BotTotals
    daily: list[DayCoins] = []
    funnel: Funnel | None = None


class StatsItem(BaseModel):
    """One bot in a provisioner upload (deploy/cloud/nox-provisioner.py clean_stats)."""
    slug: Annotated[str, Field(max_length=40)]
    reachable: bool
    error: Annotated[str | None, Field(max_length=300)] = None
    wa_status: Literal["open", "connecting", "close", "degraded"] | None = None
    wa_phone: Annotated[str | None, Field(max_length=20, pattern=r"^\d*$")] = None
    wa_linked_at: datetime | None = None
    wa_last_seen_at: datetime | None = None
    wa_error: Annotated[str | None, Field(max_length=300)] = None
    conversations: int = Field(0, ge=0)
    conversations_30d: int = Field(0, ge=0)
    needs_operator: int = Field(0, ge=0)
    msgs_in_30d: int = Field(0, ge=0)
    msgs_bot_30d: int = Field(0, ge=0)
    msgs_operator_30d: int = Field(0, ge=0)
    bookings_30d: int = Field(0, ge=0)
    bookings_confirmed_30d: int = Field(0, ge=0)
    last_inbound_at: datetime | None = None
    inbound_failed_24h: int = Field(0, ge=0)


class StatsUpload(BaseModel):
    bots: Annotated[list[StatsItem], Field(max_length=2000)]


class Approve(BaseModel):
    # None: the tariff's coins
    coins: int | None = Field(None, ge=0, le=999_999_999)
    slug: Slug | None = None
    # staff may set the tariff on approval (e.g. Free even when it is hidden from clients)
    tariff: str | None = Field(None, max_length=32)
    # write-only: sealed for the provisioner immediately, never stored in clear or returned
    anthropic_key: Annotated[str | None, Field(max_length=256), AfterValidator(_llm_key)] = None


class MarkPaid(Approve):
    """Record a payment (ledger row) and approve in the same transaction; coins default to the tariff's."""
    amount_kzt: int = Field(gt=0, le=1_000_000_000)
    reference: str = Field("", max_length=200)
    note: str = Field("", max_length=1000)


class Reject(BaseModel):
    reason: Annotated[str, Field(min_length=3, max_length=1000)]


class RemoveConfirm(BaseModel):
    confirm_slug: str = Field(max_length=64)


class JobOut(BaseModel):
    id: int
    kind: str
    status: str
    slug: str
    coins: int | None
    has_custom_key: bool
    has_gateway_key: bool = False
    error: str | None
    created_at: datetime
    claimed_at: datetime | None
    finished_at: datetime | None


class AuditOut(BaseModel):
    id: int
    action: str
    staff_email: str | None
    account_id: int | None
    company: str | None
    details: dict
    ip: str | None
    created_at: datetime


class ApplicationListItem(BaseModel):
    id: int
    company: str
    contact_name: str
    email: str
    phone: str
    slug: str
    status: Status
    coins_limit: int | None
    tariff: str | None
    created_at: datetime
    updated_at: datetime


class ApplicationDetail(ApplicationListItem):
    bot_host: str
    admin_url: str | None
    port: int | None
    reject_reason: str | None
    last_error: str | None
    email_verified_at: datetime | None
    register_ip: str | None
    invoice_no: str | None
    invoice_amount: int | None
    invoice_issued_at: datetime | None
    local_install: bool = False
    pay_method: str | None = None
    invoice_note: str = ""
    free_until: datetime | None = None
    suspend_reason: str | None = None
    upgrade_tariff: str | None = None
    period_end: datetime | None = None
    # the period ends within NOX_RENEWAL_INVOICE_DAYS (or has ended) and no renewal invoice is issued yet
    renewal_due: bool = False
    # "Пополнить через менеджера": open request (created_at) waiting for a top-up invoice
    topup_requested_at: datetime | None = None
    setup_help_requested_at: datetime | None = None
    setup_help_contacted_at: datetime | None = None
    online_payments: list["OnlinePaymentOut"] = []
    llm: "LlmBalance | None" = None
    stats: "BotStats | None" = None
    keys: list["KeyOut"] = []
    invoices: list["InvoiceListItem"] = []
    payments: list["PaymentOut"]
    jobs: list[JobOut]
    audit: list[AuditOut]


class TariffOut(BaseModel):
    code: str
    name: str
    price_kzt: int
    coins: int
    description: str
    # Free: false when every test place is taken (NOX_FREE_MAX_ACTIVE)
    available: bool = True
    # about how many client dialogs the coins pay for (tariffs.dialogs)
    dialogs: int | None = None


class TariffChoice(BaseModel):
    tariff: str = Field(max_length=32)
    # paid tariffs: invoice (a manager issues it) or online (only when a provider is configured)
    method: PayMethod = "invoice"


class TopupChoice(BaseModel):
    method: PayMethod = "invoice"


class TopupOut(BaseModel):
    # request: a manager will issue the invoice; invoice: an unpaid top-up invoice exists; online: go to redirect_url
    kind: Literal["request", "invoice", "online"]
    invoice_number: str | None = None
    redirect_url: str | None = None


class CheckoutOut(BaseModel):
    redirect_url: str | None = None
    qr_payload: str | None = None


class IssueInvoice(BaseModel):
    kind: InvoiceKind
    # subscription / upgrade: tariff (default: the client's choice); renewal: the account's tariff
    tariff: str | None = Field(None, max_length=32)
    # default: the tariff price (top-up: the pack price)
    amount_kzt: int | None = Field(None, gt=0, le=1_000_000_000)
    # top-up only: coins of the pack (default tariffs.TOPUP)
    coins: int | None = Field(None, gt=0, le=999_999_999)
    comment: str = Field("", max_length=500)


class IssuedInvoice(BaseModel):
    ok: bool = True
    number: str
    amount_kzt: int


class OnlinePaymentOut(BaseModel):
    id: int
    purpose: str
    amount_kzt: int
    provider: str
    provider_payment_id: str | None
    status: str
    invoice_no: str | None
    created_at: datetime
    updated_at: datetime


class MockResult(BaseModel):
    result: Literal["succeeded", "failed"]


class Seller(BaseModel):
    name: str
    bin: str
    address: str
    bank: str
    iik: str
    bik: str
    kbe: str
    phone: str


class Invoice(BaseModel):
    number: str
    issued_at: datetime
    due_days: int
    amount_kzt: int
    tariff: TariffOut
    buyer_company: str
    buyer_contact: str
    buyer_email: str
    buyer_phone: str
    bot_host: str
    seller: Seller
    paid: bool
    # subscription: the first invoice; renewal: next month; topup: coin pack; upgrade: Free -> paid tariff
    kind: InvoiceKind = "subscription"
    comment: str = ""
    period_start: datetime | None = None
    period_end: datetime | None = None


class PaymentOut(BaseModel):
    id: int
    invoice_no: str | None
    tariff: str | None
    amount_kzt: int
    method: str
    reference: str
    note: str
    staff_email: str | None
    created_at: datetime


class StaffConfig(BaseModel):
    tariffs: list[TariffOut]
    coin_presets: list[int]
    instance_domain: str
    custom_key_supported: bool
    topup: TariffOut | None = None
    gateway_url: str = ""
    online_payments: bool = False


# ---- LLM gateway: balance, usage, keys, invoices ----------------------------------------------


class LlmBalance(BaseModel):
    coins_left: int
    monthly_limit: int
    monthly_coins: float
    topup_coins: float
    spent: float
    period_start: datetime | None
    period_end: datetime | None
    status: Literal["active", "suspended", "revoked"]
    # about how many client dialogs coins_left is enough for (tariffs.dialogs)
    dialogs_left: int = 0
    # Free (test): the coins work until the trial ends, not until period_end
    trial_end: datetime | None = None


class UsageDay(BaseModel):
    day: str
    coins: float


class UsageModel(BaseModel):
    provider: str
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    coins: float


class UsageOut(BaseModel):
    balance: LlmBalance
    by_day: list[UsageDay]
    by_model: list[UsageModel]


class KeyOut(BaseModel):
    id: int
    prefix: str
    status: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class InvoiceListItem(BaseModel):
    id: int | None
    number: str
    kind: InvoiceKind
    tariff: str | None
    amount_kzt: int
    coins: int | None
    issued_at: datetime | None
    period_start: datetime | None
    paid: bool


class MarkInvoicePaid(BaseModel):
    amount_kzt: int = Field(gt=0, le=1_000_000_000)
    reference: str = Field("", max_length=200)
    note: str = Field("", max_length=1000)


class KeyIssued(BaseModel):
    ok: bool = True
    prefix: str
    # the full key, only for local installs (shown once); cloud keys travel sealed to the provisioner
    key: str | None = None
    job_id: int | None = None


class LocalAccount(BaseModel):
    company: Text200
    contact_name: Text200
    email: Email
    phone: Annotated[str, Field(max_length=32), AfterValidator(_phone)]
    slug: Slug
    tariff: str = Field(max_length=32)
    coins: int | None = Field(None, ge=0, le=999_999_999)


class LocalAccountCreated(BaseModel):
    account_id: int
    prefix: str
    key: str


# ---- internal (provisioner) -----------------------------------------------------------------


class ClaimedJob(BaseModel):
    id: int
    kind: str
    slug: str
    coins: int | None
    public_url: str
    # base64 RSA-OAEP ciphertext for the provisioner's private key, or None (use the default key)
    llm_key_sealed: str | None
    # the account's LLM gateway virtual key (nox_vk_...), sealed the same way; create / rekey jobs.
    # A per-client llm_key_sealed takes precedence (the instance then talks to Anthropic directly).
    gateway_key_sealed: str | None = None
    # create jobs only: the panel owner is created from the application (one account for cabinet and panel).
    # owner_password_hash is the cabinet's argon2id hash (core verifies it as is); the internal API on 127.0.0.1
    # is the only place it leaves the database, and the provisioner hands it on through the environment.
    owner_email: str | None = None
    owner_name: str | None = None
    company: str | None = None
    owner_password_hash: str | None = None


class JobResult(BaseModel):
    ok: bool
    port: int | None = Field(None, ge=1, le=65535)
    admin_url: Annotated[str | None, Field(max_length=300)] = None
    setup_url: Annotated[str | None, Field(max_length=500)] = None
    error: Annotated[str | None, Field(max_length=2000)] = None
    # create: the instance's owner was created from owner_* of the job (no setup link)
    owner_preset: bool = False


ApplicationDetail.model_rebuild()
