"""Sleeve wiring: the tracked configs stay paper, the preflight fails closed,
and the switch-on script edits only the lines it means to."""
import re
import shutil
import subprocess
from pathlib import Path

import yaml

from sportsbot.sleeves import SLEEVES
from sportsbot.sleeves.run import FAIL, PASS, WARN, build, preflight, report, worst

ROOT = Path(__file__).resolve().parents[1]


def _local(tmp_path, name, **changes):
    cfg = yaml.safe_load((ROOT / "config" / f"sleeve_{name}.yaml").read_text())
    cfg.update(db=str(tmp_path / "data" / f"sleeve_{name}.sqlite"), **changes)
    p = tmp_path / f"sleeve_{name}.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return str(p)


def test_tracked_configs_are_paper_with_their_own_books_and_registered_limits():
    c = yaml.safe_load((ROOT / "config" / "sleeve_crypto15.yaml").read_text())
    t = yaml.safe_load((ROOT / "config" / "sleeve_tennis.yaml").read_text())
    assert c["mode"] == t["mode"] == "paper"
    assert c["db"] == "data/sleeve_crypto15.sqlite" and t["db"] == "data/sleeve_tennis.sqlite"
    assert 1.0 <= c["stake_usd"] <= 3.0 and c["stop_usd"] == 250.0 and c["min_streak"] == 3
    assert c["cancel_after_s"] == 120 and c["book_log_s"] == 300
    # the operator's latest word, 2026-12-23: price and serve model, held to the end; the $1-$8 ladder stays
    assert t["rule"] == "sdt027" and t["hold"] is True and t["stake_usd"] == 1.00 and t["stop_usd"] == 50.0 and t["tick_s"] == 15
    assert t["ladder"] == {"enabled": True, "max_stake": 8.0} and t["explore"] is True and t["half_stop"] is False
    m = yaml.safe_load((ROOT / "config" / "maker_test.yaml").read_text())
    assert t["stake_usd"] == m["touch"]["stake_usd"] and t["ladder"] == m["ladder"]   # "the same sizing rules"


