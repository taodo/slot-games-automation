# Sakura Neko — Exploratory QA Report

## 1. Executive summary

Actual testing was performed against the free demo at https://www.gambl.com/games/naga-games/sakura-neko on 25 November 2026, using Python Playwright and headed Chromium. No accounts, real money, request rewriting, outcome manipulation, or game-source changes were used.

The later [passive API and network follow-up](API_NETWORK_REPORT.md) adds successful natural bonus completion, independent paytable reconciliation, transaction ID checks, and one additional BUG-001 reproduction. The counts below describe the original exploratory pass.

**One confirmed Critical/Major game defect was reproduced twice:** a brief network interruption during purchased free spins causes recovery to start a fresh demo rather than resume the remaining free spins. The reproduction includes a failed game spin request and an unhandled `updatedBalance` exception. This conclusion is limited to the tested demo; real-money persistence and financial loss were not tested.

No confirmed Minor/Trivial game bugs or host-page defects were established. One separate suspected technical issue and one usability optimization are recorded below. These are excluded from the primary bug report.

Execution totals and individual outcomes are recorded in [test coverage](results/test_coverage.md) and [findings](results/findings.json). PASS means that the stated bounded objective was observed, not that every possible outcome or configuration was validated.

**Final totals:** 37 scenario objectives; 33 executed, comprising 31 PASS and 2 FAIL; 4 NOT_TESTED. The two failed objectives concern interruption recovery and do not represent two independently confirmed bugs. Confirmed Critical/Major: 1; confirmed Minor/Trivial: 0; suspected issues: 1; optimization opportunities: 1; host-page issues: 0.

Preparation began at approximately 09:09 Asia/Bangkok. Recorded browser sessions ran from 09:11:47 to 09:34:48, including instrument restarts. Reporting and evidence checks were completed within the 30-minute task timebox.

## 2. Test environment

| Property | Actual environment |
|---|---|
| Operating system | Windows 11, build 26200 |
| Python | 3.12.10 |
| Browser | Playwright Chromium 153.0.8010.12, headed |
| Game | Sakura Neko, displayed version V 1.0.105 |
| Engine | Console identifies Cocos Creator v2.4.5 |
| Host | www.gambl.com |
| Embedded game origin | sakura-neko.chalarm.co |
| Rendering | Canvas in a cross-origin iframe; gameplay controls rendered inside canvas |
| Credits | Demo currency displayed as `fun`; initial balance 100,000,000.00 |
| Device testing | Desktop browser viewport resizing; desktop user agent and mouse input |
| Network baseline | Existing client connection, no baseline network throttling |
| Synthetic conditions | Two 2-second client offline intervals; bounded 4× CPU slowdown observations |
| Evidence timestamps | UTC in JSON; local testing timezone Asia/Bangkok, UTC+07:00 |

The requested viewports were exercised: 1920×1080, 1366×768, 320×568, 375×667, 360×800, 393×852, and 844×390. Host chrome and the desktop scrollbar reduce the embedded game's usable dimensions. For example, the 844×390 viewport gave the game iframe 829×295 CSS pixels.

The workspace initially contained no project files or Git metadata. Existing Python and Playwright installations were used without installing or upgrading dependencies. Restricted execution stalled before driver startup; the approved unrestricted process launch successfully started the installed driver.

## 3. Scope and methodology

The exploratory harness in [exploratory_test.py](scripts/exploratory_test.py) attaches console, exception, request-failure, response, timing, and WebSocket-open listeners before navigation. An initialization script collects requestAnimationFrame intervals and long tasks inside frames. CDP collects heap and DOM measurements, including a dedicated game-frame session in the final measurement run.

Actions use normal host controls and screenshot-verified canvas coordinates. The command transcript is retained in `commands/*.done`; `results/execution_log.json` records timestamps, actions, results, and instrumentation errors. Screenshot filenames describe intended observations; only explicitly referenced, visually checked captures support conclusions.

