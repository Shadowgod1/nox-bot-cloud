"""Unit tests for deploy/cloud/nox-provisioner.py: ingress merge, Cloudflare calls and the job loop, with
stubbed HTTP and a fake iler-client.sh (no network, no real tokens, no docker).

    python -m pytest -q deploy/cloud/tests
"""

import base64
import os
import stat
import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "nox-provisioner.py"
_spec = importlib.util.spec_from_file_location("nox_provisioner", _PATH)
np = importlib.util.module_from_spec(_spec)
sys.modules["nox_provisioner"] = np
_spec.loader.exec_module(np)

TUNNEL = "11111111-2222-3333-4444-555555555555"
CATCH = {"service": "http_status:404"}
FAKE_CF_TOKEN = "cf-test-token-not-real"


# ---- ingress merge --------------------------------------------------------------------------


def test_merge_into_empty_adds_catch_all_last():
    rules, changed = np.merge_ingress([], "acme.example.kz", "http://127.0.0.1:8110")
    assert changed
    assert rules == [{"hostname": "acme.example.kz", "service": "http://127.0.0.1:8110"}, CATCH]


def test_merge_preserves_existing_rules_and_order():
    existing = [
        {"hostname": "bot.example.kz", "service": "http://127.0.0.1:8100", "originRequest": {"noTLSVerify": False}},
        {"hostname": "old.example.kz", "path": "/api", "service": "http://127.0.0.1:9000"},
        {"service": "http_status:404"},
    ]
    rules, changed = np.merge_ingress(existing, "acme.example.kz", "http://127.0.0.1:8110")
    assert changed
    assert rules[:2] == existing[:2]
    assert rules[2] == {"hostname": "acme.example.kz", "service": "http://127.0.0.1:8110"}
    assert rules[-1] == CATCH


def test_merge_is_idempotent():
    first, _ = np.merge_ingress([CATCH], "acme.example.kz", "http://127.0.0.1:8110")
    second, changed = np.merge_ingress(first, "ACME.example.kz", "http://127.0.0.1:8110")
    assert not changed and second == first


def test_merge_replaces_stale_rule_for_same_host():
    existing = [{"hostname": "acme.example.kz", "service": "http://127.0.0.1:8101"}, CATCH]
    rules, changed = np.merge_ingress(existing, "acme.example.kz", "http://127.0.0.1:8110")
    assert changed
    assert rules == [{"hostname": "acme.example.kz", "service": "http://127.0.0.1:8110"}, CATCH]


def test_merge_keeps_custom_catch_all_and_moves_it_last():
    existing = [{"service": "http_status:503"}, {"hostname": "x.example.kz", "service": "http://127.0.0.1:1"}]
    rules, _ = np.merge_ingress(existing, "acme.example.kz", "http://127.0.0.1:8110")
    assert np.is_catch_all(rules[-1])
    assert rules[-2]["hostname"] == "acme.example.kz"
    # a hostname-less rule that is not last is left where it was (Cloudflare would reject it anyway)
    assert {"service": "http_status:503"} in rules


def test_merge_keeps_path_rules_for_same_host():
    existing = [{"hostname": "acme.example.kz", "path": "/hook", "service": "http://127.0.0.1:7000"}, CATCH]
    rules, _ = np.merge_ingress(existing, "acme.example.kz", "http://127.0.0.1:8110")
    assert rules[0] == existing[0]
    assert rules[1] == {"hostname": "acme.example.kz", "service": "http://127.0.0.1:8110"}


def test_drop_ingress():
    existing = [{"hostname": "a.example.kz", "service": "s1"}, {"hostname": "acme.example.kz", "service": "s2"}, CATCH]
    rules, changed = np.drop_ingress(existing, "acme.example.kz")
    assert changed and rules == [existing[0], CATCH]
    again, changed = np.drop_ingress(rules, "acme.example.kz")
    assert not changed and again == rules


# ---- fakes ----------------------------------------------------------------------------------


