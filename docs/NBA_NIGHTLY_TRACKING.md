# NBA nightly paper tracking

Before the first December 2, 2026 entry, the user specified $300 starting capital
and a $20–$100 stake range. Version `nba-forward-v2-bankroll300-flat20` applies
that preference to new paper entries, with both model artifacts fixed. There are 11 games, with tipoffs from 6:00 to 9:30 p.m.
America/Chicago. The first capture window is 5:30–5:45 p.m. Chicago time.

Each model has a separate research journal. The first valid observation in the
15–30-minute pregame window is immutable. At most one outcome per game is selected,
using the existing cost filters: $20 total simulated entry budget including observed
market taker fees, conservative depth participation, minimum order size, 10 bps
slippage, spread at most 3 cents, price 12–65 cents, and at least 3 percentage points
above all-in break-even. Failure of the cost filters produces a recorded no-bet game.
Missing valid input/quotes produces a visibly missing snapshot, never a hindsight bet.
There is no mid-evening training, threshold adjustment or automatic model promotion.

The main team model and experimental availability challenger are independent
cohorts; their dollars are not pooled into one strategy return. Maximum scheduled
exposure tonight is $220 per model if all 11 games qualify. Each model represents
an alternative $300 bankroll, not a combined $600 strategy. Cash rolls across nights: 
initial capital plus official realized P&L minus unresolved entry costs. Insufficient
uncommitted cash produces a recorded no-bet outcome. A write lock and deterministic
tipoff/game-ID ordering prevent simultaneous entries from overspending. The $100
ceiling is a preference, not an instruction to scale up: this test uses flat $20 stakes.
A fill below $20 is rejected, allowing only sub-microdollar share-rounding dust.
Fees count toward the stake budget. No old $10 entry is rescaled or overwritten;
policy-versioned journal keys and aggregates isolate the new experiment. These entries are **research
paper trades**, separate from the user account ledger. They do not submit Polymarket
orders or connect a wallet. Forecasts need not have confirmed starters to be recorded
as research; lineup status and injury-source evidence are preserved with each entry.

The NBA dashboard now retains the seven most recent tracked slates. Each model shows
locked picks, entry price, shares, cost, modeled entry fees, status, official winner
and realized paper P&L. It also shows waiting, no-bet and missed counts so missing
coverage cannot silently improve reported returns. Slates retain their original model
IDs even when a future model artifact changes. Pending bets contribute to committed
stake but not settled ROI. No settled bets means unavailable P&L/ROI, not a zero
return. Any single-night result is descriptive, not evidence of a persistent edge.

Settlement checks run independently every two minutes, starting two hours after a
game's scheduled tipoff. They accept only the existing exact-condition/token/rules
checks and official CLOB winner resolution. Scores, last trades and apparent game
completion cannot create a payout. Void/split/ambiguous markets remain unresolved.
Unresolved records are rotated by oldest check time so earlier unavailable results
cannot starve tonight's games. Settled records are immutable and not polled again.
The change from four hours to two only affects when official resolutions are checked;
entry selection, frozen probabilities and payout logic are unchanged.

NBA jobs tolerate a bounded late scheduler wakeup, coalesce missed polls, and never
backdate a quote. Local collection still depends on the app, an awake laptop and
network access. A temporary 12-hour idle-sleep assertion is used for this evening's
run; it does not make the app work when the computer is shut down or lid-closed.
Research paper returns include modeled entry fees and slippage, not wallet funding,
gas or unobserved queue/fill effects. Real execution profitability remains unproven.

Persistent data keys: `nba:slate:YYYY-MM-DD` for schedule coverage; `nba:f:<entry-digest>`
for frozen entries; `nba:s:<entry-digest>` for official settlements; `nba:c:<entry-digest>`
for polling rotation. The `/product/alpha/nba` endpoint exposes `nightly` and
`settlement_health`; existing aggregates and forecasts remain available.

The initial review window is December 2–8, 2026, with review on December 9 after
settlements arrive. Seven calendar days do not establish a reliable edge or authorize
real-money execution. Keep evaluation models fixed; later training candidates require
separate versioned forward cohorts. Report sample size, missing coverage, P&L, ROI
and calibration before deciding whether more testing is needed. Model bankrolls
are current balances across dates, while the game table and ROI are for the listed night.

The seven-day dashboard summary is anchored to the first recorded date of this
policy (December 2–8 for this run). It adds daily stakes, observed entry fees and
realized net P&L by exact model ID, and divides net P&L by total settled stake.
It never averages daily ROI, mixes model versions, subtracts fees twice, or counts
pending bets as losses. Elapsed dates without a saved slate remain explicitly
unrecorded; future dates are not reported as missing. The first-week summary remains
available after its end, alongside the latest seven daily tables.