Financial checks use settled displayed balance, actual selected bet, and displayed total round win. No inference about theoretical RTP was made. API URLs, statuses, request sizes, and timings were collected; authentication payloads and game response bodies were deliberately not saved. No server-side ledger validation is claimed.

| Observed round | Prior settled balance | Actual cost | Total round award | Final settled balance |
|---|---:|---:|---:|---:|
| Unplanned round after instrument restart | 100,000,000.00 | 0.40 | 9.92 | 100,000,009.52 |
| Normal round with active-control/tab checks | 100,000,009.52 | 0.20 | 0.12 | 100,000,009.44 |
| Rapid double-click sample | 100,000,009.44 | 0.20 | 4.52 | 100,000,013.76 |

All values are demo fun credits. Each row satisfies prior balance − cost + award = final balance. The 4.52 settlement is visible in the subsequent viewport captures, after the earlier Big Win presentation completed.

**Execution deviations:** Game Info and the initial paytable were opened before the first run's spins. After an instrumentation restart, an unintended normal demo round occurred before the entire rules text had been read. It is retained and disclosed, not presented as compliant pre-rules gameplay testing. Later exploration followed the captured rules. One command-file naming collision stopped the harness; unique archival filenames were added and execution resumed with the cumulative evidence preserved. A hidden fullscreen-control click timed out after closing the host overlay; this is an automation limitation, not a game defect.

## 4. Mechanics verified from in-game rules

These are transcribed from the live Game Info display, not the host marketing text. “Rule verified” means the rule was read; it does not imply its implementation was exhaustively tested.

- Six reels and five rows, with an additional reel above reels 2–5. The paytable advertises 2,025–32,400 ways.
- Winning symbols run consecutively from the leftmost reel toward the right. The number of ways is the product of matching symbols on successive reels; symbol payout is multiplied by winning ways. Simultaneous wins are added.
- Some symbols on reels 2–5 occupy two to four spaces but count as a single symbol for payout calculations. Wild substitutes for all symbols except Scatter and appears only on reels 2–5.
- The base bet is 20. Bet levels are 1–10. Total bet = base bet × bet size × bet level. Paytable currency amounts update with the selected bet. The observed initial configuration was 20 × 0.01 × 2 = 0.40 fun credits. The minimum observed total bet was 0.20; the Max Bet dialog selected 40.00.
- Winning symbols disappear and the remaining symbols tumble down; replacement symbols arrive from above. Further wins continue until there are no more winning combinations. The rules state no limit on the number of tumbles and say base-spin wins are credited after its tumbles finish.
- Wilds-on-the-Way: eligible expanded symbols on reels 2–5 can have silver frames, excluding Wild and Scatter. A silver-framed winning symbol becomes a randomly selected non-Wild/non-Scatter symbol with a gold frame after the following cascade; a gold-framed winning symbol becomes a Wild after the following cascade. See [supplemental rules](evidence/rules/verified-wilds-detail.png). These transformations were read and visually observed, but not exhaustively validated.
- In the main game, each Cat increases the win multiplier by 2 before wins are paid. Visible ×4 and higher presentations were observed; independent per-tumble arithmetic was not fully reconciled.
- Four Scatters anywhere trigger 10 free spins, with five additional free spins for each additional Scatter. Free spins can retrigger. During free spins the multiplier starts at ×2 and increases by 2 for each Cat before payment.
- Buy Feature costs 75 times the total bet; free spins retain the initiating bet size and level. At bet 0.40, the dialog showed 30.00 and the balance deduction was exactly 30.00.
- The rules promise interrupted games will resume where interrupted upon reconnection. This is the expectation used for BUG-001.
- Documented controls include Spin, spacebar spin/hold on PC, tapping to stop reel presentation, Auto Spin and Stop, plus/minus, bet selectors and Max Bet, wallet display, Turbo Spin, sound, Game Info, History, More Settings, and Close. The Auto Spin dialog offered 10, 20, 30, 50, and 100 rounds. Ten was selected, then stopped after starting; 100 rounds were not executed.
- The rules display theoretical RTP 96.48%. This value was read only and was not statistically tested.

