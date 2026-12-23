"""A fresh start: the date from which a book's losses count against its limits.

The operator restarts a test by writing one tracked setting, `count_from`,
an ISO time with a zone. Every loss LIMIT (kill switch, drawdown, daily
loss, a sleeve's permanent stop, an arm's own limit) then reads only bets
opened at or after it. Nothing is deleted: the bets, the equity and the
measured evidence (closing-line value, markouts, the bet-size ladder) keep
the whole history, because those say what the prices did, not what was lost.

It is a dated line in a tracked file, so each restart is one visible commit;
running a go-live script again cannot restart anything. A date still to come
is refused: until it arrived every loss would go uncounted.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional


def parse_time(value) -> Optional[datetime]:
    """A zoned UTC datetime from a stored stamp, or None when unreadable."""
    if isinstance(value, datetime):
        d = value
    else:
        try:
            d = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def count_from(value, now: Optional[datetime] = None) -> Optional[datetime]:
    """The configured start, or None when there is none. Raises on a value
    that cannot be read or lies in the future."""
    if value in (None, ""):
        return None
    d = parse_time(value)
    if d is None:
        raise ValueError(f"count_from {value!r} is not an ISO time")
    if d > (now or datetime.now(timezone.utc)):
        raise ValueError(f"count_from {value} is in the future: losses until then would not count")
    return d


def counted(rows: Iterable[dict], since: Optional[datetime], key: str = "ts") -> list[dict]:
    """The rows a loss limit reads. A row whose stamp cannot be read counts."""
    if since is None:
        return list(rows)
    return [r for r in rows if (t := parse_time(r.get(key))) is None or t >= since]


def before(stamp, since: Optional[datetime]) -> bool:
    """Did this happen before the fresh start? Unreadable = no (it still holds)."""
    t = parse_time(stamp) if since is not None else None
    return t is not None and t < since
