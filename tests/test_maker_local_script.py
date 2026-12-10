"""deploy/maker_local.sh: the operator's live config for the $1 maker test.

The runbook told the operator to hand-edit `exchange: polymarket_us` into
config/maker_test.local.yaml after keys.sh, from a phone with no editor; a
missed edit would point the live test at Kalshi. The venue is now an
argument and lands in the local copy; the tracked file is never touched."""

import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _run(tmp_path, *args):
    (tmp_path / "config").mkdir()
    for f in ("maker_test.yaml", "allocation.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    cmd = f'. "{ROOT}/deploy/maker_local.sh"; maker_local_config ' + " ".join(args)
    subprocess.run(["bash", "-c", cmd], check=True, env={"MAKER_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"})
    return yaml.safe_load((tmp_path / "config" / "maker_test.local.yaml").read_text())


def test_polymarket_us_lands_in_the_local_copy(tmp_path):
    cfg = _run(tmp_path, "50", "polymarket_us")
    assert cfg["exchange"] == "polymarket_us"
    assert cfg["mode"] == "live"
    assert cfg["accounts"]["real"]["starting_balance"] == 50
    assert cfg["bankroll"]["amount"] == 50            # never sizes off money that is not there
    tracked = yaml.safe_load((tmp_path / "config" / "maker_test.yaml").read_text())
    assert tracked["mode"] == "paper" and tracked["exchange"] == "kalshi"


def test_no_venue_keeps_the_shipped_default(tmp_path):
    cfg = _run(tmp_path, "100")
    assert cfg["exchange"] == "kalshi"


def test_an_unknown_venue_is_refused(tmp_path):
    (tmp_path / "config").mkdir()
    for f in ("maker_test.yaml", "allocation.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/deploy/maker_local.sh"; maker_local_config 50 polymarket'],
                       env={"MAKER_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert r.returncode != 0
    assert not (tmp_path / "config" / "maker_test.local.yaml").exists()


def test_a_rerun_defaults_to_the_venue_already_configured(tmp_path):
    """Re-running keys.sh to change only the deposit (key prompts skipped)
    defaulted the venue to kalshi, silently moving a Polymarket US test to
    Kalshi (peer audit, 2026-12-10). The default now comes from the local
    copy; typing US keys in the run still defaults to polymarket_us."""
    _run(tmp_path, "50", "polymarket_us")
    env = {"MAKER_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    pre = f'. "{ROOT}/deploy/maker_local.sh"; '
    out = lambda cmd: subprocess.run(["bash", "-c", pre + cmd], env=env, capture_output=True,  # noqa: E731
                                     text=True, check=True).stdout.strip()
    assert out("maker_default_venue") == "polymarket_us"          # re-run, no keys typed
    assert out("PM=1 maker_default_venue") == "polymarket_us"
    (tmp_path / "config" / "maker_test.local.yaml").unlink()
    assert out("maker_default_venue") == "kalshi"                 # fresh box, no US keys
    assert out("PM=1 maker_default_venue") == "polymarket_us"     # fresh box, US keys typed
