# Verified player-name matching, December 5, 2026

The availability experiment could not evaluate Portland because the NBA injury
report lists `Yang, Hansen`, while the player-role dataset lists `Yang Hansen`.
The generic `Last, First` normalizer produced `Hansen Yang` and found no match.
This was an identity-input failure, not a reason to infer zero injury impact.

The fix recognizes both spellings as NBA player **1642905**, verified against
[the NBA player profile](https://www.nba.com/player/1642905/yang-hansen) and
[the official injury report](https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-01_01_45AM.pdf).
The live December 5 report also contains `Yang, Hansen`; the source replay uses
its actual receipt time and SHA-256
`7a93e63e24122c3954357879e854e3135b70dc8adf8701b17c2d2d8510732e64`.
The unchanged matcher fails on those inputs; the fix resolves the correct ID
and uses his prior role history in the same availability feature calculation.

Only this verified alias is added. Arbitrary name reversal, approximate spelling
and suffix removal are not allowed. A duplicate normalized name, wrong player ID,
unknown name or duplicate official player still blocks the forecast. The shared
normalizer also prevents an official Out player from appearing as a confirmed
starter under the other spelling, and prevents two spellings counting as two
different starters.

New availability evidence records `name_match_version= nba-names-v2-verified-aliases`
and each reported name, role-dataset name and matched player ID. The collector
already preserves these inputs in frozen challenger entries and raw comparisons.
The identity fix is prospective: December 3's missed Jazz–Portland challenger
snapshot remains missed, and earlier entries and settlements are never rebuilt.

Model coefficients, model IDs, the 48-hour player-history delay, report freshness
and pregame cutoffs, fee/slippage calculations, $300 separate starting bankrolls,
$20 flat entries and December 2–8 review cohort stay fixed. This is a documented
input-pipeline correction within the paper experiment, not new training or proof
of a profitable strategy. Missing official reports still block the challenger.

Regression coverage includes both spellings, the player's actual role effect,
wrong IDs, alias collisions, duplicate reports, arbitrary-name rejection, official
Out/confirmed-starter conflicts and duplicate lineup aliases. The focused
availability, bankroll, journal and nightly-result suite passed all 48 tests.
Live deployment verification compares every saved frozen entry and settlement
with the pre-deploy export, checks fresh cloud collection and the corrected
Portland challenger, and retains proof outside the public repository.

Deployment passed those checks at 3:12 p.m. Chicago time on December 5, ahead of
the 6:00 p.m. and 8:30 p.m. entry windows. All 58 saved frozen/settlement records
and both model totals matched the pre-deploy export. Portland returned both
challenger outcomes with player 1642905 resolved. Boston–Detroit still lacked a
complete official report at that check and correctly remained unavailable.
The full local suite passed 279 tests (one PostgreSQL-only skip); exact-revision
CI 47569266055 passed Python 3.11/3.12/3.13 with PostgreSQL, frontend contracts,
migration checks and Docker/Compose validation.
