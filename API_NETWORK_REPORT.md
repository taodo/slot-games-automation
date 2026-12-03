# Sakura Neko passive API and network validation

On 25 November 2026, I observed two headed Chromium free-demo sessions through Playwright. **All 21 successful spin responses reconciled** against the displayed 0.40 fun-credit paytable and the preceding acknowledged balance. Two rapid double-clicks from idle each produced one paid request and one settled transaction. The existing **BUG-001** reproduced again. Recovery returned a fresh balance **15.64 fun credits below the last acknowledged balance** and removed the remaining bonus state.

Requests originated from the normal demo UI and its automatic free-spin progression. The browser context went offline for two seconds to reproduce the existing recovery defect. No transactional requests were sent directly or replayed, and no payloads or outcomes were edited. This follow-up covers demo credit behavior only. It adds natural bonus entry and full natural bonus completion to the earlier coverage.

The [Playwright runbook](scripts/PLAYWRIGHT_RUNBOOK.md) describes how to repeat the passive checks and optionally compare demo identity before and after recovery.

## Observed traffic and schemas

The [observed schema inventory](evidence/network/passive-api/schemas.json) lists field paths, types, query parameter names where captured, status codes, and references to exact JSONL records. These are observed variants rather than a published contract. String values and credentials are omitted. Transaction identifiers use local aliases. Recorded numbers are actual sample values where allowed, and type markers represent redacted values. The game iframe and game API shared `sakura-neko.chalarm.co` in these runs.

| Observed HTTP request | Request shape in the capture | Response shape used in QA |
|---|---|---|
| `POST slotsplay.app/game_json` | Form fields `country`, `gameid` | 200, launcher metadata including `id`, `title`, `direct_url`, flags and a `mobile` object |
| `GET /`, `GET /config.json` | No body | 200, iframe document and JSON configuration with `envURL`, `databaseURL`, `commonassetsURL` respectively |
| `GET /client/player/fun-mode-token` | No body | 200, credential and demo context fields. Values redacted. |
| `POST /client/player/authorize-game` | JSON including `gameCode`, credential/context fields, `language`, `isFun`, and `excludeLog` in one observed variant | 201, `balance`, `freeSpins`, `currency`, and optionally `lastState.infoGame` and `lastState.spinResult`. Authorization data omitted. |
| `GET /sakura-neko/config` | No body | 200, `betSizes[]`, `betLevels[]`, `config` including `baseBet`, `payTable`, `defaultMatrix`, `scatterIndex`, `wildIndex`, plus `gameFeatures` and `betQuerySupportDays` |
| `GET /client/lobby-url`, `GET /client/game/buy-free-spins`, `GET /client/player/campaign-rewards` | No bodies. Names of observed query keys are in the schema inventory. | 200, URL object, purchase-option array, and `{data: []}` reward response, respectively. |
| `POST /sakura-neko/spin` | JSON with `betSize`, `betLevel` and credential/context fields. The observed buy request additionally carried `buyFreeSpinId`, whose value is omitted. | 201, `totalBet`, `updatedBalance`, `totalWin`, free-spin flags/counters and `result[]`. Each result contained `matrix[]`, `winlines[]`, `winAmount`, `currentMul`, `payoutSymbols[]`. Each populated payout symbol contained `symbol`, `column`, `way`, `winAmount`. |
| `GET /sakura-neko/bets`, `GET /sakura-neko/total-bets` | No bodies. Date/filter fields were observed by name, plus `skip` and `limit` on `/bets`. | 200. `/bets` returned records with `id`, `parentBetId`, `betSize`, `betLevel`, `amount`, `earn`, `endingBalance`, `isGetFreeSpin` and `spinResult` among other fields. `/total-bets` returned `sumBetAmount`, `sumProfit` and `totalBets`. |

The game attempted connections to the WebSocket hub at `gamify-staging.webpubsub.azure.com`. Each of three observed attempts logged `ERR_NAME_NOT_RESOLVED` and closed with **zero sent or received frames**. There is no observed WebSocket message schema. Spins and Game History still worked over HTTP. A causal link between this DNS failure and BUG-001 was not established.

## Bet, payout, balance and transaction evidence

The UI showed a 0.40 bet. Observed spin request values were bet size 0.01 and level 2, matching the UI calculation `20 × 0.01 × 2 = 0.40`. The free-spin requests retained those selectors with `totalBet = 0`. The purchased feature charged `75 × 0.40 = 30.00` once. The natural trigger contained four Scatters, awarded ten spins, counted down to zero, and flagged the final free spin. Its cumulative payout was 16.96.

| Sample | Prior balance | Cost | Award | Expected settled balance | Actual API and settled UI | Actual − expected |
|---|---:|---:|---:|---:|---:|---:|
| Natural trigger and ten free spins | 100,000,000.00 | 0.40 | 16.96 | 100,000,016.56 | 100,000,016.56 | 0.00 |
| Idle double-click 1 | 100,000,016.56 | 0.40 | 29.28 | 100,000,045.44 | 100,000,045.44 | 0.00 |
| Idle double-click 2, fresh session | 100,000,000.00 | 0.40 | 0.32 | 99,999,999.92 | 99,999,999.92 | 0.00 |