### Displayed symbol payouts at a 0.40 total bet

Amounts below are fun credits per displayed symbol award before multiplying by winning ways and any applicable multiplier. Column headings are consecutive reel counts.

| Symbol | 3 | 4 | 5 | 6 |
|---|---:|---:|---:|---:|
| Cat | 0.60 | 0.80 | 1.00 | 2.00 |
| Drum | 0.40 | 0.50 | 0.60 | 1.00 |
| Lantern | 0.20 | 0.50 | 0.60 | 0.80 |
| Fan | 0.16 | 0.30 | 0.40 | 0.60 |
| Nigiri sushi | 0.12 | 0.20 | 0.24 | 0.30 |
| Maki sushi | 0.12 | 0.20 | 0.24 | 0.30 |
| A | 0.08 | 0.12 | 0.16 | 0.20 |
| K | 0.08 | 0.12 | 0.16 | 0.20 |
| Q | 0.02 | 0.04 | 0.06 | 0.08 |
| J | 0.02 | 0.04 | 0.06 | 0.08 |
| 10 | 0.02 | 0.04 | 0.06 | 0.08 |

Scatter and Wild were identified separately in the paytable without ordinary symbol payout values. Evidence: [paytable top](evidence/rules/paytable-fullscreen-top.png), [paytable lower](evidence/rules/paytable-lower.png), [rules top](evidence/rules/rules-top.png), [tumble and feature cost](evidence/rules/rules-02.png), [multipliers and free spins](evidence/rules/rules-03.png), and [disconnection rule](evidence/rules/rules-06.png). Additional overlapping scroll captures are retained in `evidence/rules/`.

## 5. Confirmed bug reports — sorted by severity

### BUG-001 — Network recovery discards purchased free spins and restarts the demo

- **Classification:** CONFIRMED_BUG
- **Severity Category:** Critical/Major — Major
- **Owner:** Embedded Sakura Neko demo/game integration. The error dialog, bonus counter, reset balance, and failed spin endpoint belong to the game origin. The evidence does not establish the backend root cause or real-money behavior.
- **Environment:** Windows 11; headed Chromium 153.0.8010.12; game V 1.0.105; 1920×1080 host viewport, fullscreen game overlay; demo bet 0.40 fun.
- **Reproducibility:** 2/2 network-interruption attempts. Attempt 1 followed an earlier CPU observation, reset to normal speed before disconnecting. Attempt 2 used normal CPU speed throughout.
- **Preconditions:** Free demo started; in-game rules read; sufficient demo credits; Buy Feature confirmed for 30.00 fun; free spins in progress.

**Steps to Reproduce**

