#!/usr/bin/env python3
"""Nox provisioner: turns approved portal applications into running bot instances (host side, root).

  python3 nox-provisioner.py once     # claim and process queued jobs, then exit (systemd timer)
  python3 nox-provisioner.py check    # validate config, reach the portal and Cloudflare; changes nothing

Runs from nox-provisioner.service (deploy/cloud/systemd/) with EnvironmentFile=/etc/nox-portal/provisioner.env
(root-only). The portal container has no docker socket and no root: it only queues jobs. This script polls
the portal's internal API on 127.0.0.1 with a shared token, and for each job:

  create  -> iler-client.sh create <slug> --port <free> [--coins N] --public-url https://<slug>.<domain>
             [--brand nox] with the owner from the application in its environment (ILER_OWNER_EMAIL,
             ILER_OWNER_NAME, ILER_COMPANY, ILER_OWNER_PASSWORD_HASH: never argv, ps shows argv), LLM access (see
             below), Cloudflare tunnel ingress rule + proxied CNAME, then reports port, admin URL and either
             owner_preset (core created the owner: the client logs in with the cabinet e-mail and password) or the
             one-time setup URL (older portal / core, or unusable owner data)
  suspend -> iler-client.sh stop <slug>
  resume  -> iler-client.sh start <slug>
  remove  -> iler-client.sh remove <slug> --yes, then the tunnel rule and the CNAME are removed
  rekey   -> writes a reissued LLM gateway key into the instance .env and restarts iler-core

LLM access of a new instance, in this order:
  1. a per-client Anthropic key (llm_key_sealed) -> set-llm-keys.sh, the bot talks to Anthropic directly;
  2. the portal's LLM gateway (gateway_key_sealed, the usual case) -> ILER_LLM_GATEWAY_URL (NOX_GATEWAY_URL)
     and ILER_LLM_GATEWAY_KEY (+ ILER_TOPUP_URL from NOX_TOPUP_URL) in <dir>/.env (mode 600), the
     provider keys ILER_*_KEY are emptied and
     ILER_MONTHLY_COINS is 0 (the portal meters coins), then iler-core is restarted;
  3. neither (a job queued before the gateway existed) -> NOX_DEFAULT_ANTHROPIC_KEY via set-llm-keys.sh.

Never logs secrets: keys, tokens and setup links are redacted from every line it prints or reports.
Python 3 standard library only; RSA unsealing uses the openssl CLI.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
GATEWAY_KEY_RE = re.compile(r"^nox_vk_[A-Za-z0-9_-]{20,128}$")
PROVIDER_KEYS = ("ILER_ANTHROPIC_KEY", "ILER_OPENAI_KEY", "ILER_GEMINI_KEY")
CF_API = "https://api.cloudflare.com/client/v4"
TOKEN_HEADER = "X-Nox-Provisioner-Token"
# environment variables never passed to child processes (iler-client.sh, install.sh, docker)
SECRET_ENV = ("NOX_PROVISIONER_TOKEN", "NOX_DEFAULT_ANTHROPIC_KEY", "CF_API_TOKEN")

_REDACT = [
    (re.compile(r"sk-ant-[A-Za-z0-9._-]+"), "sk-ant-***"),
    (re.compile(r"(token=)[^\s&\"']+", re.IGNORECASE), r"\1***"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"((?:_KEY|_TOKEN|_PASSWORD|_SECRET|_HASH)=)\S+"), r"\1***"),
    (re.compile(r"\$argon2[a-z]*\$[^\s'\"]+"), "$argon2***"),
    (re.compile(r"\x1b\[[0-9;]*m"), ""),
]


def redact(text: str) -> str:
    for pattern, repl in _REDACT:
        text = pattern.sub(repl, text)
    return text


def log(msg: str) -> None:
    print(redact(msg), flush=True)


class ProvisionError(Exception):
    """A job failed; the message is safe to report (already redacted)."""

    def __init__(self, message: str):
        super().__init__(redact(message)[:2000])


class TransientError(ProvisionError):
    """The request may not have reached the server or its answer was lost (timeout, connection error, 429/5xx):
    worth repeating an idempotent call."""


# ---- configuration --------------------------------------------------------------------------


@dataclass
class Config:
    portal_url: str = "http://127.0.0.1:8099"
    token: str = ""
    key_file: str = "/etc/nox-portal/provisioner-key.pem"
    default_key: str = ""
    gateway_url: str = "https://bot.noxsw.kz"
    topup_url: str = "https://bot.noxsw.kz/cabinet"
    iler_client: str = "/opt/iler/bundle/deploy/cloud/iler-client.sh"
    clients_dir: str = "/opt/iler/clients"
    domain: str = "noxsw.kz"
    port_min: int = 8110
    port_max: int = 8999
    reserved_ports: set[int] = field(default_factory=lambda: {8099, 8100})
    cf_token: str = ""
    cf_account: str = ""
    cf_tunnel: str = ""
    cf_zone: str = ""
    cf_api: str = CF_API
    cf_retry_seconds: int = 600
    stats_every: int = 300
    stats_stamp: str = "/run/nox-provisioner.stats"
    max_jobs: int = 5

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        e = os.environ if env is None else env
        reserved = {int(p) for p in re.split(r"[,\s]+", e.get("NOX_RESERVED_PORTS", "8099,8100")) if p.isdigit()}
        return cls(
            portal_url=e.get("NOX_PORTAL_INTERNAL_URL", cls.portal_url).rstrip("/"),
            token=e.get("NOX_PROVISIONER_TOKEN", ""),
            key_file=e.get("NOX_PROVISIONER_KEY_FILE", cls.key_file),
            default_key=e.get("NOX_DEFAULT_ANTHROPIC_KEY", ""),
            gateway_url=(e.get("NOX_GATEWAY_URL") or cls.gateway_url).rstrip("/"),
            topup_url=e.get("NOX_TOPUP_URL") or cls.topup_url,
            iler_client=e.get("NOX_ILER_CLIENT", cls.iler_client),
            clients_dir=e.get("NOX_CLIENTS_DIR", cls.clients_dir).rstrip("/"),
            domain=e.get("NOX_DOMAIN", cls.domain),
            port_min=int(e.get("NOX_PORT_MIN", cls.port_min)),
            port_max=int(e.get("NOX_PORT_MAX", cls.port_max)),
            reserved_ports=reserved,
            cf_token=e.get("CF_API_TOKEN", ""),
            cf_account=e.get("CF_ACCOUNT_ID", ""),
            cf_tunnel=e.get("CF_TUNNEL_ID", ""),
            cf_zone=e.get("CF_ZONE_ID", ""),
            cf_api=e.get("CF_API_URL", CF_API).rstrip("/"),
            cf_retry_seconds=max(0, int(e.get("NOX_CF_RETRY_SECONDS", cls.cf_retry_seconds))),
            max_jobs=int(e.get("NOX_MAX_JOBS_PER_RUN", cls.max_jobs)),
            stats_every=max(0, int(e.get("NOX_STATS_EVERY_SECONDS", cls.stats_every))),
        )

    def problems(self) -> list[str]:
        out = []
        for name, value in (("NOX_PROVISIONER_TOKEN", self.token), ("CF_API_TOKEN", self.cf_token),
                            ("CF_ACCOUNT_ID", self.cf_account), ("CF_TUNNEL_ID", self.cf_tunnel),
                            ("CF_ZONE_ID", self.cf_zone)):
            if not value:
                out.append(f"{name} is not set")
        if urllib.parse.urlsplit(self.portal_url).hostname not in ("127.0.0.1", "::1"):
            out.append("NOX_PORTAL_INTERNAL_URL must point to 127.0.0.1 (the internal API is loopback-only)")
        if not Path(self.iler_client).is_file():
            out.append(f"NOX_ILER_CLIENT not found: {self.iler_client}")
        if not (1024 < self.port_min <= self.port_max < 65536):
            out.append("NOX_PORT_MIN / NOX_PORT_MAX are not a valid range")
        if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]_-]+(/[A-Za-z0-9._/-]*)?", self.gateway_url):
            out.append("NOX_GATEWAY_URL must be an http(s) URL without spaces or quotes")
        return out


# ---- HTTP (stdlib) --------------------------------------------------------------------------

HttpFn = Callable[[str, str, dict, "dict | None"], "tuple[int, dict | None]"]


def http_json(method: str, url: str, headers: dict, body: dict | None = None) -> tuple[int, dict | None]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={**headers, **({"Content-Type": "application/json"} if data else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https/loopback URLs
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    except (urllib.error.URLError, OSError) as exc:  # timeouts are OSError (TimeoutError / socket.timeout)
        raise TransientError(f"{method} {urllib.parse.urlsplit(url).netloc}: {getattr(exc, 'reason', exc)}") from None
    if not raw:
        return status, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, {"raw": raw[:300].decode("utf-8", "replace")}


# ---- owner of a new instance ----------------------------------------------------------------

# the same e-mail and hash shapes iler-client.sh accepts; anything else -> no owner data, the setup link is used
OWNER_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
OWNER_HASH_RE = re.compile(r"^\$argon2id\$v=[0-9]+\$m=[0-9]+,t=[0-9]+,p=[0-9]+\$[A-Za-z0-9+/]+={0,2}\$[A-Za-z0-9+/]+={0,2}$")
OWNER_TEXT_MAX = 200


def _owner_text(value: object) -> str:
    """Name / company for a single-quoted .env value: one line, no single quotes, no control characters."""
    text = " ".join(str(value or "").split())
    text = "".join(ch for ch in text if ch.isprintable()).replace("'", "\u2019")
    return text[:OWNER_TEXT_MAX]


def owner_env(job: dict) -> dict[str, str] | None:
    """Environment for iler-client.sh create with the owner from the application, or None (older portal, or
    unusable values: the instance then gets the one-time setup link as before). Never logged."""
    email = str(job.get("owner_email") or "").strip().lower()
    password_hash = str(job.get("owner_password_hash") or "").strip()
    if not email and not password_hash:
        return None
    if len(email) > 254 or not OWNER_EMAIL_RE.match(email) or not OWNER_HASH_RE.match(password_hash):
        log(f"{job.get('slug')}: owner data from the portal is not usable; the setup link will be used")
        return None
    return {"ILER_OWNER_EMAIL": email, "ILER_OWNER_NAME": _owner_text(job.get("owner_name")),
            "ILER_COMPANY": _owner_text(job.get("company")), "ILER_OWNER_PASSWORD_HASH": password_hash}


# ---- portal internal API --------------------------------------------------------------------


class Portal:
    def __init__(self, cfg: Config, http: HttpFn = http_json):
        self.cfg, self.http = cfg, http

    def _headers(self) -> dict:
        return {TOKEN_HEADER: self.cfg.token}

    def ping(self) -> None:
        status, _ = self.http("GET", f"{self.cfg.portal_url}/internal/ping", self._headers(), None)
        if status != 200:
            raise ProvisionError(f"portal internal API answered {status} (token wrong?)")

    def claim(self) -> dict | None:
        status, body = self.http("POST", f"{self.cfg.portal_url}/internal/jobs/claim", self._headers(), None)
        if status == 204:
            return None
        if status != 200 or not body:
            raise ProvisionError(f"claim failed: HTTP {status}")
        return body

    def send_stats(self, bots: list[dict]) -> None:
        status, body = self.http("POST", f"{self.cfg.portal_url}/internal/stats", self._headers(), {"bots": bots})
        if status != 200:
            raise ProvisionError(f"stats upload failed: HTTP {status} {json.dumps(body)[:300]}")

    def report(self, job_id: int, result: dict) -> None:
        status, body = self.http("POST", f"{self.cfg.portal_url}/internal/jobs/{job_id}/result", self._headers(),
                                 result)
        if status != 200:
            raise ProvisionError(f"report for job {job_id} failed: HTTP {status} {json.dumps(body)[:300]}")


# ---- Cloudflare ------------------------------------------------------------------------------


def is_catch_all(rule: dict) -> bool:
    return not rule.get("hostname") and not rule.get("path")


def merge_ingress(ingress: list[dict], host: str, service: str) -> tuple[list[dict], bool]:
    """Put `host -> service` into a tunnel ingress list. Keeps every other rule in its order, replaces an
    older rule for the same host (without path), and keeps a catch-all last (adds http_status:404 if none)."""
    host = host.lower()
    rules = [dict(r) for r in ingress]
    current = [r for r in rules if (r.get("hostname") or "").lower() == host and not r.get("path")]
    if len(current) == 1 and current[0].get("service") == service and rules and is_catch_all(rules[-1]):
        return rules, False
    rules = [r for r in rules if not ((r.get("hostname") or "").lower() == host and not r.get("path"))]
    if not rules or not is_catch_all(rules[-1]):
        rules.append({"service": "http_status:404"})
    rules.insert(len(rules) - 1, {"hostname": host, "service": service})
    return rules, rules != [dict(r) for r in ingress]


def drop_ingress(ingress: list[dict], host: str) -> tuple[list[dict], bool]:
    host = host.lower()
    rules = [dict(r) for r in ingress if not ((r.get("hostname") or "").lower() == host and not r.get("path"))]
    if not rules or not is_catch_all(rules[-1]):
        rules.append({"service": "http_status:404"})
    return rules, rules != [dict(r) for r in ingress]


# pauses between attempts of a Cloudflare call (the last one repeats) until their sum would pass
# cfg.cf_retry_seconds (NOX_CF_RETRY_SECONDS, default 10 min). With the 30 s read timeout per attempt the worst
# case stays well below the portal's job timeout (NOX_JOB_TIMEOUT_MINUTES, 30).
CF_BACKOFF = (2.0, 5.0, 15.0, 30.0, 60.0)


class Cloudflare:
    """Remotely managed tunnel (dashboard config): GET/PUT /accounts/{a}/cfd_tunnel/{t}/configurations,
    DNS via /zones/{z}/dns_records. Token scopes: Account / Cloudflare Tunnel / Edit, Zone / DNS / Edit.

    A transient failure (timeout, connection error, 429, 5xx) of an idempotent call is repeated for up to
    cfg.cf_retry_seconds of pauses: a slow or degraded api.cloudflare.com must not fail a job whose instance is
    already running. POST is not repeated here; ensure_dns re-checks the records before posting again."""

    def __init__(self, cfg: Config, http: HttpFn = http_json, sleep: Callable[[float], None] = time.sleep):
        self.cfg, self.http, self.sleep = cfg, http, sleep

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        where = f"Cloudflare {method} {path.split('?')[0]}"
        waited, attempt = 0.0, 0
        while True:
            attempt += 1
            try:
                status, data = self.http(method, f"{self.cfg.cf_api}{path}",
                                         {"Authorization": f"Bearer {self.cfg.cf_token}"}, body)
                transient = None if status != 429 and status < 500 else f"HTTP {status}"
            except TransientError as exc:
                status, data, transient = 0, None, str(exc)
            if transient is None:
                break
            pause = CF_BACKOFF[min(attempt, len(CF_BACKOFF)) - 1]
            if method == "POST" or waited + pause > self.cfg.cf_retry_seconds:
                tries = f" ({attempt} attempts in {waited:.0f}s)" if attempt > 1 else ""
                raise TransientError(f"{where}: {transient}{tries}")
            log(f"{where}: {transient}; attempt {attempt}, retrying in {pause:.0f}s")
            self.sleep(pause)
            waited += pause
        if not data or not data.get("success", False) or status >= 300:
            errors = (data or {}).get("errors") or []
            detail = "; ".join(f"{e.get('code')}: {e.get('message')}" for e in errors if isinstance(e, dict))
            raise ProvisionError(f"{where} -> HTTP {status} {detail}".strip())
        return data

    @property
    def target(self) -> str:
        return f"{self.cfg.cf_tunnel}.cfargotunnel.com"

    def _config_path(self) -> str:
        return f"/accounts/{self.cfg.cf_account}/cfd_tunnel/{self.cfg.cf_tunnel}/configurations"

    def get_config(self) -> dict:
        result = self._call("GET", self._config_path()).get("result") or {}
        return dict(result.get("config") or {})

    def put_ingress(self, config: dict, ingress: list[dict]) -> None:
        # PUT replaces the whole config: send everything we got back, with the new ingress list
        self._call("PUT", self._config_path(), {"config": {**config, "ingress": ingress}})

    def ensure_route(self, host: str, port: int) -> None:
        config = self.get_config()
        ingress, changed = merge_ingress(config.get("ingress") or [], host, f"http://127.0.0.1:{port}")
        if changed:
            self.put_ingress(config, ingress)
            log(f"tunnel: {host} -> http://127.0.0.1:{port}")
        else:
            log(f"tunnel: {host} already routed")
        self.ensure_dns(host)

    def _records(self, host: str) -> list[dict]:
        query = urllib.parse.urlencode({"name.exact": host, "per_page": 50})
        return list(self._call("GET", f"/zones/{self.cfg.cf_zone}/dns_records?{query}").get("result") or [])

    def _ours(self, records: list[dict]) -> list[dict]:
        return [r for r in records if r.get("type") == "CNAME" and (r.get("content") or "").lower() == self.target]

    def ensure_dns(self, host: str) -> None:
        records = self._records(host)
        ours = self._ours(records)
        if ours:
            if not ours[0].get("proxied"):
                self._call("PATCH", f"/zones/{self.cfg.cf_zone}/dns_records/{ours[0]['id']}", {"proxied": True})
                log(f"dns: {host} now proxied")
            else:
                log(f"dns: {host} already points to the tunnel")
            return
        if records:
            kinds = ", ".join(sorted({str(r.get("type")) for r in records}))
            raise ProvisionError(f"DNS already has {kinds} record(s) for {host} that do not point to the tunnel; "
                                 "not touching them, fix in the Cloudflare dashboard")
        record = {"type": "CNAME", "name": host, "content": self.target, "ttl": 1, "proxied": True,
                  "comment": "Nox bot (nox-provisioner)"}
        try:
            self._call("POST", f"/zones/{self.cfg.cf_zone}/dns_records", record)
        except TransientError as exc:
            # the record may have been created before the answer was lost: look before posting again
            if self._ours(self._records(host)):
                log(f"dns: CNAME {host} -> tunnel created (answer lost: {exc})")
                return
            log(f"dns: {exc}; posting the CNAME again")
            self._call("POST", f"/zones/{self.cfg.cf_zone}/dns_records", record)
        log(f"dns: CNAME {host} -> tunnel created")

    def remove_route(self, host: str) -> None:
        config = self.get_config()
        ingress, changed = drop_ingress(config.get("ingress") or [], host)
        if changed:
            self.put_ingress(config, ingress)
            log(f"tunnel: {host} removed")
        for r in self._records(host):
            if r.get("type") == "CNAME" and (r.get("content") or "").lower() == self.target:
                self._call("DELETE", f"/zones/{self.cfg.cf_zone}/dns_records/{r['id']}")
                log(f"dns: CNAME {host} deleted")


# ---- host helpers ---------------------------------------------------------------------------

RunFn = Callable[[list, "dict | None"], "tuple[int, str]"]


def child_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV and not k.startswith("CF_")}
    env.update(extra or {})
    return env


def run_cmd(cmd: list, extra_env: dict | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run([str(c) for c in cmd], env=child_env(extra_env), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, f"{type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def tail(output: str, lines: int = 12) -> str:
    kept = [ln for ln in redact(output).splitlines() if ln.strip()]
    return "\n".join(kept[-lines:])


def env_get(path: Path, key: str) -> str:
    """First KEY=value line, value taken literally (same as deploy/lib/env.sh env_get)."""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(key + "="):
                return line[len(key) + 1:]
    except OSError:
        pass
    return ""


def env_set(path: Path, key: str, value: str) -> None:
    """Replace or append KEY=value, value taken literally (same as deploy/lib/env.sh env_set). Written to a
    temporary file next to it (mode 600) and renamed over it, so the file is never half-written."""
    if "\n" in value or "\r" in value:
        raise ProvisionError(f"refusing a multi-line value for {key}")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if line.startswith(key + "="):
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{key}={value}")
    tmp = path.with_name(f".{path.name}.nox-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(out) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def unseal(blob: str, key_file: str) -> str:
    """Open an RSA-OAEP-SHA256 blob sealed by the portal; the plaintext goes through a pipe, never argv."""
    import base64

    try:
        ciphertext = base64.b64decode(blob, validate=True)
    except ValueError:
        raise ProvisionError("sealed key is not valid base64") from None
    try:
        proc = subprocess.run(
            ["openssl", "pkeyutl", "-decrypt", "-inkey", key_file, "-pkeyopt", "rsa_padding_mode:oaep",
             "-pkeyopt", "rsa_oaep_md:sha256", "-pkeyopt", "rsa_mgf1_md:sha256"],
            input=ciphertext, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProvisionError(f"openssl failed: {type(exc).__name__}") from None
    if proc.returncode != 0:
        raise ProvisionError("could not unseal the per-client key (wrong provisioner key pair?)")
    return proc.stdout.decode("utf-8").strip()


# ---- bot statistics ------------------------------------------------------------------------

# One JSON row from an instance database: WhatsApp state and activity counters. Counts only, never message
# texts or client contacts. to_jsonb(wa_instance) keeps it working on instances with fewer columns.
STATS_SQL = """SELECT json_build_object(
 'wa', (SELECT to_jsonb(w) - 'evo_name' FROM wa_instance w WHERE id = 1),
 'conversations', (SELECT count(*) FROM conversations),
 'conversations_30d', (SELECT count(*) FROM conversations WHERE last_message_at > now() - interval '30 days'),
 'needs_operator', (SELECT count(*) FROM conversations WHERE status = 'needs_operator'),
 'msgs_in_30d', (SELECT count(*) FROM messages WHERE direction = 'in' AND created_at > now() - interval '30 days'),
 'msgs_bot_30d', (SELECT count(*) FROM messages WHERE author = 'bot' AND created_at > now() - interval '30 days'),
 'msgs_operator_30d', (SELECT count(*) FROM messages WHERE author = 'operator'
                       AND created_at > now() - interval '30 days'),
 'bookings_30d', (SELECT count(*) FROM booking_requests WHERE created_at > now() - interval '30 days'),
 'bookings_confirmed_30d', (SELECT count(*) FROM booking_requests WHERE status = 'confirmed'
                            AND created_at > now() - interval '30 days'),
 'last_inbound_at', (SELECT max(created_at) FROM messages WHERE direction = 'in'),
 'inbound_failed_24h', (SELECT count(*) FROM inbound_events WHERE status = 'failed'
                        AND created_at > now() - interval '1 day')
)"""
STATS_COUNTS = ("conversations", "conversations_30d", "needs_operator", "msgs_in_30d", "msgs_bot_30d",
                "msgs_operator_30d", "bookings_30d", "bookings_confirmed_30d", "inbound_failed_24h")
WA_STATUSES = ("open", "connecting", "close", "degraded")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ][0-9:.]+(Z|[+-]\d{2}(:?\d{2})?)?$")


def _ts(value: object) -> str | None:
    return value if isinstance(value, str) and TS_RE.match(value) else None


def clean_stats(raw: object) -> dict:
    """Whitelist and type-check what an instance reported: numbers, timestamps, a known WhatsApp status, the
    WhatsApp number as digits and a short redacted error. Anything else is dropped."""
    data = raw if isinstance(raw, dict) else {}
    out: dict = {k: int(v) if isinstance(v, int) and v >= 0 else 0 for k, v in
                 ((k, data.get(k)) for k in STATS_COUNTS)}
    out["last_inbound_at"] = _ts(data.get("last_inbound_at"))
    wa = data.get("wa") if isinstance(data.get("wa"), dict) else {}
    status = wa.get("status")
    out["wa_status"] = status if status in WA_STATUSES else None
    out["wa_phone"] = re.sub(r"\D", "", str(wa.get("phone") or ""))[:20] or None
    out["wa_linked_at"] = _ts(wa.get("linked_at"))
    out["wa_last_seen_at"] = _ts(wa.get("last_seen_at"))
    error = wa.get("last_error")
    out["wa_error"] = redact(" ".join(str(error).split()))[:200] if error else None
    return out


# ---- jobs -----------------------------------------------------------------------------------


class Provisioner:
    def __init__(self, cfg: Config, portal: Portal, cf: Cloudflare, run: RunFn = run_cmd,
                 listening: Callable[[int], bool] = port_listening,
                 unseal_fn: Callable[[str], str] | None = None,
                 setup_state: Callable[[int], "bool | None"] | None = None):
        self.cfg, self.portal, self.cf, self.run, self.listening = cfg, portal, cf, run, listening
        self.unseal = unseal_fn or (lambda blob: unseal(blob, cfg.key_file))
        self.setup_state = setup_state or self._setup_state
        self._brand: bool | None = None

    # -- helpers --

    def client_dir(self, slug: str) -> Path:
        return Path(self.cfg.clients_dir) / slug

    def host(self, slug: str) -> str:
        return f"{slug}.{self.cfg.domain}"

    def supports_brand(self) -> bool:
        if self._brand is None:
            rc, out = self.run(["bash", self.cfg.iler_client, "--help"], None)
            self._brand = rc == 0 and "--brand" in out
            if not self._brand:
                log("warning: iler-client.sh has no --brand option yet; instance created with its default brand")
        return self._brand

    def used_ports(self) -> set[int]:
        used = set(self.cfg.reserved_ports)
        for env in Path(self.cfg.clients_dir).glob("*/.env"):
            value = env_get(env, "ILER_HTTP_PORT")
            if value.isdigit():
                used.add(int(value))
        return used

    def pick_port(self) -> int:
        used = self.used_ports()
        for port in range(self.cfg.port_min, self.cfg.port_max + 1):
            if port not in used and not self.listening(port):
                return port
        raise ProvisionError(f"no free port in {self.cfg.port_min}-{self.cfg.port_max}")

    def _setup_state(self, port: int, attempts: int = 30, pause: float = 2.0) -> bool | None:
        """needs_setup of the instance; None if core does not answer within about a minute."""
        for attempt in range(attempts):
            try:
                status, body = http_json("GET", f"http://127.0.0.1:{port}/api/setup/state", {}, None)
            except ProvisionError:
                status, body = 0, None
            if status == 200 and body:
                return bool(body.get("needs_setup"))
            if attempt + 1 < attempts:
                time.sleep(pause)
        return None

    def iler(self, *args, env: dict | None = None) -> str:
        rc, out = self.run(["bash", self.cfg.iler_client, *[str(a) for a in args]], env)
        if rc != 0:
            raise ProvisionError(f"iler-client.sh {args[0]} {args[1] if len(args) > 1 else ''} failed (exit {rc}):\n"
                                 f"{tail(out)}")
        return out

    # -- kinds --

    def do_create(self, job: dict) -> dict:
        slug, public_url = job["slug"], job["public_url"]
        if public_url != f"https://{self.host(slug)}":
            raise ProvisionError(f"unexpected public_url {public_url} for {slug}")
        directory = self.client_dir(slug)
        env_file = directory / ".env"
        if env_file.is_file():
            # a retry after a lost report, or after a failure past the install step: reuse the instance
            if env_get(env_file, "ILER_PROJECT") != f"iler-{slug}" or env_get(env_file, "ILER_PUBLIC_URL") != public_url:
                raise ProvisionError(f"{directory} exists with other settings; inspect it (iler-client.sh list)")
            port = int(env_get(env_file, "ILER_HTTP_PORT") or 0)
            if not port:
                raise ProvisionError(f"{env_file} has no ILER_HTTP_PORT")
            log(f"{slug}: instance exists on port {port}, continuing")
            self.iler("start", slug)
        else:
            port = self.pick_port()
            owner = owner_env(job)
            coins = job.get("coins")
            args = ["create", slug, "--port", port, "--public-url", public_url]
            # gateway mode: the portal meters coins, the instance keeps no limit of its own
            if coins is not None and not self.gateway_mode(job):
                args += ["--coins", int(coins)]
            if self.supports_brand():
                args += ["--brand", "nox"]
            log(f"{slug}: creating instance on 127.0.0.1:{port}"
                + (" with the owner from the application" if owner else ""))
            try:
                # the owner (with the cabinet password hash) goes through the environment, never argv
                self.iler(*args, env=owner)
            except ProvisionError:
                if directory.exists():
                    # created by this attempt: leave nothing half-installed, so a retry starts clean
                    log(f"{slug}: create failed, removing the partial instance")
                    self.run(["bash", self.cfg.iler_client, "remove", slug, "--yes"], None)
                raise
        # core creates the owner from ILER_OWNER_* on start (iler-client.sh waits until it is healthy)
        needs_setup = self.setup_state(port)
        owner_in_env = bool(env_get(env_file, "ILER_OWNER_EMAIL"))
        owner_preset = owner_in_env and needs_setup is not True
        if needs_setup is not None and env_get(env_file, "ILER_OWNER_PASSWORD_HASH"):
            # core has used it (or refused it): the hash does not stay in .env; the restart below drops it from
            # the container environment too
            env_set(env_file, "ILER_OWNER_PASSWORD_HASH", "")
        self.set_llm_key(job, directory)
        self.cf.ensure_route(self.host(slug), port)
        token = env_get(env_file, "ILER_SETUP_TOKEN")
        setup_url = None
        if owner_preset:
            log(f"{slug}: owner created from the application; the client logs in with the cabinet password")
        elif token and needs_setup:
            setup_url = f"{public_url}/setup?token={token}"
        elif token:
            log(f"{slug}: owner account already exists (or setup state unknown); no setup link reported")
        return {"ok": True, "port": port, "admin_url": public_url, "setup_url": setup_url,
                "owner_preset": owner_preset}

    @staticmethod
    def gateway_mode(job: dict) -> bool:
        return not job.get("llm_key_sealed") and bool(job.get("gateway_key_sealed"))

    def restart_core(self, directory: Path) -> None:
        rc, out = self.run(["docker", "compose", "--project-directory", directory, "-f", directory / "compose.yml",
                            "--env-file", directory / ".env", "up", "-d", "--no-build", "iler-core"], None)
        if rc != 0:
            raise ProvisionError(f"restarting iler-core failed (exit {rc}):\n{tail(out)}")

    def set_gateway_key(self, job: dict, directory: Path) -> None:
        """ILER_LLM_GATEWAY_URL / _KEY into the instance .env; no provider key stays on the instance."""
        key = self.unseal(job["gateway_key_sealed"])
        if not GATEWAY_KEY_RE.match(key):
            raise ProvisionError("the unsealed gateway key does not look like nox_vk_...")
        env_file = directory / ".env"
        if not env_file.is_file():
            raise ProvisionError(f"{env_file} not found")
        env_set(env_file, "ILER_LLM_GATEWAY_URL", self.cfg.gateway_url)
        env_set(env_file, "ILER_LLM_GATEWAY_KEY", key)
        if self.cfg.topup_url and re.fullmatch(r"https://[^\s'\"]+", self.cfg.topup_url):
            env_set(env_file, "ILER_TOPUP_URL", self.cfg.topup_url)  # "Пополнить" in the bot admin
        for name in PROVIDER_KEYS:
            if env_get(env_file, name):
                env_set(env_file, name, "")
        env_set(env_file, "ILER_MONTHLY_COINS", "0")
        self.restart_core(directory)
        log(f"{job['slug']}: LLM gateway key set ({key[:13]}..., {self.cfg.gateway_url})")

    def set_llm_key(self, job: dict, directory: Path) -> None:
        sealed = job.get("llm_key_sealed")
        if self.gateway_mode(job):
            self.set_gateway_key(job, directory)
            return
        key = self.unseal(sealed) if sealed else self.cfg.default_key
        if not key:
            raise ProvisionError("no Anthropic key: neither a per-client key nor NOX_DEFAULT_ANTHROPIC_KEY is set")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", key):
            raise ProvisionError("the Anthropic key has characters set-llm-keys.sh does not accept")
        script = directory / "deploy" / "set-llm-keys.sh"
        # non-interactive mode of set-llm-keys.sh: values come from the environment, never from argv
        rc, out = self.run(["bash", script, "--dir", directory, "--yes"],
                           {"ILER_ANTHROPIC_KEY": key, "ILER_MONTHLY_COINS": ""})
        if rc != 0:
            raise ProvisionError(f"set-llm-keys.sh failed (exit {rc}):\n{tail(out)}")
        log(f"{job['slug']}: LLM key set ({'per-client' if sealed else 'default'})")

    def do_rekey(self, job: dict) -> dict:
        directory = self.client_dir(job["slug"])
        if not (directory / ".env").is_file():
            raise ProvisionError(f"no instance {job['slug']} on this host")
        if not job.get("gateway_key_sealed"):
            raise ProvisionError("rekey job without a key")
        self.set_gateway_key(job, directory)
        return {"ok": True}

    def do_suspend(self, job: dict) -> dict:
        self.iler("stop", job["slug"])
        return {"ok": True}

    def do_resume(self, job: dict) -> dict:
        self.iler("start", job["slug"])
        return {"ok": True}

    def do_remove(self, job: dict) -> dict:
        slug = job["slug"]
        if (self.client_dir(slug) / ".env").is_file():
            self.iler("remove", slug, "--yes")
        else:
            log(f"{slug}: no instance on this host, removing the tunnel route only")
        self.cf.remove_route(self.host(slug))
        return {"ok": True}

    def process(self, job: dict) -> dict:
        kind, slug = job.get("kind"), str(job.get("slug", ""))
        if not SLUG_RE.match(slug):
            return {"ok": False, "error": f"invalid slug {slug!r}"}
        handler = {"create": self.do_create, "suspend": self.do_suspend, "resume": self.do_resume,
                   "remove": self.do_remove, "rekey": self.do_rekey}.get(str(kind))
        if handler is None:
            return {"ok": False, "error": f"unknown job kind {kind!r}"}
        log(f"job {job['id']}: {kind} {slug}")
        try:
            result = handler(job)
        except ProvisionError as exc:
            log(f"job {job['id']}: failed: {exc}")
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - report anything, never crash the loop
            log(f"job {job['id']}: unexpected error {type(exc).__name__}: {exc}")
            return {"ok": False, "error": redact(f"internal error: {type(exc).__name__}: {exc}")}
        log(f"job {job['id']}: done")
        return result

    def instance_stats(self, slug: str) -> dict:
        """Counters of one instance (read-only query in its own Postgres container)."""
        env_file = self.client_dir(slug) / ".env"
        project = env_get(env_file, "ILER_PROJECT")
        if not re.fullmatch(r"iler-[a-z0-9-]+", project):
            return {"slug": slug, "reachable": False, "error": "no ILER_PROJECT in .env"}
        rc, out = self.run(["docker", "exec", f"{project}-postgres-1", "sh", "-c",
                            'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -XAtq -v ON_ERROR_STOP=1 -c "$0"',
                            STATS_SQL], None)
        if rc != 0:
            return {"slug": slug, "reachable": False, "error": tail(out, 2)[:200] or f"exit {rc}"}
        try:
            raw = json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"slug": slug, "reachable": False, "error": "unreadable stats output"}
        return {"slug": slug, "reachable": True, **clean_stats(raw)}

    def collect_stats(self, now: float | None = None) -> int:
        """Every cfg.stats_every seconds: counters of every instance on this host to the portal. Never fails the
        run (the jobs matter more); the stamp file keeps the 5 s timer from querying the bots each time."""
        if not self.cfg.stats_every:
            return 0
        now = time.time() if now is None else now
        stamp = Path(self.cfg.stats_stamp)
        try:
            if now - stamp.stat().st_mtime < self.cfg.stats_every:
                return 0
        except OSError:
            pass
        try:
            stamp.touch()
            os.utime(stamp, (now, now))
        except OSError as exc:
            log(f"stats: cannot write {stamp}: {exc}")
            return 0
        bots = []
        for env in sorted(Path(self.cfg.clients_dir).glob("*/.env")):
            slug = env.parent.name
            if SLUG_RE.match(slug):
                bots.append(self.instance_stats(slug))
        if not bots:
            return 0
        try:
            self.portal.send_stats(bots)
        except ProvisionError as exc:
            log(f"stats: {exc}")
            return 0
        return len(bots)

    def run_once(self) -> int:
        processed = 0
        while processed < self.cfg.max_jobs:
            job = self.portal.claim()
            if job is None:
                break
            result = self.process(job)
            try:
                self.portal.report(job["id"], result)
            except ProvisionError as exc:
                # the portal marks the job failed after its timeout; a retry reuses the instance
                log(f"job {job['id']}: could not report the result: {exc}")
            processed += 1
        return processed


# ---- main -----------------------------------------------------------------------------------


def _lock() -> object:
    import fcntl

    handle = open("/run/nox-provisioner.lock", "w")  # noqa: SIM115 - held for the process lifetime
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another nox-provisioner run is active; exiting")
        sys.exit(0)
    return handle


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "once"
    if command in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cfg = Config.from_env()
    problems = cfg.problems()
    if problems:
        for p in problems:
            log(f"config error: {p}")
        return 2
    portal, cf = Portal(cfg), Cloudflare(cfg)
    if command == "check":
        try:
            portal.ping()
            log("portal internal API: ok")
            ingress = cf.get_config().get("ingress") or []
            log(f"cloudflare tunnel config: ok ({len(ingress)} ingress rules)")
            cf._records(f"bot.{cfg.domain}")
            log("cloudflare DNS: ok")
        except ProvisionError as exc:
            log(f"check failed: {exc}")
            return 1
        log(f"LLM gateway for new instances: {cfg.gateway_url}")
        if not cfg.gateway_url.startswith("https://"):
            log("warning: NOX_GATEWAY_URL is not https; use it only for an address inside this host")
        if not Path(cfg.key_file).is_file():
            log(f"warning: {cfg.key_file} missing; per-client keys cannot be unsealed")
        return 0
    if command != "once":
        log(f"unknown command: {command}")
        return 2
    if os.geteuid() != 0:
        log("run as root (systemd nox-provisioner.service)")
        return 2
    lock = _lock()
    started = time.monotonic()
    try:
        prov = Provisioner(cfg, portal, cf)
        count = prov.run_once()
        prov.collect_stats()
    except ProvisionError as exc:
        log(f"error: {exc}")
        return 1
    finally:
        del lock
    if count:
        log(f"processed {count} job(s) in {time.monotonic() - started:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
