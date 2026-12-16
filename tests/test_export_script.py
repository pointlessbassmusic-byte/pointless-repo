"""deploy/export_reports.sh runs over ssh as root from /root; the configs'
paths (logs/, data/...) are relative to the app directory, so every
`sportsbot` call must run from there."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _stub(path: Path, body: str):
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(0o755)


def test_every_report_runs_from_the_app_directory(tmp_path):
    """Telemetry 2026-11-03: status_sim.txt and allocation_sim.txt were
    `PermissionError: 'logs'` tracebacks — the script ran sportsbot from
    root's home, where the config's relative log dir cannot be created (and a
    relative sqlite path would have opened the wrong book)."""
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    for db in ("prematch", "book_lines", "fresh_watch", "pilot"):
        (app / "data" / f"{db}.sqlite").write_text("")
    calls = tmp_path / "cwd.log"
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    _stub(bin_ / "sudo", f'echo "$PWD" >> {calls}\n')
    for tool in ("systemctl", "journalctl", "chown"):
        _stub(bin_ / tool, "exit 0\n")
    elsewhere = tmp_path / "root_home"
    elsewhere.mkdir()
    env = dict(os.environ, SPORTSBOT_APP_DIR=str(app), PATH=f"{bin_}:{os.environ['PATH']}")
    res = subprocess.run(["bash", str(REPO / "deploy" / "export_reports.sh")], cwd=elsewhere,
                         env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    dirs = calls.read_text().split()
    assert len(dirs) >= 5
    assert set(dirs) == {str(app)}


def test_http_status_counts_per_host_over_a_day(tmp_path):
    """2026-12-16: Kalshi charges /markets/trades 50 of a 600-token budget and
    answers 429 when it runs out. The 40-line log tails cannot show how often
    a recorder was refused, so the export counts statuses per host for a day."""
    app = tmp_path / "app"
    (app / "data").mkdir(parents=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    _stub(bin_ / "sudo", "exit 0\n")
    for tool in ("systemctl", "chown"):
        _stub(bin_ / tool, "exit 0\n")
    k = "https://api.elections.kalshi.com/trade-api/v2/markets/trades?ticker=X&limit=200"
    p = "https://gateway.polymarket.us/v1/markets/abc/book"
    lines = [f'INFO httpx: HTTP Request: GET {k} "HTTP/1.1 429 Too Many Requests"'] * 3 + \
            [f'INFO httpx: HTTP Request: GET {k} "HTTP/1.1 200 OK"',
             f'INFO httpx: HTTP Request: GET {p} "HTTP/1.1 200 OK"',
             "INFO lip: 7148 active liquidity programs"]
    body = "printf '%s\\n' " + " ".join("'" + s + "'" for s in lines) + "\n"
    _stub(bin_ / "journalctl", 'case "$*" in *queuelog*--since*) ' + body + ";; esac\n")
    env = dict(os.environ, SPORTSBOT_APP_DIR=str(app), PATH=f"{bin_}:{os.environ['PATH']}")
    res = subprocess.run(["bash", str(REPO / "deploy" / "export_reports.sh")], cwd=tmp_path,
                         env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    out = (app / "data" / "export" / "http_status_24h.txt").read_text()
    section = out.split("== sportsbot-queuelog")[1].split("==")[0].split("\n")
    rows = [r.split() for r in section if r.strip()]
    assert ["3", "api.elections.kalshi.com", "429"] in rows
    assert ["1", "api.elections.kalshi.com", "200"] in rows
    assert ["1", "gateway.polymarket.us", "200"] in rows
    assert len(rows) == 3