1. Open the target host page, choose Play for free, and select Start.
2. Open the host fullscreen overlay. At a 0.40 bet, select Buy Feature, verify cost 30.00, and select Start.
3. Allow the free-spin feature to begin and record the remaining-spin counter and current balance.
4. Set the browser context offline for )`.
5. Observe the game's “Network disconnected!”two seconds using `context.set_offline(True)`, without changing any requests or response data; restore it with `context.set_offline(False dialog. After connectivity is restored, select OK, wait for the title screen, and select Start.
6. Observe the base-game state, balance, and absence of the remaining free-spin session.

**Actual Result**

Attempt 1 stopped at seven remaining free spins with balance 99,999,983.20 fun and displayed ×8. After OK and Start, the game showed its initial base-game layout, 100,000,000.00 fun, and no remaining bonus. Attempt 2 had 14 spins before interruption and 13 at the disconnect dialog, with balance 99,999,970.00 and ×6. Recovery again returned to a fresh base game at 100,000,000.00. The interrupted purchased feature did not resume.

**Expected Result**

After reconnection, resume the interrupted session and conclude it successfully, preserving the remaining bonus entitlement and consistent transaction state, as stated in the in-game Disconnection rules. An acknowledgement or reload may be necessary, but must not silently replace the feature with a fresh demo.

**DevTools Evidence**

Both attempts generated an unhandled JavaScript exception:

```text
Cannot read properties of null (reading 'updatedBalance')
```

The exception timestamps were 02:22:45.702541 UTC and 02:25:18.298172 UTC. Each was correlated with a failed request to `https://sakura-neko.chalarm.co/sakura-neko/spin`, failure `net::ERR_INTERNET_DISCONNECTED`, at 02:22:46.166463 UTC and 02:25:18.821050 UTC respectively. These are expected transport failures during the deliberate offline interval; the defect is the lost game state during recovery. No HTTP error status is asserted for an offline request with no response.

The iframe's game-scene initialization messages recur after OK. The host remains on the target page. See [correlated console events](evidence/console/BUG-001-correlated-events.json), [network events](evidence/network/events.jsonl), and the timestamped command log.

**Impact Assessment**

The player loses access to an in-progress purchased demo feature and cannot complete that session through the offered recovery path. This undermines continuity and confidence in recovery. Actual real-money loss, production-account behavior, and backend settlement were outside scope and are not alleged.

**Recovery / Workaround**

OK and Start restore a playable fresh demo, but do not recover the interrupted bonus in either attempt. No workaround preserving the feature was established.

**Evidence References**

- [Feature cost confirmation](evidence/screenshots/buy-feature-confirmation.png)
- [Attempt 1: disconnected bonus](evidence/screenshots/bonus-reconnected.png)
- [Attempt 1: fresh game after recovery](evidence/screenshots/network-resume-start-result.png)
- [Attempt 2: active bonus before interruption](evidence/screenshots/repro2-bonus-before-interruption.png)
- [Attempt 2: disconnected with 13 remaining](evidence/screenshots/repro2-reconnected.png)
- [Attempt 2: fresh base game](evidence/screenshots/repro2-reset-base-game.png)
- [Expected disconnection behavior](evidence/rules/rules-06.png)

![Attempt 2 — interrupted feature](evidence/screenshots/repro2-reconnected.png)

![Attempt 2 — fresh game after recovery](evidence/screenshots/repro2-reset-base-game.png)

No confirmed Minor/Trivial defects were established.

An additional active-round refresh check also returned to an initial demo after reopening: before refresh, balance was 99,999,997.32 at a 40.00 bet with reels still moving; afterward, balance was 100,000,000.00 and bet 0.40. This is a second failed recovery objective in the coverage totals. The exact refresh trigger was exercised once and is supporting evidence, not a separately confirmed reproducible bug or proof of the same backend root cause. See [active round](evidence/screenshots/refresh-active-round.png) and [reopened state](evidence/screenshots/refresh-final-recovery.png).

## 6. Separate technical observations and optimization opportunities

### SUS-001 — Unhandled exception during demo reopening

**Classification: SUSPECTED_ISSUE; severity not assigned.** At 02:20:30.867254 UTC, reopening the demo after closing the fullscreen overlay produced `Cannot read properties of null (reading 'isEGTD')`. This was observed in one close-and-reopen attempt; that exact sequence was not repeated for rate validation. The title screen and Start still worked. No player-facing failure was established, and this is not a confirmed gameplay defect. Investigate the exception source with a stack trace and a controlled repeated reopen sequence. See [console evidence](evidence/console/events.jsonl) and [successful reopened game](evidence/screenshots/reopen-start-result.png).

### OPT-001 — Landscape usability of the retained portrait layout

**Classification: OPTIMIZATION_OPPORTUNITY; presentation, Minor/Trivial if a product requirement establishes a defect.** At 844×390, the game retains a narrow portrait playfield in a 829×295 iframe. Bet/balance text and small peripheral controls become difficult to read or target. No clipped control or failed interaction was established, and an intentional portrait layout is not being treated as a bug. Consider a portrait recommendation, larger readable financial controls, or a supported landscape arrangement. This viewport-only observation does not establish physical-device touch accessibility.

![844×390 landscape observation](evidence/screenshots/viewport-landscape.png)

### Other observations without established defect impact

- Several initializations logged a WebSocket DNS failure to `gamify-staging.webpubsub.azure.com` with `net::ERR_NAME_NOT_RESOLVED`. Query credentials are redacted. The demo loaded and completed base rounds despite it. No causal relationship to BUG-001 or gameplay impact was established.
- An aborted host casino-logo request occurred on overlay close. This is not a game defect. Collected HTTP response logs did not show 4xx/5xx responses in the observed run; offline failures are recorded separately.
- Fullscreen overlay Close ended the running demo and returned to Play for free. This was observed, but no documented promise that Close preserves a demo was established. It is not counted as a host bug.
- Some controls ignored input during active cascades. Minimum-boundary checks were repeated from a verified idle screen. Early maximum-boundary attempts occurred during cascades and do not by themselves establish the maximum boundary.

### Bounded performance observations

The first fresh browser-context game sample contained 210 resource entries and 7,684,792 resource transfer bytes. Game-document DOMContentLoaded was approximately 401.2 ms and load event end 757.6 ms. The host's game-scene message arrived about 6.74 seconds after demo-launch activity began. The document load event is not the same as readiness of all game assets.

A same-context warm reopening had game-document DOMContentLoaded approximately 70.5 ms and load event end 204.7 ms, with 219 observed resource entries and 39,440 transfer bytes at the later snapshot. Its host game-scene message was about 5.07 seconds after launch activity began. These are individual observations with different snapshot times and asset sets, not a controlled benchmark or service-level guarantee. OS and external cache state were not purged.

The initial game's rAF sample had 1,490 intervals, median approximately 16.7 ms, p95 17.0 ms, and maximum 350.2 ms. Two observed long tasks totalled 353 ms. This includes loading/idle activity and is not a per-spin frame-rate claim. Early buffers capped at 10,000 intervals; unchanged capped arrays were not used as evidence of later animation performance.

The final session reset the game-frame measurement buffer around selected actions and used dedicated game-frame CDP heap counters. Detailed metrics are in `evidence/performance/`, with selected summaries in `results/performance_summary.json`. Filenames containing “idle” or “settled” reflect the intended capture point; screenshots determine whether a round was actually idle. Some captures still show active cascades, so their heap values are labelled active/later samples rather than post-idle recovery.

No confirmed performance defect or memory leak was established. Heap growth across a few rounds can reflect allocations, retained assets, and garbage-collection timing. No forced collection, retention-path analysis, or extended soak was performed. CPU throttling is a synthetic condition; it is not classified as a production defect.

Measured game-frame heap used was 23.30 MiB before play, 34.16 MiB at the later autoplay snapshot, 30.44 MiB after the Turbo sample, and 36.61 MiB at verified idle after three initiated rounds. Corresponding DOM node counts were 329, 331, 332, and 338. These samples show allocation variation and do not establish a leak. The final verified idle screenshot showed total win 25.64 and playable controls; earlier files named `game-heap-recovery-idle` were still associated with active cascades and are not the verified idle baseline.

The game-target 4× CPU sample contained 664 rAF intervals spanning 11,078.1 ms between measurement reset and metrics capture (including the requested eight-second wait and capture overhead), p95 17.0 ms, maximum 17.2 ms, and no recorded long tasks in that reset window. The separate Turbo/resize sample spanned 20,354.2 ms, p95 16.9 ms, maximum 150.1 ms, with one 148 ms long task. rAF cadence is not proof of every rendered animation frame or absence of perceptual stutter. No sustained freeze was observed in these bounded samples.

## 7. Critical regression checklist — exactly 10 items

These are patch sign-off objectives, not claims that all were passed in this exploratory session.

| # | Verification objective | Expected outcome |
|---|---|---|
| 1 | Load Sakura Neko and open every Game Info/Paytable section at supported viewports. | Correct version, readable rules, reachable controls, and paytable amounts matching the selected bet; no blocking initialization error. |
| 2 | Exercise bet size/level selectors, 20-base-bet calculation, minimum, maximum, and active-round locking. | Total bet equals 20 × size × level; boundaries are enforced and the accepted round cost cannot change mid-round. |
| 3 | Run normal, rapid double-click, Turbo, spacebar, and Auto Spin start/stop lifecycles. | Only accepted rounds are charged, controls return to idle, and stopping autoplay prevents additional scheduled rounds. |
| 4 | Reconcile settled wallet values with bet cost, all tumbles, and total round payout. | Final balance = prior settled balance − actual cost + total award, without duplicate debit/credit or stale financial labels. |
| 5 | Verify consecutive left-to-right ways, expanded symbols, and Wild substitution on reels 2–5. | Winning-way count and payout follow the paytable; expanded symbols count once and Wild does not substitute for Scatter. |
| 6 | Verify tumble resolution and framed-symbol Wilds-on-the-Way transitions. | Winning symbols clear, replacements cascade, eligible frames transform according to the rules, and the chain ends only after no wins remain. |
| 7 | Verify Cat multiplier presentation and arithmetic in main-game and bonus tumbles. | Each Cat adds 2 before the corresponding payment; bonus starts at ×2, and displayed awards agree with the applicable multiplier. |
| 8 | Trigger four and additional Scatters, retrigger free spins, and enter through the 75× Buy Feature path. | Four Scatters award 10 spins, each additional Scatter adds five, retriggers follow rules, purchase charges exactly once, and initiating bet settings are retained. |
| 9 | Check all seven requested sizes, rotation, fullscreen, menus, and resizing/tab switching during animations. | Financial values and controls remain readable/reachable; layout changes do not lose accepted rounds or create duplicate input. |
| 10 | Interrupt connectivity and refresh during base rounds and free spins, including BUG-001's two-second interruption. | Reconnection resumes the interrupted session and bonus entitlement, preserves consistent settlement, and produces no unhandled null-response exception. |

## 8. Limitations and unexecuted scenarios

See [test coverage](results/test_coverage.md) for explicit NOT_TESTED reasons. Important limits include independent per-tumble payout/multiplier arithmetic, natural bonus triggering, bonus retriggering, uninterrupted bonus completion, and transaction persistence beyond the observed demo UI. Random outcomes were not forced. The two purchased bonus sessions were deliberately interrupted for defect validation.

Mobile tests used viewport resizing in desktop Chromium, not a physical phone, mobile operating system, mobile user agent, or real touch input. Audio correctness, screen-reader accessibility, cross-browser behavior, low-memory devices, and long-duration stability were not signed off. No production deployment or real-money environment was accessed.

The source of truth was the in-game rules; the pre-rules execution deviation is disclosed in Section 3. Some captures intentionally document unsuccessful navigation/disabled controls. They are retained as an audit trail and excluded from supporting claims.

## 9. Evidence and deliverables

| Artifact | Purpose |
|---|---|
| `scripts/exploratory_test.py` | Executed headed Playwright harness and instrumentation |
| `commands/*.done` | Recorded action inputs; `.cancelled` denotes commands not executed after a restart |
| `evidence/rules/` | Paytable and scrollable rules screenshots |
| `evidence/screenshots/` | Gameplay, recovery, responsive, and attempted-interaction captures |
| `evidence/console/events.jsonl` | Sanitized console messages and unhandled exceptions |
| `evidence/network/events.jsonl` | Sanitized URLs, response statuses, and failed requests |
| `evidence/network/timings.jsonl` | Request/response timings and byte counts, without payloads/headers |
| `evidence/performance/` | Raw host/frame resource, rAF, long-task, heap, and DOM measurements |
| `results/execution_log.json` | Timestamped action and event history across browser sessions |
| `results/findings.json` | Confirmed finding, suspected issue, optimization, and summary counts |
| `results/test_coverage.md` | Scenario outcomes, evidence, and NOT_TESTED reasons |

Query strings and credentials are removed/redacted from logged URLs. Cookies, authorization headers, request bodies, and response bodies are not included. Asset UUIDs are public resource names rather than session identifiers. Screenshots contain demo balances only.