Each idle double-click produced one `POST /spin` and one paid History row. The first session showed two total paid records, one for the natural feature and one for the double-click. Their total bet was 0.80 and net profit was 45.44, matching the aggregate History API response. The second session showed one record and net profit −0.08 (`0.32 − 0.40`). Clicks during automatic free spins were excluded from the idle duplicate test.

The live `/spin` responses did not carry a transaction ID. In the second session, I compared the exact identifier visible in Game History with `/bets.data[].id` and `/authorize-game.lastState.infoGame.lastBetId`. Both matched the same UI row. The sanitized capture records `matched_ui_row: history-row-1` on both values with alias `id-001`. Its `endingBalance`, `earn`, bet and zero-free-spins state matched the corresponding settled UI and spin. This verifies one exact ID across History and the authorization snapshot. Per-free-spin IDs were not independently matched to UI rows.

[Natural bonus settlement](evidence/network/passive-api/bonus-after-welcome.png) · [Double-click 1 settlement](evidence/network/passive-api/base-double-settled.png) · [Double-click 2 settlement](evidence/network/passive-api/id-session-settled.png) · [History with ID masked](evidence/network/passive-api/id-session-history.png) · [Capture carrying the exact-match result](evidence/network/passive-api/traffic-1795575370044882900.jsonl)

## Cascade and multiplier calculation

I used the in-game paytable at 0.40 and independently enumerated left-to-right matching ways from the returned reel matrices, counting an expanded symbol once and using Wild substitutions on the eligible reels. I compared the resulting symbol awards with `payoutSymbols`, multiplied each tumble subtotal by its reported effective factor, then summed tumbles and compared the result with `totalWin` and `updatedBalance`. The Cat count at the opening matrix matched the expected starting factor for the observed base and bonus spins. I also checked a tumble where two additional Cats changed the factor from ×4 to ×8. Full Cat identity tracking across every possible cascade and retrigger remains untested.

One three-win bonus cascade reconciled as follows. The initial winning tumble paid `0.12 × 3 × 4 = 1.44`. The next paid `(0.02 + 0.02) × 4 = 0.16`. After two Cats increased the factor to ×8, the third paid `(0.12 × 4 + 0.02 + 0.04) × 8 = 4.32`. The round total was 5.92 in the calculation and response, with a 0.00 discrepancy. Across the two captures, all **33 returned tumble states, including 12 winning tumbles and 18 symbol awards**, reconciled. The [per-round expected, actual and discrepancy values](evidence/network/passive-api/reconciliation.json) can be reproduced with [validate_passive_rounds.py](scripts/validate_passive_rounds.py).

## Confirmed recovery defect and response delays

**BUG-001, confirmed Major, one additional reproduction (three across the two QA passes).** At 02:54:59 UTC the last successful free-spin request returned HTTP 201 with `updatedBalance = 100000015.64`, `freeSpins = 3`, and `isLastFreeSpins = false`. During the simulated interruption, the next UI-generated `/spin` request failed with `net::ERR_INTERNET_DISCONNECTED` at 02:55:03 UTC and produced no HTTP response or payout body. The browser raised `Cannot read properties of null (reading 'updatedBalance')`. The disconnect screen displayed two spins remaining while that request was in flight.

After OK reloaded the iframe, the first successful authorization returned `balance = 100000000`, `freeSpins = 0`, and no `lastState`. Pressing Start showed the initial base-game layout and the same fresh balance. The in-game rules promise continuation from the interruption. The exact final settlement of the failed request is unknown, so the balance discrepancy below is measured against the last acknowledged checkpoint, before any unobserved credit or settlement. It is a demo state loss rather than a verified payout-calculation error.

| Recovery value | Expected or last acknowledged checkpoint | Actual after recovery | Actual − checkpoint |
|---|---:|---:|---:|
| Balance, fun credits | 100,000,015.64 | 100,000,000.00 | **−15.64** |
| Remaining spins, last successful API response | 3 | 0 | **−3** |
| Remaining spins, visible at disconnect | 2 | 0 | **−2** |

[Sanitized failure and recovery request/response evidence](evidence/network/passive-api/BUG-001-recovery.json) · [Disconnect UI](evidence/network/passive-api/disconnect-result.png) · [Recovered UI](evidence/network/passive-api/recovered-fresh-base.png) · [In-game recovery rule](evidence/rules/rules-06.png)

For 21 successful spin requests, browser request start through response end ranged from **145.8 ms to 1,041.4 ms** with a **203.2 ms median**. Two responses took just over one second. The sample had no observed HTTP 4xx or 5xx on the inventoried routes. The deliberately interrupted request had a transport failure instead of an HTTP status. No latency SLA was supplied, and the timings alone did not establish a performance defect. The WebSocket DNS failures remain a technical observation with no demonstrated player impact.

Remaining coverage includes bonus retriggers, exact IDs for individual free spins, other bet settings, and backend settlement of the failed request. The timing sample is too small to characterize production performance.
