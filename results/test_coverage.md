# Test coverage

Planned: 37. Executed: 33. PASS: 31. FAIL: 2. NOT_TESTED: 4. Pending: 0.

Counts represent scenario objectives, not individual commands, screenshots, spins or reproduction attempts. PASS is limited to the stated objective. Multiple failed recovery triggers can map to one defect.

| ID | Scenario | Status | Observation / limitation | Evidence |
|---|---|---|---|---|
| TC-01 | Cold host/demo loading | PASS | Initial demo and Start reached; readiness distinguished from document load. | [evidence](../evidence/screenshots/demo-first-launch.png) |
| TC-02 | Iframe/canvas discovery | PASS | Cross-origin Cocos canvas identified. | [evidence](../evidence/performance/cold-loaded.json) |
| TC-03 | Rules/paytable discovery and capture | PASS | Both tabs and scrollable sections captured; pre-rules restart deviation disclosed. | [evidence](../evidence/rules/rules-top.png) |
| TC-04 | Normal spin lifecycle | PASS | Spin, cascades and return to idle observed. | [evidence](../evidence/screenshots/normal-spin-settled.png) |
| TC-05 | Rapid double-click | PASS | One 0.20 debit in one double-click sample; final award 4.52 reconciled. | [evidence](../evidence/screenshots/viewport-small-mobile.png) |
| TC-06 | Active-round bet adjustment | PASS | Plus input during active round did not change 0.20 accepted bet. | [evidence](../evidence/screenshots/active-controls.png) |
| TC-07 | Minimum bet boundary | PASS | Repeated decrement stayed at 0.20. | [evidence](../evidence/screenshots/minimum-bet-boundary-repeat.png) |
| TC-08 | Maximum bet boundary | PASS | Max Bet applied; subsequent plus input retained 40.00. | [evidence](../evidence/screenshots/verified-max-bet-boundary.png) |
| TC-09 | Settled balance reconciliation | PASS | Three initial round totals reconciled; no backend-ledger assertion. | [evidence](../evidence/screenshots/normal-spin-settled.png) |
| TC-10 | Cascading transitions | PASS | Winning-symbol removal, new symbols, additional awards and settlement observed visually. | [evidence](../evidence/screenshots/third-round-later.png) |
| TC-11 | Cat multiplier presentation | PASS | Main/bonus multiplier presentations observed; full arithmetic is separate. | [evidence](../evidence/screenshots/bonus-cpu-4x.png) |
| TC-12 | Independent ways/multiplier payout calculation | NOT_TESTED | No complete per-tumble symbol/outcome record; canvas screenshots are insufficient for an exhaustive arithmetic oracle. | — |
| TC-13 | Idle menus and rules closure | PASS | Game Info and menus opened and closed; bet dialog inspected. | [evidence](../evidence/screenshots/game-menu-after-wait.png) |
| TC-14 | Menu input during active round | PASS | Active input caused no observed round interruption; menu opened when idle. | [evidence](../evidence/screenshots/active-controls.png) |
| TC-15 | Auto Spin start/stop | PASS | Selected 10, observed counter 9, pressed Stop and returned to a normal spin control; no full 10-round run. | [evidence](../evidence/screenshots/autoplay-active.png) |
| TC-16 | Turbo control and spin | PASS | Turbo indicator enabled; subsequent spin and settlement observed. Exact speed improvement not measured. | [evidence](../evidence/screenshots/turbo-enabled.png) |
| TC-17 | Buy Feature cost and deduction | PASS | 0.40 × 75 = 30.00 shown and deducted on confirmation. | [evidence](../evidence/screenshots/bonus-entry.png) |
| TC-18 | Purchased free-spin entry | PASS | Feature entered and remaining counter plus initial multiplier observed. Exact award splash was not captured. | [evidence](../evidence/screenshots/repro2-bonus-before-interruption.png) |
| TC-19 | Uninterrupted bonus completion and total settlement | NOT_TESTED | Both purchased feature sessions were interrupted for recovery validation within the timebox. | — |
| TC-20 | Bonus retrigger | NOT_TESTED | No verified retrigger occurred during observed feature windows; outcomes were not forced. | — |
| TC-21 | Naturally triggered bonus | NOT_TESTED | No natural base-game trigger was observed; only the permitted Buy Feature path was exercised. | — |
| TC-22 | Tab switch during active round | PASS | Two-second tab switch followed by a settled playable round. | [evidence](../evidence/screenshots/normal-spin-settled.png) |
| TC-23 | Resize after active spin input | PASS | Resized 1920×1080 to 1366×768 200 ms after spin input; game continued and remained usable. | [evidence](../evidence/screenshots/resize-during-turbo-round.png) |
| TC-24 | Refresh during active round | FAIL | One active-round refresh attempt reopened a fresh demo at initial balance/default bet rather than the interrupted 40.00-bet state. Supporting interruption-recovery failure; exact refresh trigger not reproduced independently and backend settlement unknown. | [evidence](../evidence/screenshots/refresh-final-recovery.png) |
| TC-25 | Brief offline interruption and recovery | FAIL | BUG-001: bonus entitlement discarded after recovery in 2/2 attempts. | [evidence](../evidence/screenshots/repro2-reset-base-game.png) |
| TC-26 | Viewport 1920×1080 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-desktop.png) |
| TC-27 | Viewport 1366×768 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-laptop.png) |
| TC-28 | Viewport 320×568 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-small-mobile.png) |
| TC-29 | Viewport 375×667 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-iphone-se.png) |
| TC-30 | Viewport 360×800 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-android.png) |
| TC-31 | Viewport 393×852 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-modern-iphone.png) |
| TC-32 | Viewport 844×390 | PASS | Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim. | [evidence](../evidence/screenshots/viewport-landscape.png) |
| TC-33 | Small-mobile menu/paytable | PASS | Menu and paytable reachable at 320×568 using mouse input. | [evidence](../evidence/screenshots/mobile-paytable.png) |
| TC-34 | Portrait/landscape and fullscreen transitions | PASS | Rotated by resizing and opened/closed host overlay; Close ended demo. Preservation on Close not asserted. | [evidence](../evidence/screenshots/host-small-mobile.png) |
| TC-35 | Cold/warm loading and resources | PASS | Individual fresh-context and same-context warm samples captured; not a controlled benchmark. | [evidence](../evidence/performance/cold-loaded.json) |
| TC-36 | Bounded CPU/animation observation | PASS | Game-frame 4× CPU command applied and reset; buffer reset and metrics captured. No production-performance defect inferred. | [evidence](../evidence/performance/game-target-cpu-4x.json) |
| TC-37 | Heap and DOM across limited rounds | PASS | Dedicated game-frame heap/DOM before, during and after three initiated rounds plus verified idle captured. No leak conclusion. | [evidence](../evidence/performance/verified-idle-heap.json) |
