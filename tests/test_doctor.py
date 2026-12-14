"""`sportsbot doctor` preflight checks (offline paths)."""

import pytest

from pathlib import Path

from typer.testing import CliRunner

from sportsbot.bot.doctor import (
    FAIL,
    PASS,
    WARN,
    check_mode,
    check_params,
    check_ratings,
    check_secrets,
    check_storage,
    run_checks,
    worst_level,
)
from sportsbot.cli import app

REPO_ROOT = Path(__file__).resolve().parents[1]


def by_name(checks):
    return {c.name: c for c in checks}


def test_live_gate_semantics(monkeypatch):
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    c = by_name(check_mode({"mode": "live"}))["config.live_gate"]
    assert c.level == WARN and "force paper" in c.detail
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    c = by_name(check_mode({"mode": "live"}))["config.live_gate"]
    assert c.level == PASS and "armed" in c.detail
    assert by_name(check_mode({}))["config.live_gate"].level == PASS


def test_param_sanity_catches_bad_knobs():
    bad = {"bankroll": {"kelly_multiplier": 1.5},
           "positions": {"exit_edge": 0.05, "stop_fraction": 1.2}}
    named = by_name(check_params(bad))
    assert named["params.kelly"].level == FAIL
    assert named["params.positions"].level == FAIL
    assert worst_level(check_params({})) == PASS  # defaults are sane
    # a null YAML value is a FAIL row, never a traceback
    broken = check_params({"bankroll": {"kelly_multiplier": None}})
    assert broken[0].level == FAIL and "unparseable" in broken[0].detail


def test_missing_db_is_reported_not_created(tmp_path):
    path = tmp_path / "nope" / "s.sqlite"
    checks = check_storage({"storage": {"sqlite_path": str(path)}})
    assert checks[0].level == WARN and "does not exist" in checks[0].detail
    assert not path.exists()  # the doctor must not create it


def test_storage_and_ratings(tmp_path):
    from sportsbot.data.store import Store

    cfg = {"storage": {"sqlite_path": str(tmp_path / "s.sqlite"),
                       "ratings_dir": str(tmp_path / "ratings")},
           "sports": {"tennis": {"enabled": True}}}
    store = Store(cfg["storage"]["sqlite_path"])  # bot has run: DB exists
    named = by_name(check_storage(cfg))
    assert named["storage.schema"].level == PASS
    assert named["storage.kv"].level == PASS
    assert named["storage.kill_switch"].level == PASS
    row = store.conn.execute(
        "SELECT COUNT(*) FROM kv WHERE key LIKE 'doctor:%'").fetchone()
    assert row[0] == 0  # probe cleaned up
    rat = by_name(check_ratings(cfg))
    assert rat["ratings.tennis"].level == WARN  # missing -> cold model
    (tmp_path / "ratings").mkdir()
    (tmp_path / "ratings" / "tennis.json").write_text("{}")
    assert by_name(check_ratings(cfg))["ratings.tennis"].level == PASS


def test_secrets_presence_only(monkeypatch):
    monkeypatch.delenv("KALSHI_API_KEY_ID", raising=False)
    monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH", raising=False)
    named = by_name(check_secrets({"mode": "paper", "exchange": "kalshi"}))
    assert named["secrets.KALSHI_API_KEY_ID"].level == WARN   # paper: soft
    named = by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))
    assert named["secrets.KALSHI_API_KEY_ID"].level == FAIL   # live: hard
    # values never leak into details
    monkeypatch.setenv("KALSHI_API_KEY_ID", "super-secret-id")
    named = by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))
    assert "super-secret-id" not in named["secrets.KALSHI_API_KEY_ID"].detail


def test_cli_doctor_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    result = CliRunner().invoke(
        app, ["doctor", "--offline",
              "--config", str(REPO_ROOT / "config" / "default.yaml")])
    assert result.exit_code == 0, result.output   # WARNs only, no FAILs
    assert "sportsbot doctor" in result.output
    assert "overall" in result.output


def test_run_checks_offline_skips_network(tmp_path):
    cfg = {"storage": {"sqlite_path": str(tmp_path / "s.sqlite"),
                       "ratings_dir": str(tmp_path / "r")}}
    names = {c.name for c in run_checks(cfg, offline=True)}
    assert not any(n.startswith("net.") for n in names)


