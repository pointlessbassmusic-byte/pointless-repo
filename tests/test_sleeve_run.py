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
    assert 1.0 <= c["stake_usd"] <= 3.0 and c["stop_usd"] == 50.0 and c["min_streak"] == 3
    assert c["cancel_after_s"] == 120 and c["book_log_s"] == 300
    assert t["stake_usd"] == 1.00 and t["stop_usd"] == 50.0 and t["tick_s"] == 15     # registration 2
    assert t["ladder"] == {"enabled": True, "max_stake": 8.0}                         # the maker test's ladder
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
    # a tennis copy made under the first registration ($0.50, $20) must not survive a re-run
    assert 'if [ "$N" = "tennis" ] || [ ! -f $C ]; then cp config/sleeve_$N.yaml $C; fi' in sh
    for name in SLEEVES:
        text = (ROOT / "config" / f"sleeve_{name}.yaml").read_text()
        assert len(re.findall(r"^mode: paper ", text, flags=re.M)) == 1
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
    assert cfg["mode"] == "live" and cfg["stake_usd"] == 2 and cfg["stop_usd"] == 50.0
    assert yaml.safe_load(src.read_text())["mode"] == "paper"


def test_cli_has_the_sleeve_commands():
    from typer.testing import CliRunner

    from sportsbot.cli import app
    out = CliRunner().invoke(app, ["sleeve-doctor", "nope", "--offline"])
    assert out.exit_code != 0
    assert PASS and CliRunner().invoke(app, ["sleeve-run", "--help"]).exit_code == 0