class FakeHttp:
    """Portal internal API + Cloudflare API in memory."""

    def __init__(self, jobs=None, ingress=None, records=None):
        self.jobs = list(jobs or [])
        self.reports = {}
        self.config = {"ingress": list(ingress if ingress is not None else [CATCH]), "warp-routing": {"enabled": False}}
        self.records = list(records or [])
        self.calls = []
        self.fail_put = False

        # Cloudflare faults, consumed one per matching call: (method, path suffix, fault, before) where fault is
        # "timeout" (what http_json raises on a read timeout) or an HTTP status; before=True applies the request
        # first and then loses the answer (a POST that went through)
        self.faults = []

    def _fault(self, method, url):
        for i, (m, suffix, fault, before) in enumerate(self.faults):
            if m == method and url.split("?")[0].endswith(suffix):
                del self.faults[i]
                return fault, before
        return None, False

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        fault, before = self._fault(method, url)
        if fault is not None:
            if before:
                self._handle(method, url, headers, body)
            if fault == "timeout":
                raise np.TransientError(f"{method} cf.test: The read operation timed out")
            return fault, {"success": False, "errors": [{"code": 10000, "message": "upstream"}]}
        return self._handle(method, url, headers, body)

    def _handle(self, method, url, headers, body):
        if url.startswith("http://127.0.0.1:8099"):
            assert headers.get("X-Nox-Provisioner-Token") == "prov-token"
            path = url.split("8099", 1)[1]
            if path == "/internal/ping":
                return 200, {"ok": True}
            if path == "/internal/jobs/claim":
                return (200, self.jobs.pop(0)) if self.jobs else (204, None)
            if path == "/internal/stats":
                return 200, {"ok": True}
            job_id = int(path.split("/")[3])
            self.reports[job_id] = body
            return 200, {"ok": True}
        assert url.startswith("https://cf.test/client/v4"), url
        assert headers["Authorization"] == f"Bearer {FAKE_CF_TOKEN}"
        path = url.split("/client/v4", 1)[1]
        if path.endswith("/configurations"):
            assert f"/accounts/acc123/cfd_tunnel/{TUNNEL}/" in path
            if method == "GET":
                return 200, {"success": True, "result": {"config": self.config, "version": 3}}
            if self.fail_put:
                return 400, {"success": False, "errors": [{"code": 1055, "message": "bad ingress"}]}
            assert list(body) == ["config"]
            self.config = body["config"]
            return 200, {"success": True, "result": {"config": self.config, "version": 4}}
        assert path.startswith("/zones/zone123/dns_records")
        if method == "GET":
            name = path.split("name.exact=")[1].split("&")[0]
            return 200, {"success": True, "result": [r for r in self.records if r["name"] == name]}
        if method == "POST":
            rec = {**body, "id": f"rec{len(self.records) + 1}"}
            self.records.append(rec)
            return 200, {"success": True, "result": rec}
        rec_id = path.rsplit("/", 1)[1]
        if method == "PATCH":
            for r in self.records:
                if r["id"] == rec_id:
                    r.update(body)
            return 200, {"success": True, "result": {"id": rec_id}}
        if method == "DELETE":
            self.records = [r for r in self.records if r["id"] != rec_id]
            return 200, {"success": True, "result": {"id": rec_id}}
        raise AssertionError((method, url))


class FakeIlerClient:
    """Plays iler-client.sh / set-llm-keys.sh: create writes <dir>/.env like the real script + install.sh."""

    def __init__(self, clients_dir: Path, brand=True):
        self.dir = clients_dir
        self.brand = brand
        self.commands = []
        self.envs = []
        self.fail = set()  # subcommands that fail

    def __call__(self, cmd, env):
        cmd = [str(c) for c in cmd]
        self.commands.append(cmd)
        self.envs.append(env)
        if cmd[0] == "docker":
            if "docker" in self.fail:
                return 1, "Error response from daemon"
            return 0, "Container iler-core Started"
        if cmd[1].endswith("set-llm-keys.sh"):
            if "llm" in self.fail:
                return 1, "error: ILER_ANTHROPIC_KEY=sk-ant-api03-secret rejected"
            env_file = Path(cmd[3]) / ".env"
            env_file.write_text(env_file.read_text() + f"ILER_ANTHROPIC_KEY={env['ILER_ANTHROPIC_KEY']}\n")
            return 0, "ok Anthropic (Claude): ****abcd"
        sub = cmd[2]
        if sub == "--help":
            return 0, "create <name> --port N" + (" [--brand nox|iler]" if self.brand else "")
        if sub in self.fail:
            if sub == "create":
                (self.dir / cmd[3]).mkdir(parents=True, exist_ok=True)
            return 1, "==> creating\nsetup link: https://x.example.kz/setup?token=deadbeefsecret\nerror: boom"
        if sub == "create":
            slug = cmd[3]
            args = dict(zip(cmd[4::2], cmd[5::2]))
            d = self.dir / slug
            (d / "deploy").mkdir(parents=True)
            (d / ".env").write_text(
                f"ILER_PROJECT=iler-{slug}\nILER_HTTP_BIND=127.0.0.1\nILER_HTTP_PORT={args['--port']}\n"
                f"ILER_PUBLIC_URL={args['--public-url']}\nILER_MONTHLY_COINS={args.get('--coins', 0)}\n"
                "ILER_SETUP_TOKEN=0123456789abcdef0123456789abcdef0123456789abcdef\n"
            )
            if env and env.get("ILER_OWNER_EMAIL"):
                # like the real script: the owner from the environment into the seed .env, values single-quoted
                with (d / ".env").open("a", encoding="utf-8") as fh:
                    fh.write(f"ILER_OWNER_EMAIL={env['ILER_OWNER_EMAIL']}\nILER_OWNER_NAME='{env['ILER_OWNER_NAME']}'\n"
                             f"ILER_COMPANY='{env['ILER_COMPANY']}'\n"
                             f"ILER_OWNER_PASSWORD_HASH='{env['ILER_OWNER_PASSWORD_HASH']}'\n")
            (d / "deploy" / "set-llm-keys.sh").write_text("#!/bin/sh\n")
            return 0, f"ok client created\n  {args['--public-url']}/setup?token=0123456789abcdef"
        if sub == "remove":
            shutil.rmtree(self.dir / cmd[3], ignore_errors=True)
            return 0, "ok removed"
        if sub in ("stop", "start"):
            return 0, f"ok {sub}"
        raise AssertionError(cmd)