def test_fee_floor_rejects_an_edge_bar_the_venue_eats():
    """An entry bar at or under the taker fee at mid plus slippage admits
    trades that lose to the venue on expectation; the doctor must FAIL it
    for the base bar and for every per-sport override, on both venues."""
    from sportsbot.bot.doctor import FAIL, PASS, check_params, fee_floor

    assert fee_floor({"exchange": "polymarket"}) == pytest.approx(0.0125 + 0.005)
    assert fee_floor({"exchange": "kalshi"}) == pytest.approx(0.0175 + 0.005)
    ok = {"exchange": "polymarket", "bankroll": {"min_edge": 0.03},
          "sports": {"table_tennis": {"min_edge_override": 0.05}}}
    assert all(c.level == PASS for c in check_params(ok) if "fee_floor" in c.name)
    bad = {"exchange": "kalshi", "bankroll": {"min_edge": 0.02},
           "sports": {"tennis": {"min_edge_override": 0.015}}}
    levels = {c.name: c.level for c in check_params(bad) if "fee_floor" in c.name}
    assert levels["params.fee_floor[bankroll.min_edge]"] == FAIL
    assert levels["params.fee_floor[sports.tennis.min_edge_override]"] == FAIL
    assert all(c.level == PASS for c in check_params({}) if "fee_floor" in c.name)


# ----------------------------------------------- Kalshi key validity (2026-10-13)
def _write_key(tmp_path, kind):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

    key = {"rsa": lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048),
           "ed25519": ed25519.Ed25519PrivateKey.generate,
           "ec": lambda: ec.generate_private_key(ec.SECP256R1())}[kind]()
    path = tmp_path / f"{kind}.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)
    return str(path)


@pytest.mark.parametrize("kind,level", [("rsa", PASS), ("ed25519", PASS), ("ec", FAIL)])
def test_live_kalshi_key_must_be_one_kalshi_signs_with(tmp_path, monkeypatch, kind, level):
    """The 2026-10-13 incident: a key Kalshi could not verify passed as
    'present' and would have failed on the first order. Kalshi takes RSA and,
    since 2026-09-24, Ed25519; anything else still FAILs."""
    monkeypatch.setenv("KALSHI_API_KEY_ID", "id")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", _write_key(tmp_path, kind))
    monkeypatch.setenv("KALSHI_ENV", "prod")
    checks = by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))
    assert checks["secrets.kalshi_key_type"].level == level
    if kind == "ec":
        assert "RSA or Ed25519" in checks["secrets.kalshi_key_type"].detail


def test_unloadable_kalshi_key_fails_live(tmp_path, monkeypatch):
    bad = tmp_path / "bad.pem"
    bad.write_text("not a key")
    bad.chmod(0o600)
    monkeypatch.setenv("KALSHI_API_KEY_ID", "id")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", str(bad))
    checks = by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))
    assert checks["secrets.kalshi_key_type"].level == FAIL
    assert "not a key" not in checks["secrets.kalshi_key_type"].detail   # contents never echoed


def test_live_kalshi_on_demo_env_warns(tmp_path, monkeypatch):
    monkeypatch.setenv("KALSHI_API_KEY_ID", "id")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", _write_key(tmp_path, "rsa"))
    monkeypatch.delenv("KALSHI_ENV", raising=False)
    checks = by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))
    assert checks["secrets.KALSHI_ENV"].level == WARN
    monkeypatch.setenv("KALSHI_ENV", "prod")
    assert "secrets.KALSHI_ENV" not in by_name(check_secrets({"mode": "live", "exchange": "kalshi"}))


def test_kalshi_auth_probe(monkeypatch):
    from sportsbot.bot import doctor
    from sportsbot.exchanges import kalshi

    class _Ok:
        def _request(self, method, path, auth=False, **kw):
            assert auth and path.endswith("/portfolio/balance")
            return {"balance": 12345}

    class _Bad:
        def _request(self, *a, **kw):
            raise TypeError("Ed25519PrivateKey.sign() takes 1 positional arguments")

    monkeypatch.setattr(kalshi, "KalshiClient", _Ok)
    ok = doctor._check_kalshi_auth()
    assert ok.level == PASS and "$123.45" in ok.detail
    monkeypatch.setattr(kalshi, "KalshiClient", _Bad)
    assert doctor._check_kalshi_auth().level == FAIL


