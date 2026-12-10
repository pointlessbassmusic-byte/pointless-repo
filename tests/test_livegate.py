"""sportsbot/bot/livegate.py: a live start on code the operator did not
approve trades paper (peer audit, 2026-12-10: the live unit runs from the
self-updating checkout, and a crash or reboot would restart it on whatever
the daily pull brought in)."""

from pathlib import Path

from sportsbot.bot import livegate


def _repo(tmp_path: Path, sha: str, packed: bool = False) -> Path:
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    if packed:
        (git / "packed-refs").write_text(f"# pack-refs\n{sha} refs/heads/main\n")
    else:
        (git / "refs" / "heads" / "main").write_text(sha + "\n")
    return tmp_path


A, B = "a" * 40, "b" * 40


def test_head_is_read_from_loose_and_packed_refs(tmp_path):
    assert livegate.checkout_head(_repo(tmp_path / "l", A)) == A
    assert livegate.checkout_head(_repo(tmp_path / "p", B, packed=True)) == B
    assert livegate.checkout_head(tmp_path / "missing") is None


def test_both_switches_still_required(tmp_path, monkeypatch):
    repo = _repo(tmp_path, A)
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    monkeypatch.setenv("SPORTSBOT_LIVE_COMMIT", A)
    assert livegate.live_armed("paper", repo)[0] is False
    assert livegate.live_armed("live", repo)[0] is False
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    assert livegate.live_armed("live", repo)[0] is True


def test_a_live_process_without_the_golive_pin_is_not_armed(tmp_path, monkeypatch):
    """The restored box image brought back an old unit, sportsbot-maker,
    that runs config/maker_test.local.yaml with SPORTSBOT_LIVE=1 but was not
    started by golive.sh. Once keys.sh writes live mode and a budget it would
    trade real money with no typed confirmation, beside golive's own unit.
    Only golive.sh sets SPORTSBOT_LIVE_COMMIT, so live now requires it."""
    repo = _repo(tmp_path, A)
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    monkeypatch.delenv("SPORTSBOT_LIVE_COMMIT", raising=False)
    ok, why = livegate.live_armed("live", repo)
    assert ok is False and "golive" in why


def test_a_pinned_live_start_on_other_code_is_not_armed(tmp_path, monkeypatch):
    repo = _repo(tmp_path, A)
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    monkeypatch.setenv("SPORTSBOT_LIVE_COMMIT", A)
    assert livegate.live_armed("live", repo)[0] is True
    (repo / ".git" / "refs" / "heads" / "main").write_text(B + "\n")    # the daily pull moved it
    ok, why = livegate.live_armed("live", repo)
    assert ok is False and "golive" in why
    (repo / ".git" / "HEAD").unlink()                                    # unreadable: fail closed
    assert livegate.live_armed("live", repo)[0] is False


def test_the_runner_and_the_exchange_builder_use_the_gate(tmp_path, monkeypatch):
    """build_exchange chooses the real client independently of the runner;
    both must refuse a pinned live start on unapproved code."""
    from sportsbot.bot import runner

    monkeypatch.setattr(livegate, "REPO", _repo(tmp_path, A))
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    monkeypatch.setenv("SPORTSBOT_LIVE_COMMIT", B)
    cfg = {"mode": "live", "exchange": "polymarket", "bankroll": {"amount": 100.0}}
    from sportsbot.exchanges.paper import PaperExchange
    exec_client, _, _ = runner.build_exchange(cfg)
    assert isinstance(exec_client, PaperExchange)


def test_reports_read_the_live_book_without_the_pin(monkeypatch):
    """deploy/export_reports.sh sets SPORTSBOT_LIVE=1 so status, allocation
    and maker-report read the live book. Reading places no orders, so the
    pin (which gates trading) must not turn the telemetry into paper."""
    from sportsbot.cli import _effective_mode

    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    monkeypatch.delenv("SPORTSBOT_LIVE_COMMIT", raising=False)
    assert _effective_mode({"mode": "live"}) == "live"
    assert livegate.live_armed("live")[0] is False      # but nothing trades