@pytest.fixture
def env(tmp_path):
    clients = tmp_path / "clients"
    clients.mkdir()
    iler = tmp_path / "bundle" / "deploy" / "cloud" / "iler-client.sh"
    iler.parent.mkdir(parents=True)
    iler.write_text("#!/bin/sh\n")
    cfg = np.Config.from_env({
        "NOX_PROVISIONER_TOKEN": "prov-token", "NOX_ILER_CLIENT": str(iler), "NOX_CLIENTS_DIR": str(clients),
        "NOX_DOMAIN": "example.kz", "NOX_PORT_MIN": "8110", "NOX_PORT_MAX": "8115",
        "NOX_DEFAULT_ANTHROPIC_KEY": "sk-ant-api03-default-key-xxxxxxxxxxxx",
        "CF_API_TOKEN": FAKE_CF_TOKEN, "CF_ACCOUNT_ID": "acc123", "CF_TUNNEL_ID": TUNNEL, "CF_ZONE_ID": "zone123",
        "CF_API_URL": "https://cf.test/client/v4",
    })
    return cfg, clients


def make(cfg, http, runner, listening=lambda p: False, setup_state=lambda p: True,
         unseal_fn=lambda blob: "sk-ant-api03-per-client-key-yyyyyyyy", sleeps=None):
    sleep = (lambda s: None) if sleeps is None else sleeps.append
    return np.Provisioner(cfg, np.Portal(cfg, http), np.Cloudflare(cfg, http, sleep=sleep), run=runner,
                          listening=listening,
                          unseal_fn=unseal_fn, setup_state=setup_state)


def create_job(job_id=1, slug="acme", sealed=None, coins=30000):
    return {"id": job_id, "kind": "create", "slug": slug, "coins": coins,
            "public_url": f"https://{slug}.example.kz", "llm_key_sealed": sealed}


# ---- config ---------------------------------------------------------------------------------


def test_config_problems(env):
    cfg, _ = env
    assert cfg.problems() == []
    bad = np.Config.from_env({"NOX_PORTAL_INTERNAL_URL": "http://bot.example.kz:8099"})
    problems = "\n".join(bad.problems())
    assert "NOX_PROVISIONER_TOKEN" in problems and "CF_API_TOKEN" in problems and "127.0.0.1" in problems


# ---- job loop -------------------------------------------------------------------------------


def test_create_job_end_to_end(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()], ingress=[{"hostname": "bot.example.kz", "service": "http://127.0.0.1:8100"},
                                                 CATCH])
    runner = FakeIlerClient(clients)
    p = make(cfg, http, runner, listening=lambda port: port == 8110)
    assert p.run_once() == 1
    report = http.reports[1]
    assert report == {"ok": True, "port": 8111, "admin_url": "https://acme.example.kz",
                      "setup_url": "https://acme.example.kz/setup?token=0123456789abcdef0123456789abcdef0123456789abcdef",
                      "owner_preset": False}
    create = next(c for c in runner.commands if c[2] == "create")
    assert create[3:] == ["acme", "--port", "8111", "--public-url", "https://acme.example.kz", "--coins", "30000",
                          "--brand", "nox"]
    # key went through the environment of set-llm-keys.sh, never argv
    llm_idx = next(i for i, c in enumerate(runner.commands) if c[1].endswith("set-llm-keys.sh"))
    assert runner.commands[llm_idx][2:] == ["--dir", str(clients / "acme"), "--yes"]
    assert runner.envs[llm_idx] == {"ILER_ANTHROPIC_KEY": "sk-ant-api03-default-key-xxxxxxxxxxxx",
                                    "ILER_MONTHLY_COINS": ""}
    assert not any("sk-ant" in " ".join(c) for c in runner.commands)
    # tunnel: existing rule kept, new one before the catch-all, other config keys preserved
    assert http.config["ingress"] == [{"hostname": "bot.example.kz", "service": "http://127.0.0.1:8100"},
                                      {"hostname": "acme.example.kz", "service": "http://127.0.0.1:8111"}, CATCH]
    assert http.config["warp-routing"] == {"enabled": False}
    assert http.records == [{"type": "CNAME", "name": "acme.example.kz", "content": f"{TUNNEL}.cfargotunnel.com",
                             "ttl": 1, "proxied": True, "comment": "Nox bot (nox-provisioner)", "id": "rec1"}]


def test_create_with_per_client_key(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job(sealed="c2VhbGVk")])
    runner = FakeIlerClient(clients)
    seen = []
    p = make(cfg, http, runner, unseal_fn=lambda blob: seen.append(blob) or "sk-ant-api03-per-client-key-yyyyyyyy")
    p.run_once()
    assert seen == ["c2VhbGVk"]
    llm_env = next(e for c, e in zip(runner.commands, runner.envs) if c[1].endswith("set-llm-keys.sh"))
    assert llm_env["ILER_ANTHROPIC_KEY"] == "sk-ant-api03-per-client-key-yyyyyyyy"
    assert http.reports[1]["ok"] is True


def test_create_without_brand_support_and_without_coins(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job(coins=None)])
    runner = FakeIlerClient(clients, brand=False)
    make(cfg, http, runner).run_once()
    create = next(c for c in runner.commands if c[2] == "create")
    assert "--brand" not in create and "--coins" not in create


