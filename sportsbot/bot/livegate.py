"""The live gate, in one place: is this process allowed to trade real money?

Three conditions, all required:

1. `mode: live` in the config;
2. `SPORTSBOT_LIVE=1` in the environment;
3. `SPORTSBOT_LIVE_COMMIT` (set only by deploy/golive.sh, to the commit the
   operator approved after a passing preflight and a typed confirmation),
   and the checkout this process runs from at exactly that commit.

Condition 3 is required, not optional, since 2026-12-10: the restored box
image brought back an old unit (sportsbot-maker) that set SPORTSBOT_LIVE=1
on the maker config without golive.sh. Any live process that did not come
through golive.sh now trades paper.

Condition 3 exists because the live unit runs from the self-updating
checkout: the daily `git pull` never restarts the live unit, but a crash
(`Restart=on-failure`) or a reboot would start it on code nobody approved.
A mismatch, or a HEAD that cannot be read, is not armed: the runner then
trades paper, exactly as it does when SPORTSBOT_LIVE is missing (fails
closed). HEAD is read from the .git files, not the git binary, so the
safe.directory ownership check cannot interfere.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[2]


def checkout_head(repo: Optional[Path] = None) -> Optional[str]:
    """Full sha the checkout is at, or None when it cannot be read."""
    repo = REPO if repo is None else repo
    try:
        git = repo / ".git"
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head or None                      # detached HEAD
        ref = head[5:].strip()
        loose = git / ref
        if loose.exists():
            return loose.read_text().strip() or None
        packed = git / "packed-refs"
        if packed.exists():
            for line in packed.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1] == ref:
                    return parts[0]
    except OSError:
        return None
    return None


def live_armed(mode: str, repo: Optional[Path] = None) -> tuple[bool, str]:
    """(armed, reason). Only (True, ...) may reach a real exchange."""
    if mode != "live":
        return False, "paper mode"
    if os.environ.get("SPORTSBOT_LIVE") != "1":
        return False, "mode=live but SPORTSBOT_LIVE!=1"
    pin = os.environ.get("SPORTSBOT_LIVE_COMMIT", "").strip()
    if not pin:
        return False, ("SPORTSBOT_LIVE=1 but no SPORTSBOT_LIVE_COMMIT: live starts only through "
                       "deploy/golive.sh (preflight, typed confirmation, pinned commit)")
    head = checkout_head(repo)
    if head is None:
        return False, f"cannot read the checkout's HEAD to compare with the approved commit {pin[:10]}"
    if head != pin:
        return False, (f"checkout is at {head[:10]} but the operator approved {pin[:10]} "
                       "(SPORTSBOT_LIVE_COMMIT): re-run deploy/golive.sh after reading the change")
    return True, f"armed at approved commit {pin[:10]}"
