"""record_daily.sh: a run that empties a committed CSV is refused, and a
recorder that never completed (fed_watch down, or a bank still rate-limited)
fails the job so the alert fires."""
import os
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "record_daily.sh"
HEAD = "detected_at,meeting\n"


def _run(tmp_path, fed_cmd, cb_cmd):
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "fed_signals.csv").write_text(HEAD + "a,1\nb,2\n")
    (docs / "cb_signals.csv").write_text(HEAD + "c,3\n")
    env = dict(os.environ, RECORD_TRIES="2", RECORD_PAUSE="0", TMPDIR=str(tmp_path),
               RECORD_FED_CMD=fed_cmd, RECORD_CB_CMD=cb_cmd)
    r = subprocess.run([shutil.which("bash"), str(SCRIPT)], cwd=tmp_path, env=env,
                       capture_output=True, text=True)
    return r, docs


def test_a_header_only_csv_after_rows_is_refused_and_restored(tmp_path):
    wipe = tmp_path / "wipe.sh"
    wipe.write_text(f"printf '{HEAD.strip()}\\n' > docs/fed_signals.csv\n")
    r, docs = _run(tmp_path, f"bash {wipe}", "true")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "integer expression" not in r.stderr
    assert (docs / "fed_signals.csv").read_text() == HEAD + "a,1\nb,2\n"


def test_a_clean_run_passes_and_a_skipped_bank_fails_the_job(tmp_path):
    r, _ = _run(tmp_path, "true", "true")
    assert r.returncode == 0, r.stdout + r.stderr
    skip = tmp_path / "skip.sh"
    skip.write_text("echo 'cb watch: kalshi X unavailable this cycle (429); boe skipped'\n")
    r, _ = _run(tmp_path, "true", f"bash {skip}")
    assert r.returncode == 1 and "still had skipped banks" in r.stdout


def test_fed_watch_that_never_completes_fails_the_job(tmp_path):
    r, _ = _run(tmp_path, "false", "true")
    assert r.returncode == 1