def test_build_is_paper_without_the_three_gates(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    for name in SLEEVES:
        s = build(name, _local(tmp_path, name, mode="live"), venue=object())
        assert s.mode == "paper" and not s.guard.armed


def test_preflight_offline_flags_a_shared_book_a_bad_stake_and_missing_keys(tmp_path, monkeypatch):
    for k in ("SPORTSBOT_LIVE", "KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY_PATH", "KALSHI_ENV",
              "POLYMARKET_US_KEY_ID", "POLYMARKET_US_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    rows = preflight("crypto15", _local(tmp_path, "crypto15"), offline=True)
    assert worst(rows) == WARN                                    # paper, no keys: allowed, and says so
    levels = {c: lv for lv, c, _ in rows}
    assert levels["live_gate"] == WARN and levels["keys.kalshi"] == WARN and levels["book.own_file"] == PASS
    rows = preflight("crypto15", _local(tmp_path, "crypto15", mode="live"), offline=True)
    assert {c: lv for lv, c, _ in rows}["keys.kalshi"] == FAIL    # a live config without keys does not pass
    assert {c: lv for lv, c, _ in rows}["keys.kalshi_env"] == FAIL
    bad = _local(tmp_path, "crypto15", stake_usd=10)
    assert worst(preflight("crypto15", bad, offline=True)) == FAIL
    shared = tmp_path / "shared.yaml"
    shared.write_text(yaml.safe_dump({"mode": "paper", "db": "data/maker_test.sqlite"}))
    assert {c: lv for lv, c, _ in preflight("tennis", str(shared), offline=True)}["book.own_file"] == FAIL


def test_preflight_fails_once_the_permanent_stop_has_latched(tmp_path):
    path = _local(tmp_path, "tennis")
    s = build("tennis", path, venue=object())
    s.store.set_kv("stopped", {"realised_loss": 20.0})
    rows = {c: lv for lv, c, _ in preflight("tennis", path, offline=True)}
    assert rows["permanent_stop"] == FAIL
    assert report("tennis", path)["stopped"] == {"realised_loss": 20.0}


def test_golive_script_edits_match_the_config_lines():
    """golive_sleeve.sh turns a copy of the tracked config live with sed; the
    patterns must hit exactly the lines the tracked files have."""
    sh = (ROOT / "deploy" / "golive_sleeve.sh").read_text()
    assert "s/^mode: paper /mode: live  /" in sh and "SPORTSBOT_LIVE_COMMIT=$SHA" in sh
    assert 'read -rp "Type LIVE' in sh and "sleeve-doctor $N -c $C" in sh
    # a copy made earlier must not survive a re-run: tennis kept the first registration's $0.50 and $20,
    # and crypto15 would have kept three coins when the tracked list grew to every 15-minute market
    assert "\ncp config/sleeve_$N.yaml $C\n" in sh and "[ ! -f $C ]" not in sh
    assert sh.index('CUR=$(sed -n') < sh.index("\ncp config/sleeve_$N.yaml $C\n")     # the chosen stake is read first
    assert "grep -cE '^  - KX' $C" in sh
    for name, n in (("crypto15", 10), ("other15", 40)):
        assert len(re.findall(r"^  - KX[A-Z0-9]+15M$", (ROOT / "config" / f"sleeve_{name}.yaml").read_text(), flags=re.M)) == n
    assert sh.index('other15 is paper only') < sh.index("\ncp config/sleeve_$N.yaml $C\n")   # refused before a live copy exists
    assert 'bash "$0" other15 paper' in sh
    for name in SLEEVES:
        text = (ROOT / "config" / f"sleeve_{name}.yaml").read_text()
        assert len(re.findall(r"^mode: paper\b", text, flags=re.M)) == 1
        assert len(re.findall(r"^stake_usd: *[0-9.]+", text, flags=re.M)) == 1
        assert len(re.findall(r"^stop_usd: *[0-9.]+", text, flags=re.M)) == 1
        assert re.search(r"^venue: [a-z_]+", text, flags=re.M)
        unit = (ROOT / "deploy" / f"sportsbot-sleeve-{name}.service").read_text()
        assert f"sportsbot sleeve-run {name}\n" in unit and "SPORTSBOT_LIVE" not in unit   # paper by default


def test_sed_makes_a_local_copy_live_and_leaves_the_tracked_file(tmp_path):
    src = ROOT / "config" / "sleeve_crypto15.yaml"
    dst = tmp_path / "sleeve_crypto15.local.yaml"
    shutil.copy(src, dst)
    subprocess.run(["sed", "-i", "s/^mode: paper /mode: live  /; s/^stake_usd: *[0-9.]*/stake_usd: 2/", str(dst)],
                   check=True)
    cfg = yaml.safe_load(dst.read_text())
    assert cfg["mode"] == "live" and cfg["stake_usd"] == 2 and cfg["stop_usd"] == 250.0
    assert yaml.safe_load(src.read_text())["mode"] == "paper"


def test_cli_has_the_sleeve_commands():
    from typer.testing import CliRunner

    from sportsbot.cli import app
    out = CliRunner().invoke(app, ["sleeve-doctor", "nope", "--offline"])
    assert out.exit_code != 0
    assert PASS and CliRunner().invoke(app, ["sleeve-run", "--help"]).exit_code == 0


def test_status_reads_the_live_book_once_the_sleeve_started_armed_even_with_no_orders(tmp_path, monkeypatch):
    """Telemetry 2026-12-22: crypto15 was live with no order yet and its status said `mode: paper`."""
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    path = _local(tmp_path, "crypto15", mode="live")
    s = build("crypto15", path, venue=object())
    assert report("crypto15", path)["mode"] == "paper"            # never started armed
    s.store.log("start", mode="live", reason="armed at approved commit abc")
    assert report("crypto15", path)["mode"] == "live"
    s.store.log("start", mode="paper", reason="mode=live but SPORTSBOT_LIVE!=1")
    assert report("crypto15", path)["mode"] == "paper"            # the latest start decides


def test_detail_shows_orders_with_the_venues_answer_and_never_unlisted_fields(tmp_path):
    from sportsbot.sleeves.run import detail
    path = _local(tmp_path, "tennis")
    s = build("tennis", path, venue=object())
    s.store.put_order(client_id="tn-l-x", ts=1797920000, mode="live", market="aec-atp-a-b", grp="atp", side="long",
                      purpose="entry", price=0.32, size=1.0, filled=0.01, fill_price=0.32, fee=0.0002,
                      status="filled", order_id="o1",
                      raw={"ms": 140, "fee_source": "modelled 0.0695", "response": {
                          "id": "o1", "accountId": "SECRET-ACCT",
                          "executions": [{"type": "EXECUTION_TYPE_PARTIAL_FILL", "lastShares": "0.01"}]}})
    s.store.open_position("live", "aec-atp-a-b", "long", 0.01, 0.32, 0.0034, 1797920000, raw={})
    s.store.log("mismatch", detail="aec-atp-a-b: venue +1.00 book +0.01")
    text = "\n".join(detail("tennis", path, n=5))
    assert "filled 0.01" in text and '"lastShares": "0.01"' in text and "modelled 0.0695" in text
    assert "venue +1.00 book +0.01" in text and "size 0.01 px 0.32" in text
    assert "SECRET-ACCT" not in text and "accountId" not in text


def test_private_repo_script_changes_nothing_until_the_key_works():
    sh = (ROOT / "deploy" / "private_repo.sh").read_text()
    subprocess.run(["bash", "-n", str(ROOT / "deploy" / "private_repo.sh")], check=True)
    assert sh.index("NOT SAFE: GitHub does not accept") < sh.index("remote set-url")
    assert "cat $KEY.pub" in sh and "cat $KEY\n" not in sh and "systemctl" not in sh
