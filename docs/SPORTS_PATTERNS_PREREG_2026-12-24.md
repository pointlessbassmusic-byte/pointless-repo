# Sports: a search for new patterns (written 2026-12-24, before any result was read)

The operator: "Search sports next". Not tried before: what a price does over minutes DURING a game, and team form.
Data: Kalshi's game-winner markets for NBA, NHL, NFL, college football and men's college basketball that closed from
2026-11-08 to 12-24, one-minute quotes, results; start times from ESPN. Code: `research/sports_patterns/`.

**One market a game** (the home team's), one bet a game for each pattern: the first minute it is true. Minutes count
from ESPN's scheduled start, never back from the end. The minute's closing quote decides; both sides must be quoted,
4c wide or less, price 5c to 95c. Every bet is held to the result.

**The bet, two ways.** *Take*: buy at the ask, Kalshi's fee 0.07 p (1 - p). *Rest*: bid at the best bid for five
minutes, maker fee 0.0175 p (1 - p), filled on any print at our price (*touch*, best case) or only past it (*through*,
worst case). Polymarket US takes no maker fee; Kalshi's is charged here.

**Patterns (11), each bet both ways: 22 cells.** All five sports together decide; one sport alone is only shown.

During the game, minutes 5 to 150:
1. Swing: the mid moved 10c or more in the last 10 minutes. With it, or against it.
2. Big swing: 20c or more in the last 20 minutes.
3. Fallen favourite: 65c or more at the start, now 50c or less. Back the favourite, or not.
4. Fallen heavy favourite: 80c or more at the start, now 65c or less.
5. First time either side reaches 90c. Back it, or not.
6. Minute 75, the side above 50c. Back it, or not.
7. Quiet game: at minute 60 the mid is within 3c of the start and the favourite is 55c to 80c. Back it, or not.

At the start (the last quote before it):
8. Home team.
9. Hot team: won its last three or more while the other did not.
10. Cold team: lost its last three or more while the other did not.
11. Tired team: played the day before while the other did not (NBA and NHL).

**How it is judged.** Search on games starting before 2026-12-10. A cell goes on with 100 or more bets and either
*take* above zero with t >= 1.65, or *rest* above zero on both fill rules with t >= 2 on *touch*. What goes on is read once,
on games from 12-10 on, for the way of betting that sent it there; it passes at 5% shared over the cells read
(Bonferroni), with *through* above zero for a resting bet. Luck alone sends about one or two cells on.

A pass is a proposal for a paper record first, never a size, and never an in-play taker order on the live maker arms.