def test_update_status_from_the_server_timer(tmp_path):
    """deploy/update.sh writes data/update_status.json; a failing oneshot
    under a healthy-looking timer must show in the doctor."""
    import json
    from datetime import datetime, timezone

    from sportsbot.bot.doctor import check_update

    cfg = {"storage": {"sqlite_path": str(tmp_path / "s.sqlite")}}
    assert check_update(cfg) == []                         # not a server install: silent
    now = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc).timestamp()
    path = tmp_path / "update_status.json"

    def write(status, at, step="done"):
        path.write_text(json.dumps({"status": status, "step": step, "at": at,
                                    "head": "a" * 40, "deployed": "b" * 40}))

    write("ok", "2026-10-31T14:20:00Z")
    assert check_update(cfg, now=now)[0].level == PASS
    write("failed", "2026-10-31T14:20:00Z", step="pull")
    c = check_update(cfg, now=now)[0]
    assert c.level == WARN and "step pull" in c.detail
    assert check_update(dict(cfg, mode="live"), now=now)[0].level == FAIL
    write("ok", "2026-10-27T14:20:00Z")                    # the timer stopped running
    c = check_update(cfg, now=now)[0]
    assert c.level == WARN and "3.9d ago" in c.detail
    path.write_text("{not json")
    assert check_update(cfg, now=now)[0].level == WARN
    assert "deploy.update" in by_name(run_checks(dict(cfg, mode="paper"), offline=True))


def test_update_status_written_by_the_script_is_what_the_doctor_reads(tmp_path):
    """The JSON the shell script prints must parse in check_update — the two
    sides of one file, kept honest by one test."""
    import os
    import shutil
    import subprocess

    from sportsbot.bot.doctor import check_update

    if shutil.which("bash") is None or shutil.which("git") is None:
        pytest.skip("needs bash and git")
    app = tmp_path / "app"
    subprocess.run(["git", "init", "-q", str(app)], check=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "chown").write_text("#!/usr/bin/env bash\nexit 1\n")
    (bin_ / "chown").chmod(0o755)
    (bin_ / "sudo").write_text('#!/usr/bin/env bash\nif [ "$1" = -u ]; then shift 2; fi\nexec "$@"\n')
    (bin_ / "sudo").chmod(0o755)                     # no service user here (CI)
    env = dict(os.environ, SPORTSBOT_APP_DIR=str(app), PATH=f"{bin_}:{os.environ['PATH']}")
    res = subprocess.run(["bash", str(REPO_ROOT / "deploy" / "update.sh")], env=env,
                         capture_output=True, text=True)
    assert res.returncode != 0
    c = check_update({"storage": {"sqlite_path": str(app / "data" / "s.sqlite")}})[0]
    assert c.level == WARN and "step chown" in c.detail


def test_clock_skew_reads_a_cached_response_by_its_age(monkeypatch):
    """Gamma serves CDN-cached responses (max-age=300): `Date` is the time the
    copy was cached and `Age` how long ago that was. The box's doctor read the
    raw Date of a 99-s-old copy as 98.7 s of clock skew and FAILed while its
    clock was NTP-synchronised (2026-11-03). Skew is measured against
    Date + Age; a real offset on an uncached response still fails."""
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime
    from types import SimpleNamespace

    from sportsbot.bot import doctor

    def responses(date_offset_s, age):
        def fake_ping(url, timeout=6.0):
            stamp = datetime.now(timezone.utc) + timedelta(seconds=date_offset_s)
            headers = {"date": format_datetime(stamp, usegmt=True)}
            if age is not None:
                headers["age"] = str(age)
            return SimpleNamespace(status_code=200, headers=headers), 50.0
        return fake_ping

    monkeypatch.setattr(doctor, "_ping", responses(-99, 99))           # cached copy, clock fine
    assert by_name(doctor.check_network({"exchange": "polymarket"}))["net.clock_skew"].level == PASS
    monkeypatch.setattr(doctor, "_ping", responses(-99, None))         # uncached, clock 99 s off
    assert by_name(doctor.check_network({"exchange": "polymarket"}))["net.clock_skew"].level == FAIL