def test_create_failure_cleans_up_and_redacts(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    runner = FakeIlerClient(clients)
    runner.fail.add("create")
    make(cfg, http, runner).run_once()
    report = http.reports[1]
    assert report["ok"] is False
    assert "boom" in report["error"]
    assert "deadbeefsecret" not in report["error"]
    assert any(c[2:] == ["remove", "acme", "--yes"] for c in runner.commands), "partial instance removed"
    assert not (clients / "acme").exists()
    assert http.config["ingress"] == [CATCH], "no tunnel change on failure"


def test_llm_key_failure_is_reported_and_retry_reuses_instance(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    runner = FakeIlerClient(clients)
    runner.fail.add("llm")
    make(cfg, http, runner).run_once()
    assert http.reports[1]["ok"] is False
    assert "sk-ant-api03-secret" not in http.reports[1]["error"]
    assert (clients / "acme" / ".env").is_file(), "installed instance is kept for the retry"
    # retry: same slug, the instance exists -> no second create, key and tunnel are done now
    runner.fail.clear()
    http.jobs.append(create_job(job_id=2))
    make(cfg, http, runner).run_once()
    assert http.reports[2]["ok"] is True and http.reports[2]["port"] == 8110
    assert sum(1 for c in runner.commands if c[2] == "create") == 1
    assert any(c[2:] == ["start", "acme"] for c in runner.commands)


def test_existing_instance_with_other_settings_is_refused(env):
    cfg, clients = env
    (clients / "acme").mkdir()
    (clients / "acme" / ".env").write_text("ILER_PROJECT=iler-acme\nILER_PUBLIC_URL=https://other.example.kz\n")
    http = FakeHttp(jobs=[create_job()])
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is False and "other settings" in http.reports[1]["error"]


def test_no_setup_link_when_owner_exists(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    make(cfg, http, FakeIlerClient(clients), setup_state=lambda p: False).run_once()
    assert http.reports[1]["ok"] is True and http.reports[1]["setup_url"] is None


def test_port_allocation_skips_used_and_reserved(env):
    cfg, clients = env
    for name, port in (("one", 8110), ("two", 8112)):
        (clients / name).mkdir()
        (clients / name / ".env").write_text(f"ILER_HTTP_PORT={port}\n")
    p = make(cfg, FakeHttp(), FakeIlerClient(clients), listening=lambda port: port == 8111)
    assert p.pick_port() == 8113
    p = make(cfg, FakeHttp(), FakeIlerClient(clients), listening=lambda port: True)
    with pytest.raises(np.ProvisionError):
        p.pick_port()


def test_missing_default_key_fails(env):
    cfg, clients = env
    cfg.default_key = ""
    http = FakeHttp(jobs=[create_job()])
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is False and "NOX_DEFAULT_ANTHROPIC_KEY" in http.reports[1]["error"]


def test_dns_conflict_is_not_overwritten(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()], records=[{"id": "x1", "type": "A", "name": "acme.example.kz",
                                                   "content": "203.0.113.10", "proxied": False}])
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is False and "do not point to the tunnel" in http.reports[1]["error"]
    assert http.records[0]["content"] == "203.0.113.10"


def test_dns_existing_unproxied_cname_gets_proxied(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()], records=[{"id": "x1", "type": "CNAME", "name": "acme.example.kz",
                                                   "content": f"{TUNNEL}.cfargotunnel.com", "proxied": False}])
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is True
    assert http.records == [{"id": "x1", "type": "CNAME", "name": "acme.example.kz",
                             "content": f"{TUNNEL}.cfargotunnel.com", "proxied": True}]


def test_cloudflare_error_is_reported_without_token(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.fail_put = True
    make(cfg, http, FakeIlerClient(clients)).run_once()
    err = http.reports[1]["error"]
    assert "1055" in err and FAKE_CF_TOKEN not in err


CONFIG_PATH = f"/cfd_tunnel/{TUNNEL}/configurations"


def test_cloudflare_read_timeout_is_retried(env):
    # job 15 on iler-cloud-01 (2026-12-03): one "GET api.cloudflare.com: The read operation timed out" failed a
    # create job whose instance was already up; a transient error must not fail the job
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.faults = [("GET", CONFIG_PATH, "timeout", False), ("GET", CONFIG_PATH, 503, False),
                   ("GET", "/dns_records", 429, False)]
    sleeps = []
    make(cfg, http, FakeIlerClient(clients), sleeps=sleeps).run_once()
    assert http.reports[1]["ok"] is True, http.reports[1]
    assert {"hostname": "acme.example.kz", "service": "http://127.0.0.1:8110"} in http.config["ingress"]
    assert len(http.records) == 1 and len(sleeps) == 3 and http.faults == []


def test_cloudflare_persistent_timeout_fails_and_keeps_the_instance(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.faults = [("GET", CONFIG_PATH, "timeout", False)] * 100
    runner = FakeIlerClient(clients)
    sleeps = []
    make(cfg, http, runner, sleeps=sleeps).run_once()
    err = http.reports[1]["error"]
    # the pauses grow and stop within the budget (10 min by default; 2+5+15+30+60*9 = 592 s, 15 attempts)
    assert sleeps[:6] == [2.0, 5.0, 15.0, 30.0, 60.0, 60.0] and sum(sleeps) <= cfg.cf_retry_seconds
    assert http.reports[1]["ok"] is False and "timed out" in err and f"({len(sleeps) + 1} attempts in" in err
    # the instance stays: the staff retry continues it instead of installing again
    assert (clients / "acme" / ".env").is_file() and not any(c[2:3] == ["remove"] for c in runner.commands)
    http.faults, http.jobs = [], [create_job(job_id=2)]  # Cloudflare answers again
    make(cfg, http, runner).run_once()
    assert http.reports[2]["ok"] is True


def test_cloudflare_errors_that_are_not_transient_are_not_retried(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.fail_put = True
    sleeps = []
    make(cfg, http, FakeIlerClient(clients), sleeps=sleeps).run_once()
    assert http.reports[1]["ok"] is False and sleeps == []
    assert sum(1 for c in http.calls if c[0] == "PUT") == 1


def test_dns_create_timeout_after_the_record_was_made_does_not_duplicate_it(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.faults = [("POST", "/dns_records", "timeout", True)]
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is True
    assert len(http.records) == 1 and sum(1 for c in http.calls if c[0] == "POST" and "dns_records" in c[1]) == 1


def test_dns_create_timeout_before_the_record_was_made_posts_again(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    http.faults = [("POST", "/dns_records", "timeout", False)]
    make(cfg, http, FakeIlerClient(clients)).run_once()
    assert http.reports[1]["ok"] is True and len(http.records) == 1


def test_http_json_raises_transient_error_on_timeout(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(np.urllib.request, "urlopen", boom)
    with pytest.raises(np.TransientError, match="api.cloudflare.com: The read operation timed out"):
        np.http_json("GET", "https://api.cloudflare.com/client/v4/x", {}, None)


def test_suspend_resume_remove(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner).run_once()
    http.jobs += [{"id": 2, "kind": "suspend", "slug": "acme"}, {"id": 3, "kind": "resume", "slug": "acme"},
                  {"id": 4, "kind": "remove", "slug": "acme"}]
    assert make(cfg, http, runner).run_once() == 3
    assert [http.reports[i]["ok"] for i in (2, 3, 4)] == [True, True, True]
    subs = [c[2:4] for c in runner.commands if c[2] in ("stop", "start", "remove")]
    assert subs == [["stop", "acme"], ["start", "acme"], ["remove", "acme"]]
    assert http.config["ingress"] == [CATCH]
    assert http.records == []
    # remove again: idempotent (no instance, no route)
    http.jobs.append({"id": 5, "kind": "remove", "slug": "acme"})
    make(cfg, http, runner).run_once()
    assert http.reports[5]["ok"] is True


def test_invalid_jobs_are_rejected(env):
    cfg, clients = env
    http = FakeHttp(jobs=[{"id": 7, "kind": "create", "slug": "../etc", "public_url": "x"},
                          {"id": 8, "kind": "explode", "slug": "acme"},
                          {"id": 9, "kind": "create", "slug": "acme", "public_url": "https://evil.example.com"}])
    runner = FakeIlerClient(clients)
    assert make(cfg, http, runner).run_once() == 3
    assert [http.reports[i]["ok"] for i in (7, 8, 9)] == [False, False, False]
    assert not [c for c in runner.commands if c[2] == "create"]


def test_max_jobs_per_run(env):
    cfg, clients = env
    cfg.max_jobs = 2
    http = FakeHttp(jobs=[{"id": i, "kind": "suspend", "slug": "acme"} for i in range(1, 5)])
    assert make(cfg, http, FakeIlerClient(clients)).run_once() == 2
    assert len(http.jobs) == 2


def test_child_env_drops_secrets(monkeypatch):
    monkeypatch.setenv("CF_API_TOKEN", "x")
    monkeypatch.setenv("NOX_PROVISIONER_TOKEN", "y")
    monkeypatch.setenv("NOX_DEFAULT_ANTHROPIC_KEY", "z")
    env = np.child_env({"ILER_ANTHROPIC_KEY": "k"})
    assert "CF_API_TOKEN" not in env and "NOX_PROVISIONER_TOKEN" not in env and "NOX_DEFAULT_ANTHROPIC_KEY" not in env
    assert env["ILER_ANTHROPIC_KEY"] == "k"


def test_redact():
    text = ("ILER_ANTHROPIC_KEY=sk-ant-api03-abc https://a.example.kz/setup?token=abc123 "
            "Authorization: Bearer xyz CF_API_TOKEN=tok")
    out = np.redact(text)
    for secret in ("sk-ant-api03-abc", "abc123", "xyz", "=tok"):
        assert secret not in out


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl CLI not available")
def test_unseal_roundtrip_with_openssl(tmp_path):
    crypto = pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    assert crypto
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    secret = "sk-ant-api03-" + "Z" * 40
    blob = base64.b64encode(key.public_key().encrypt(
        secret.encode(), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )).decode()
    assert np.unseal(blob, str(pem)) == secret
    with pytest.raises(np.ProvisionError):
        np.unseal("not base64!!", str(pem))


# ---- LLM gateway ----------------------------------------------------------------------------

GW_KEY = "nox_vk_" + "G" * 43


def gw_job(job_id=1, kind="create", sealed_llm=None):
    job = create_job(job_id=job_id, sealed=sealed_llm)
    job.update(kind=kind, gateway_key_sealed="c2VhbGVkLWd3")
    return job


def test_create_in_gateway_mode_writes_gateway_vars_only(env):
    cfg, clients = env
    cfg.gateway_url = "https://bot.example.kz"
    http = FakeHttp(jobs=[gw_job()])
    runner = FakeIlerClient(clients)
    seen = []
    p = make(cfg, http, runner, unseal_fn=lambda blob: seen.append(blob) or GW_KEY)
    p.run_once()
    assert http.reports[1]["ok"] is True, http.reports[1]
    assert seen == ["c2VhbGVkLWd3"]
    env_file = clients / "acme" / ".env"
    text = env_file.read_text()
    assert f"ILER_LLM_GATEWAY_KEY={GW_KEY}\n" in text
    assert "ILER_LLM_GATEWAY_URL=https://bot.example.kz\n" in text
    assert "ILER_TOPUP_URL=https://bot.noxsw.kz/cabinet\n" in text
    assert "ILER_MONTHLY_COINS=0\n" in text and "sk-ant" not in text
    if os.name != "nt":
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    # no real key path, no instance coin limit, key never on a command line, core restarted
    assert not any(c[1].endswith("set-llm-keys.sh") for c in runner.commands)
    create = next(c for c in runner.commands if c[2] == "create")
    assert "--coins" not in create
    assert not any(GW_KEY in " ".join(c) for c in runner.commands)
    docker = [c for c in runner.commands if c[0] == "docker"]
    assert docker and docker[-1][-4:] == ["up", "-d", "--no-build", "iler-core"]


def test_per_client_key_takes_precedence_over_gateway(env):
    cfg, clients = env
    http = FakeHttp(jobs=[gw_job(sealed_llm="cGVyLWNsaWVudA==")])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner).run_once()
    assert http.reports[1]["ok"] is True
    text = (clients / "acme" / ".env").read_text()
    assert "ILER_LLM_GATEWAY" not in text
    assert "ILER_ANTHROPIC_KEY=sk-ant-api03-per-client-key-yyyyyyyy" in text


def test_rekey_rewrites_env_and_drops_provider_keys(env):
    cfg, clients = env
    http = FakeHttp(jobs=[create_job()])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner).run_once()  # legacy instance with the default Anthropic key
    env_file = clients / "acme" / ".env"
    assert "ILER_ANTHROPIC_KEY=sk-ant" in env_file.read_text()
    http.jobs.append(gw_job(job_id=2, kind="rekey"))
    make(cfg, http, runner, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[2] == {"ok": True}
    text = env_file.read_text()
    assert f"ILER_LLM_GATEWAY_KEY={GW_KEY}" in text and "ILER_ANTHROPIC_KEY=\n" in text
    assert "ILER_PROJECT=iler-acme" in text, "other settings kept"
    # a second rekey replaces the key in place (one line)
    other = "nox_vk_" + "H" * 43
    http.jobs.append(gw_job(job_id=3, kind="rekey"))
    make(cfg, http, runner, unseal_fn=lambda blob: other).run_once()
    text = env_file.read_text()
    assert text.count("ILER_LLM_GATEWAY_KEY=") == 1 and other in text


def test_rekey_failures_are_reported(env):
    cfg, clients = env
    http = FakeHttp(jobs=[gw_job(kind="rekey")])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[1]["ok"] is False and "no instance" in http.reports[1]["error"]
    # bad unsealed value / docker failure
    make(cfg, FakeHttp(jobs=[create_job()]), runner).run_once()
    http.jobs.append(gw_job(job_id=2, kind="rekey"))
    make(cfg, http, runner, unseal_fn=lambda blob: "not-a-key").run_once()
    assert http.reports[2]["ok"] is False and "nox_vk_" in http.reports[2]["error"]
    runner.fail.add("docker")
    http.jobs.append(gw_job(job_id=3, kind="rekey"))
    make(cfg, http, runner, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[3]["ok"] is False and "iler-core" in http.reports[3]["error"]
    assert GW_KEY not in http.reports[3]["error"]


def test_env_set_matches_env_sh(tmp_path):
    f = tmp_path / ".env"
    f.write_text("A=1\nILER_X=old\nB=2\n")
    np.env_set(f, "ILER_X", "new=value with $dollar")
    np.env_set(f, "C", "3")
    assert f.read_text() == "A=1\nILER_X=new=value with $dollar\nB=2\nC=3\n"
    with pytest.raises(np.ProvisionError):
        np.env_set(f, "D", "two\nlines")


def test_gateway_url_config(env):
    cfg, _ = env
    assert np.Config.from_env({}).gateway_url == "https://bot.noxsw.kz"
    assert np.Config.from_env({"NOX_GATEWAY_URL": "http://172.17.0.1:8100/"}).gateway_url == "http://172.17.0.1:8100"
    cfg.gateway_url = "https://bot.example.kz/x y"
    assert any("NOX_GATEWAY_URL" in p for p in cfg.problems())


# ---- owner from the application (one account for cabinet and panel) ---------------------------

OWNER_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHRzYWx0c2FsdA$aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaA"


def owner_job(job_id=1, **extra):
    job = gw_job(job_id=job_id)
    job.update({"owner_email": " Owner@Salon.KZ ", "owner_name": "Айгерим", "company": "ТОО 'Aru' Beauty",
                "owner_password_hash": OWNER_HASH, **extra})
    return job


def test_owner_goes_through_env_not_argv_and_no_setup_link(env, capsys):
    cfg, clients = env
    http = FakeHttp(jobs=[owner_job()])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner, setup_state=lambda p: False, unseal_fn=lambda blob: GW_KEY).run_once()
    report = http.reports[1]
    assert report["ok"] is True, report
    assert report["owner_preset"] is True and report["setup_url"] is None
    create_idx = next(i for i, c in enumerate(runner.commands) if len(c) > 2 and c[2] == "create")
    # argv (visible in ps) has neither the hash nor the e-mail; the environment of iler-client.sh has them
    argv = " ".join(runner.commands[create_idx])
    assert "argon2" not in argv and "salon" not in argv.lower()
    assert runner.envs[create_idx] == {"ILER_OWNER_EMAIL": "owner@salon.kz", "ILER_OWNER_NAME": "Айгерим",
                                       "ILER_COMPANY": "ТОО ’Aru’ Beauty",
                                       "ILER_OWNER_PASSWORD_HASH": OWNER_HASH}
    for i, c in enumerate(runner.commands):
        assert not any("argon2" in str(a) for a in c)
        if i != create_idx:
            assert not (runner.envs[i] or {}).get("ILER_OWNER_PASSWORD_HASH"), c
    # core used the hash: it does not stay in .env (the restart afterwards drops it from the container too)
    text = (clients / "acme" / ".env").read_text(encoding="utf-8")
    assert "ILER_OWNER_PASSWORD_HASH=\n" in text and "argon2" not in text
    assert "ILER_OWNER_EMAIL=owner@salon.kz\n" in text
    docker = [c for c in runner.commands if c[0] == "docker"]
    assert docker, "iler-core restarted after the hash was removed"
    # never printed
    assert "argon2" not in capsys.readouterr().out


def test_owner_not_created_by_core_falls_back_to_setup_link(env):
    cfg, clients = env
    http = FakeHttp(jobs=[owner_job()])
    make(cfg, http, FakeIlerClient(clients), setup_state=lambda p: True, unseal_fn=lambda blob: GW_KEY).run_once()
    report = http.reports[1]
    assert report["owner_preset"] is False
    assert report["setup_url"].startswith("https://acme.example.kz/setup?token=")


def test_setup_state_unknown_keeps_the_hash_for_core(env):
    cfg, clients = env
    http = FakeHttp(jobs=[owner_job()])
    make(cfg, http, FakeIlerClient(clients), setup_state=lambda p: None, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[1]["owner_preset"] is True and http.reports[1]["setup_url"] is None
    assert f"ILER_OWNER_PASSWORD_HASH='{OWNER_HASH}'" in (clients / "acme" / ".env").read_text(encoding="utf-8")


@pytest.mark.parametrize("bad", [{"owner_email": "not an email"}, {"owner_password_hash": "plain-password"},
                                 {"owner_password_hash": "$argon2i$v=19$m=1,t=1,p=1$c2FsdA$aGFzaA"},
                                 {"owner_password_hash": OWNER_HASH + "'\nILER_X=1"}])
def test_unusable_owner_data_is_not_passed(env, bad):
    cfg, clients = env
    http = FakeHttp(jobs=[owner_job(**bad)])
    runner = FakeIlerClient(clients)
    make(cfg, http, runner, setup_state=lambda p: True, unseal_fn=lambda blob: GW_KEY).run_once()
    create_idx = next(i for i, c in enumerate(runner.commands) if len(c) > 2 and c[2] == "create")
    assert runner.envs[create_idx] is None
    assert http.reports[1]["owner_preset"] is False and http.reports[1]["setup_url"]


def test_retry_of_an_instance_with_preset_owner(env):
    cfg, clients = env
    http = FakeHttp(jobs=[owner_job()])
    runner = FakeIlerClient(clients)
    runner.fail.add("docker")  # the core restart after the gateway key fails: job failed, instance kept
    make(cfg, http, runner, setup_state=lambda p: False, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[1]["ok"] is False
    runner.fail.clear()
    http.jobs.append(owner_job(job_id=2))
    make(cfg, http, runner, setup_state=lambda p: False, unseal_fn=lambda blob: GW_KEY).run_once()
    assert http.reports[2]["ok"] is True and http.reports[2]["owner_preset"] is True
    assert http.reports[2]["setup_url"] is None


def test_owner_env_and_redaction():
    assert np.owner_env({"slug": "acme"}) is None
    env = np.owner_env({"owner_email": "a@b.kz", "owner_password_hash": OWNER_HASH, "owner_name": "A\nB\tC",
                        "company": None})
    assert env["ILER_OWNER_NAME"] == "A B C" and env["ILER_COMPANY"] == ""
    out = np.redact(f"ILER_OWNER_PASSWORD_HASH='{OWNER_HASH}' and {OWNER_HASH}")
    assert "c2FsdH" not in out and "aGFzaG" not in out


def test_cloudflare_retry_budget_from_env(env):
    cfg, clients = env
    assert cfg.cf_retry_seconds == 600
    cfg.cf_retry_seconds = 0  # NOX_CF_RETRY_SECONDS=0: no retries
    http = FakeHttp(jobs=[create_job()])
    http.faults = [("GET", CONFIG_PATH, 503, False)]
    sleeps = []
    make(cfg, http, FakeIlerClient(clients), sleeps=sleeps).run_once()
    assert http.reports[1]["ok"] is False and sleeps == [] and "HTTP 503" in http.reports[1]["error"]
    assert np.Config.from_env({"NOX_CF_RETRY_SECONDS": "120"}).cf_retry_seconds == 120


# ---- bot statistics -------------------------------------------------------------------------

STATS_ROW = {
    "wa": {"id": 1, "phone": "+7 701 234 56 78", "status": "open", "last_seen_at": "2026-12-03T12:46:07.538479+00:00",
           "last_error": "token=abcdef0123456789 failed", "send_failures": 0, "linked_at": "2026-12-01T09:00:00+00:00"},
    "conversations": 12, "conversations_30d": 9, "needs_operator": 1, "msgs_in_30d": 140, "msgs_bot_30d": 120,
    "msgs_operator_30d": 6, "bookings_30d": 4, "bookings_confirmed_30d": 3,
    "last_inbound_at": "2026-12-03T11:00:00+00:00", "inbound_failed_24h": 0,
}


class StatsRunner(FakeIlerClient):
    """docker exec <project>-postgres-1 ... answers with one JSON row (or fails for the listed projects)."""

    def __init__(self, clients_dir, rows=None, down=()):
        super().__init__(clients_dir)
        self.rows, self.down = rows or {}, set(down)

    def __call__(self, cmd, env):
        cmd = [str(c) for c in cmd]
        if cmd[:2] == ["docker", "exec"]:
            self.commands.append(cmd)
            project = cmd[2].removesuffix("-postgres-1")
            if project in self.down:
                return 1, "Error response from daemon: container is not running"
            return 0, np.json.dumps(self.rows.get(project, STATS_ROW)) + "\n"
        return super().__call__(cmd, env)


def stats_env(env, tmp_path):
    cfg, clients = env
    cfg.stats_stamp = str(tmp_path / "stats.stamp")
    for slug, port in (("acme", 8110), ("beta", 8111)):
        (clients / slug).mkdir()
        (clients / slug / ".env").write_text(f"ILER_PROJECT=iler-{slug}\nILER_HTTP_PORT={port}\n")
    return cfg, clients


def test_stats_are_collected_cleaned_and_sent(env, tmp_path):
    cfg, clients = stats_env(env, tmp_path)
    http = FakeHttp()
    runner = StatsRunner(clients, down={"iler-beta"})
    prov = make(cfg, http, runner)
    assert prov.collect_stats(now=1_000_000.0) == 2
    sent = [c for c in http.calls if c[1].endswith("/internal/stats")]
    assert len(sent) == 1
    bots = {b["slug"]: b for b in sent[0][3]["bots"]}
    acme = bots["acme"]
    assert acme["reachable"] is True and acme["wa_status"] == "open" and acme["wa_phone"] == "77012345678"
    assert acme["msgs_in_30d"] == 140 and acme["needs_operator"] == 1 and acme["bookings_confirmed_30d"] == 3
    assert acme["wa_linked_at"] == "2026-12-01T09:00:00+00:00" and "abcdef0123456789" not in acme["wa_error"]
    assert bots["beta"] == {"slug": "beta", "reachable": False, "error": bots["beta"]["error"]}
    assert "not running" in bots["beta"]["error"]
    # read-only query in the instance's own Postgres container, no message texts asked for
    q = [c for c in runner.commands if c[:2] == ["docker", "exec"]][0]
    assert q[2] == "iler-acme-postgres-1" and "SELECT json_build_object" in q[-1] and "text" not in q[-1].replace("'", "")


def test_stats_run_at_most_every_5_minutes(env, tmp_path):
    cfg, clients = stats_env(env, tmp_path)
    http = FakeHttp()
    prov = make(cfg, http, StatsRunner(clients))
    assert prov.collect_stats(now=2_000_000.0) == 2
    assert prov.collect_stats(now=2_000_000.0 + 60) == 0
    assert prov.collect_stats(now=2_000_000.0 + 301) == 2
    assert sum(1 for c in http.calls if c[1].endswith("/internal/stats")) == 2


def test_stats_can_be_switched_off_and_never_break_the_run(env, tmp_path):
    cfg, clients = stats_env(env, tmp_path)
    cfg.stats_every = 0
    http = FakeHttp()
    assert make(cfg, http, StatsRunner(clients)).collect_stats() == 0
    cfg.stats_every = 300

    def broken(method, url, headers, body):
        if url.endswith("/internal/stats"):
            return 500, {"error": "boom"}
        return http(method, url, headers, body)
    assert make(cfg, broken, StatsRunner(clients)).collect_stats(now=3_000_000.0) == 0


def test_clean_stats_drops_unknown_and_bad_values():
    out = np.clean_stats({"wa": {"status": "hacked", "phone": "abc", "linked_at": "yesterday", "evo_name": "x"},
                          "msgs_in_30d": -5, "conversations": "12", "bookings_30d": 3, "extra": "drop me"})
    assert out["wa_status"] is None and out["wa_phone"] is None and out["wa_linked_at"] is None
    assert out["msgs_in_30d"] == 0 and out["conversations"] == 0 and out["bookings_30d"] == 3
    assert "extra" not in out and "evo_name" not in out
    assert np.clean_stats(None)["wa_status"] is None
