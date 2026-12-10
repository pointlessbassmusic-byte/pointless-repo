"""Lock a sportsbook promotion's value with an exchange hedge. Pure math, no I/O.

A sportsbook bonus bet ("free bet", stake NOT returned) on team X at decimal
odds d pays B * (d - 1) if X wins and nothing otherwise. Buying N contracts
on the other side on an exchange (each pays $1 if X does not win) at price q
makes both outcomes equal when N = B * (d - 1):

    X wins:  B(d-1) - N q - F          X loses:  N - N q - F
    locked = N (1 - q) - F             (F: the exchange fee on the order)

The fee is paid either way, so it never changes N. The conversion
locked / B is best on longshot bonus bets (large d - 1) hedged at a fair
price, which is why bonus bets convert at roughly 65-75% of face.

A qualifying (cash) bet S, stake returned on a win, hedges with N = S * d
and usually locks a small loss: S (d - 1 - d q) - F. It is the price of
unlocking the bonus, so plan it with the bonus, never alone.

Every number here is per the order as placed. A bet that settles any other
way (void, push, a draw on a two-way market) breaks the lock; hedge only
markets whose exchange contract settles on the same event as the bet.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


def american_to_decimal(american: float) -> float:
    a = float(american)
    if a == 0 or -100 < a < 100:
        raise ValueError(f"not an American price: {american}")
    return 1.0 + (a / 100.0 if a > 0 else 100.0 / -a)


@dataclass(frozen=True)
class Hedge:
    kind: str            # "bonus" (stake not returned) | "cash" (stake returned)
    stake: float         # the sportsbook stake, $
    decimal: float       # the sportsbook price for X
    price: float         # exchange price paid per contract on NOT-X
    contracts: float     # N
    cost: float          # N * price + fee, paid to the exchange
    fee: float
    locked: float        # the same $ result whichever side wins
    conversion: float    # locked / stake

    def outcome(self, x_wins: bool) -> float:
        """$ result of the pair when X wins / loses (both equal `locked`)."""
        if self.kind == "bonus":
            book = self.stake * (self.decimal - 1.0) if x_wins else 0.0
        else:
            book = self.stake * (self.decimal - 1.0) if x_wins else -self.stake
        exchange = (0.0 if x_wins else self.contracts) - self.cost
        return book + exchange


def hedge(stake: float, decimal: float, price: float, fee: Callable[[float, float], float],
          kind: str = "bonus") -> Hedge:
    """`fee(price, contracts)` is the venue's total fee for the order."""
    if not 0.0 < price < 1.0:
        raise ValueError(f"exchange price must be in (0, 1): {price}")
    if decimal <= 1.0 or stake <= 0.0:
        raise ValueError("stake must be > 0 and decimal odds > 1")
    if kind == "bonus":
        n = stake * (decimal - 1.0)
    elif kind == "cash":
        n = stake * decimal
    else:
        raise ValueError(f"kind must be 'bonus' or 'cash': {kind}")
    n = round(n, 2)                      # what is actually ordered (venues take 2 dp)
    f = float(fee(price, n))
    cost = round(n * price + f, 2)
    h = Hedge(kind, stake, decimal, price, n, cost, round(f, 2), 0.0, 0.0)
    # rounding N can leave the two outcomes a cent apart: report the worse one
    locked = min(h.outcome(x_wins=True), h.outcome(x_wins=False))
    return Hedge(kind, stake, decimal, price, n, cost, h.fee, round(locked, 2), round(locked / stake, 4))
