# Slot Game QA Flow Rules & Edge-Case Playbook

Reference playbook of common UI, bonus mode, and network protocol patterns across HTML5 slot games so automated QA flows handle unfamiliar games and providers cleanly.

---

## 1. Pre-Game & Onboarding Modals
- **Audio / Sound Prompt:** Many games (e.g., Gaming1) ask `WOULD YOU LIKE TO PLAY WITH SOUNDS?` (`YES` / `NO`) on load. Clicking either option proceeds into the game.
- **Multi-Step Splash / Intro:** Games may chain multiple intro overlays (`CLICK TO CONTINUE` -> `SKIP` / `PLAY` / `START` / `X` icon). Avoid tight step caps; loop until `base_game` is reached with a `SPIN` button and HUD (`BALANCE` / `CREDITS`, `BET` / `STAKE`).
- **Host Wrapper:** Host pages (e.g., `gambl.com`) render `Play for free` and `Fullscreen` buttons outside the game `<iframe>`.

---

## 2. Base Game Controls & Spin Button States
- **Spin / Spacebar:** Most games support clicking `SPIN` or pressing `Space`, provided the game iframe has focus.
- **Spin Turning into `SKIP` / `STOP`:** During active reels or win/feature animations (`WIN`, `Card Pack`, `Big Win`), `SPIN` may temporarily change to `SKIP` or become disabled. Wait for the canvas to settle (`wait_for_canvas_settled`) before treating it as blocked.
- **Bet Adjustment (`+` / `-` and Modal Bet Pickers):** Slot providers use four main UI patterns for changing stake:
  1. **Inline `+/-` or `<`/`>` Arrows (`inline_plus_minus`):** Two dedicated buttons directly on the main HUD (e.g., Pariplay, Gaming1, Pragmatic Play).
  2. **`BET` Button -> Scrollable Picker / Wheel (`modal_scroll_picker`):** No `+/-` on the main HUD; clicking `BET` (e.g., `BET 1.00` at bottom-right in **Rival Gaming / Rival-Powered**) opens a `Bet Options` modal with a scrollable list/wheel of stake values and an `X` close button. Scroll (`mouse.wheel`) if the target stake is off-screen, click the stake value, then close `X`.
  3. **`BET` / Coin-Stack Button -> Grid / Block Chips (`modal_grid_blocks`):** Clicking `BET` or the coin icon opens a grid of clickable stake blocks (`0.20`, `0.50`, `1.00`, `2.00`, ...) with `Confirm`/`OK`/`X` (e.g., Naga Games, PG Soft, Hacksaw).
  4. **`BET` Button -> Multi-Slider / Coins & Coin Value (`modal_sliders`):** Opens separate Coin Value and Bet Level steppers/sliders inside a bet panel.
  - **AI Onboarding Rule:** If inline `bet_plus`/`bet_minus` are absent on `base_game`, always capture `bet_button` (the `BET` / stake / coin-stack button) so QA can test `BET-001..007` via the modal flow.
- **Autoplay:** Demo builds may disable Autoplay, or clicking `AUTO` may open a modal requiring round-count selection (`10`, `25`, `50`, ...) before starting.

---

## 3. Common Bonus Mode & Mini-Feature Patterns
When a spin does not return a normal round or triggers a feature/free-spin mode, games typically follow one of these patterns:

1. **Direct Free Spins:**
   - Displays `YOU WON X FREE SPINS` + `START` / `CONTINUE` / `PLAY`.
   - Plays through all free spins -> displays `TOTAL WIN` summary + `COLLECT` / `CONTINUE` / `OK` to return to `base_game`.
2. **Pick-a-Bonus / Multi-Card Pack (Face-Down Cards / Chests):**
   - Displays multiple interactive objects without text labels (e.g., 3–5 face-down cards in Spin Quest, treasure chests, gems, coins).
   - **Loop clicking each available item** (up to ~5–6 picks per recovery pass) until all picks are revealed or `COLLECT` / `CONTINUE` / `OK` appears.
   - **AI Vision Note:** Prompts must look for *interactive cards/items/chests*, not only text buttons.
3. **Two-Step Customized Bonus (e.g., Gaming1 / Karak Forge):**
   - **Step 1:** Informational modal (`BONUS BET` -> click `OK`).
   - **Step 2:** Card-selection board (`Pick a card in each available family...`) where **`START` remains disabled until at least one available card is picked**.
   - **Mandatory Rule:** Pick available card(s) first -> then click `START`.
4. **Wheel / Gamble / Hold & Spin / Lever-Pull Bonus:**
   - **Wheel:** Click the wheel or central `SPIN` button.
   - **Lever / Slider-Pull Bonus (e.g., Gushers Gold `ROUND: 1 / 3`):** Select an item (e.g., oil rig) if needed, then **drag the lever handle downward** (`mouse.down` -> `mouse.move` -> `mouse.up`) — a single click on the lever ball does NOT pull it — and click `REVEAL` if it appears.
   - **Gamble / Double-Up:** Prefer clicking `COLLECT` / `TAKE WIN` to return to the main QA flow.
5. **Big Win / Celebration Overlay:**
   - Win-counting overlay lasts 3–8 seconds; click the center or `SKIP` to fast-forward if needed.

---

## 4. Network & Protocol Patterns
- **HTTP REST JSON:** `/spin`, `/play`, `/action` endpoints returning JSON directly.
- **WebSocket Text JSON / Socket.IO:** `42[...]` or `5:::{...}` frames (e.g., Espresso Games). Strip the Socket.IO prefix before the first `{` or `[`.
- **WebSocket Binary + Compression + XML:** e.g., Gaming1 uses Socket.IO v0.9 `3:::Base64` frames containing a binary header + `<GameRequest>` (plain XML) or `<MasterGameResponse>` (LZF-compressed XML with nested escaped XML in `GameData`).
- **Heartbeats:** Short WebSocket frames (`length` 3–4 bytes such as `2::` / `3::`) are ping/pong heartbeats; **always ignore them** when counting spins or sampling schemas for Hermes.

---

## 5. Blocking Screen Recovery Pipeline (Priority Order)
1. **DOM Check:** Look for HTML buttons (`OK`, `Continue`, `Start`, `Close`) inside child frames.
2. **OCR Button Check:** Scan canvas text for `START`, `CONTINUE`, `COLLECT`, `BACK TO GAME`, `OK`, `SKIP`.
3. **Bonus Pick Handler:** On `PICK` / `SCORE` / `START` bonus screens, use AI Vision (if enabled) to locate clickable cards/items and any confirm button, falling back to a coordinate grid offline.
4. **AI Vision General Fallback:** Capture the full game frame and ask AI for the coordinates of any blocking button or interactive card/chest/item.

---

## 6. Auto-Learned Rules (Hermes)
- **[karak-forge]** In Gaming1 Spin Quest / Customized Bonus, pick an available card first before clicking `START` (since `START` stays disabled until a card is picked), and loop AI Vision up to 5 times when flipping multi-card packs.
- **[karak-forge]** For WebSocket-based slot games, parse `websocket_frame` payloads (including `bet`, `win`, `balance`, and `round_id`) rather than relying only on HTTP responses or DOM text, and wait for post-spin/post-background settle frames before reading bet state.
- **[gushers-gold]** After a tab is backgrounded or loses focus (e.g., `NEG-011`), bring the page to front, click a neutral edge of the game iframe to re-focus it, and wait for the canvas to settle before sending the next spin.
- **[gushers-gold]** Install the network capture hook before the game iframe loads, and treat zero captured spin requests as a capture-setup failure to rule out before blaming spin or bet coordinates.
- **[gnome-sweet-home]** When an icon-only SPIN control yields zero captured spin requests, re-derive its click coordinates from the game canvas bounding box (scaled to the iframe) and confirm the intro overlay is gone before marking the game as blocked.
- **[cream-of-the-crop]** When zero spin requests are captured, translate spin coordinates into the game iframe's local frame (add the iframe's bounding-box offset, not host-page coordinates) and retry with keyboard Space as a fallback before concluding the intro is blocking.
- **[gnome-sweet-home]** If zero spin requests are captured, re-resolve the SPIN button's position after all intro overlays have cleared (re-query the element or re-screenshot) instead of reusing coordinates recorded before the splash transitioned, and confirm one spin request is captured before running protocol edge cases such as malformed JSON.
- **[gushers-gold]** If the spin response omits the bet amount, fall back to reading the on-screen BET/STAKE HUD value after `wait_for_canvas_settled`, and block only if the HUD value is also unreadable.
- **[gnome-sweet-home]** Before asserting how the client handles a malformed or negative protocol payload, confirm the spin request was actually emitted; a TimeoutError with no outgoing request means the trigger failed, so classify it as BLOCKED rather than as a client error-handling result.
- **[cream-of-the-crop]** For negative tests that inject malformed protocol frames, a TimeoutError waiting for a spin response should be checked against the socket state and spin-button enablement, then followed by a valid spin to confirm recovery, before the test is marked BLOCKED.
- **[gushers-gold]** When the spin response lacks a readable bet field, read the bet from the HUD after `wait_for_canvas_settled` and mark the bet check BLOCKED only if both the response and HUD readings fail.
- **[gnome-sweet-home]** For negative tests that inject malformed JSON or payloads, first confirm the SPIN control is enabled and the game iframe has focus, then verify a spin request is actually emitted in the network log before waiting; if none appears before the timeout, mark the case BLOCKED (precondition not met) rather than FAILED.
- **[gushers-gold]** If two or more consecutive spins return no response, scan for a blocking overlay (autospin, paytable, or info modal close icon) and dismiss it before retrying, rather than aborting the bonus hunt or assuming the bet field is unreadable.
- **[cream-of-the-crop]** After each inline bet +/- click, re-read the HUD bet value after a settle wait and retry or re-locate the control if it has not changed, rather than assuming the click succeeded.
- **[gushers-gold]** Before running bet-adjustment or balance reconciliation flows, confirm a readable bet/balance source (spin-response bet field or configured HUD OCR `hud_regions`); if neither exists, mark the dependent BET/FIN checks BLOCKED up front instead of attempting coordinate-based clicks or inferring stake values.
- **[gushers-gold | chaotic]** Do not change the bet (any of the four bet-adjustment patterns) while reels are spinning; wait for the canvas to settle and SPIN to re-enable first, because a mid-spin bet click can leave the game unable to accept the next spin.
- **[gushers-gold | chaotic]** Before asserting HUD values (BALANCE, BET, WIN) via OCR, configure per-game hud_regions in the game profile; if they are missing, mark HUD-dependent checks as NOT_OBSERVED rather than FAIL.
- **[gushers-gold | diligent]** During bonus hunts, if spins go unresponsive, dismiss blocking overlays (autospin settings, paytable) and confirm iframe focus before counting failures, rather than stopping after a fixed number of spins.
- **[gushers-gold | perfectionist]** Before running malformed-JSON negative tests, confirm a baseline spin request is emitted and observed on the network; if no spin request fires before the timeout, mark the test BLOCKED (not FAIL) and report it as a trigger/harness issue.
- **[gushers-gold | diligent]** After a win, wait for the settle period before reading the displayed stake in any bet picker, and assert the exact target value (for example, 1.2 after a bet_minus step) rather than a strict inequality, because the display can lag the stake change.
- **[gushers-gold | chaotic]** Before injecting malformed protocol frames in a negative test, confirm the game is at a settled base_game state with an enabled SPIN button and a verified HUD; if no spin request follows and the test times out, classify it as a blocked precondition rather than a game defect.
- **[fur-balls | diligent]** Because HUD layouts differ per title, treat HUD OCR fields reported as NOT_OBSERVED (e.g., FIN-001/004/005) as a configuration gap: define hud_regions in the game profile and re-verify BALANCE/BET readings before relying on balance-based assertions.
- **[gushers-gold | perfectionist]** Balance, bet, and win checks depend on HUD OCR, which needs per-game `hud_regions` configured in the game profile; without it, FIN-series results are NOT_OBSERVED and should be reported as unverified rather than failed.
- **[cream-of-the-crop | diligent]** When injecting API faults (e.g., api-error-500, malformed-json), first check for an error dialog or retry overlay and dismiss it before triggering SPIN; if the spin request still never fires, mark the case BLOCKED rather than FAIL.
- **[gushers-gold | chaotic]** After selecting a stake in any bet modal, close the modal and wait for the HUD balance and bet readouts to settle before reconciling balance, because the stake change or deduction can post after the picker closes.
- **[crazy-faces | perfectionist]** When balance and bet are rendered on a canvas rather than in the DOM, bet and balance checks must be gated on a configured hud_regions OCR profile, and should be marked BLOCKED (not failed) until the regions are verified as readable.
- **[fur-balls | perfectionist]** Autoplay start (modal_preset) is not confirmed by the autoplay dialog closing alone; verify spins began via reel motion or a spin/round counter change, and if none appears within timeout, fall back to manual SPIN or Space presses before marking AUTO-* as BLOCKED.
- **[crazy-faces | diligent]** Autoplay stop must be verified by checking that the autoplay indicator is off and the spin count stops increasing after queued spins resolve, since spins can continue several seconds after a stop request.
- **[fur-balls | perfectionist]** If HUD OCR reports FIN-001/004/005 as NOT_OBSERVED, configure hud_regions in the game profile before running autoplay or slam-stop checks, because balance-dependent verification cannot confirm that spins occurred and autoplay or spin-response blockers may be false negatives.
- **[crazy-faces | diligent]** Bet +/- controls and bet readouts can stay unresponsive or stale until post-win animations settle, so wait for canvas settle (or extra settle frames) after a win before clicking inline bet buttons or reading bet values, and verify those button coordinates per game profile.
- **[fur-balls | diligent]** Autoplay is a separate UI pattern (`modal_preset`): open the Autoplay menu, select a spin-count preset, and confirm spins start within a timeout before marking AUTO checks blocked, since the preset may need explicit confirmation or the stake may be locked during autoplay.
- **[crazy-faces | chaotic]** For canvas-rendered slot HUDs where balance and bet text is not DOM-accessible, define per-game hud_regions in the game profile for OCR and verify the bet_plus/bet_minus coordinates before running bet or balance reconciliation checks, since these checks block without readable values.
- **[karak-forge | diligent]** Before asserting a stake change or starting autoplay, confirm the game profile's HUD OCR regions are configured and the post-win counter has settled, since a bet or balance read of None usually means the counter is unreadable or still animating, not that the +/- click failed.
- **[karak-forge | chaotic]** Before asserting bet or balance changes, confirm the HUD OCR hud_regions return numeric values; if a read returns None, mark the check BLOCKED or INCONCLUSIVE and configure the regions instead of reporting a bet FAIL.
- **[crazy-faces | perfectionist]** During autoplay or bonus hunts, if spins go unresponsive, first close any open autospin, paytable, or info overlay via its X/close control and re-check the HUD before counting the spin as a failure or stopping the hunt.
- **[karak-forge | perfectionist]** When HUD balance/bet fields are not observed (OCR inactive), configure hud_regions in the game profile, and before counting spins as unresponsive, check for a blocking autospin/paytable modal and close it or use the OCR fallback.
- **[crazy-faces | diligent]** Before marking a bonus or autoplay run as blocked, check for an open in-game overlay (autospin settings, paytable, or bonus intro) and dismiss it via its close control or OCR fallback, since consecutive unresponsive spins while a modal is open indicate a UI block rather than a game failure.
- **[karak-forge | diligent]** For inline `+/-` bet verification, read the baseline stake via HUD OCR before clicking `bet_plus`; if only a post-click value is observed, mark the bet-increase check BLOCKED rather than inferring the prior stake.
- **[karak-forge | diligent]** Before asserting any bet change, capture a numeric baseline bet from HUD OCR (hud_regions) after the post-win settle frames; if the baseline is unavailable, mark the bet check BLOCKED rather than comparing only the post-change value.
- **[karak-forge | perfectionist]** Under throttled networks (e.g., Slow-3G), send a single SPIN click and wait for a spin request/response or reel-start signal before retrying, since rapid double-clicks may be debounced or dropped and produce no visible spin.
- **[karak-forge | perfectionist]** When the game tab is backgrounded and returned to, wait for the canvas to settle and confirm the HUD balance and bet are readable before issuing a spin, since a spin fired during the hidden-tab transition can run against stale state.
- **[karak-forge | diligent]** Gate bet-change and autoplay-count checks on readable HUD numeric fields (balance, bet, spins remaining) via configured hud_regions; if OCR is inactive or fields are unreadable, classify the check as BLOCKED rather than FAIL, and re-read the bet only after the post-win settle window.
- **[karak-forge | chaotic]** When a pre-adjustment bet or balance baseline is unreadable (None), mark the bet-increase assertion BLOCKED and retry after configuring HUD OCR regions or a settle wait, rather than comparing against None and reporting FAIL.
- **[gushers-gold | perfectionist]** Autoplay may open a `modal_preset` dialog with preset spin counts and a confirm/start button; the flow must select a preset and confirm it before spins begin, and a timeout without spins should check for this unconfirmed modal before marking AUTO tests BLOCKED.
- **[fur-balls | chaotic]** Autoplay is often a modal preset picker (choose a spin count, then confirm with an explicit Start button); if spins don't begin within the timeout, verify the preset was selected and Start was clicked before marking the autoplay check blocked.
- **[crazy-faces | perfectionist]** When balance or bet HUD fields show only a currency label (e.g., 'FUN') or OCR reports NOT_OBSERVED, configure the game profile's hud_regions and re-check before logging AUTO/BET reconciliation blockers, since the numeric values may be rendered but not captured.
- **[fur-balls | perfectionist]** Autoplay controls may open a preset modal (spin-count or amount options) that must be confirmed before spins start, so if no spins occur within the timeout, check for and dismiss or confirm an open autoplay modal before treating autoplay as blocked.
- **[crazy-faces | perfectionist]** Bet-decrease checks must treat the game's minimum stake as a valid boundary: if the bet is already at minimum (e.g., 0.05), assert it stays at minimum instead of failing for not exceeding the threshold.
- **[gushers-gold | perfectionist]** Autoplay may open a modal preset (spin-count selection plus a Start/Confirm button); select a preset and confirm Start before waiting for spins, and only mark AUTO checks BLOCKED after that sequence has been attempted.
- **[crazy-faces | diligent]** When a slot's HUD is canvas-rendered and HUD OCR reports FIN-001/004/005 as NOT_OBSERVED, configure `hud_regions` for the game profile (balance, bet, win) before running autoplay or bet-reconciliation flows, since those flows otherwise block on unreadable balance and bet fields.
- **[karak-forge | perfectionist]** For canvas-rendered HUDs, configure per-game hud_regions for OCR and confirm bet/balance readback after the post-win settle window before running bet-change or autoplay checks, because unreadable fields cause BLOCKED results rather than real failures.
- **[karak-forge | perfectionist]** For canvas-rendered slots, HUD balance and bet values are not in the DOM, so configure per-game hud_regions for OCR and capture a baseline bet reading before any +/- click; if the baseline is unreadable, mark the bet-increase check blocked instead of inferring the starting value.
- **[crazy-faces | perfectionist]** When the TOTAL COINS or Balance readout shows the text 'FUN' instead of a number, the session is in play-for-fun mode, so skip balance and bet reconciliation checks or switch to a real-money session before running them.

---
- **[fur-balls | diligent]** [target:REC-001] After a reload, re-acquire the game page and iframe handles. If the reload raises TargetClosedError, reopen the game URL in a fresh page before marking recovery as failed, and re-run the startup modal dismissal sequence.
- **[gushers-gold | chaotic]** [target:AUTO-002] For rival-powered games, do not run balance reconciliation after an autoplay spin until the paired endround response (same tid/round_id) has been merged and the canvas has settled.
- **[gushers-gold | diligent]** [target:BET-002] For rival-powered bet-modal flows, after each bet_modal +/- press and bet_modal_close, wait for the paired endround response (same tid/round_id) and canvas settle before reading bet, balance, or win. If the bet is still unreadable, treat BET-* as BLOCKED rather than FAIL, and dismiss any open modal or sound prompt before the next spin.
- **[fur-balls | chaotic]** [target:NET-001] For fur-balls/pariplay, when NET-001 fails with HUD OCR inactive, extend the post-offline settle window and retry modal dismissal before classifying spin non-recovery as a game bug. Confirm recovery from the balance/spin-button state via screenshot, not from the timing probe alone.
- **[fur-balls | chaotic]** [target:FIN-004] For Pariplay (and any provider with inline bet_plus/bet_minus), if HUD diagnostics report FIN-001/004/005 as NOT_OBSERVED, classify BET-007, FIN-004, and bet/balance readback inconclusives as automation_gap until hud_regions (balance, bet, win) are configured in the game profile and OCR is confirmed active. Only then may bet-after-spin or balance mismatches be classified as game_bug. After Rapid Bet+/Spin or a spin, wait for the balance and bet counters to finish any count-up or settle before reading them.
- **[fur-balls | diligent]** [target:FIN-004] Before evaluating FIN-001/004/005, verify that the game profile defines hud_regions.balance (and bet/win where applicable) for this game and that OCR is active. If they are NOT_OBSERVED, mark the finance checks as automation_gap rather than game_bug, and calibrate hud_regions (e.g., balance rx/rw) against a base-game screenshot.
- **[crazy-faces | diligent]** [target:BET-001] For espresso-games with HUD OCR NOT_OBSERVED, a bet-increase check that still reads the minimum bet after bet_plus must first verify the bet_plus coordinates and extend the post-click settle before it is classified as a game bug. Treat unreadable bet/balance fields as a missing hud_regions configuration gap, not a game-side failure.
- **[gnome-sweet-home | chaotic]** [target:BOUNDARY-001] For rival-powered Slow-3G double-submit checks, count distinct round_id/tid pairs from spin and endround traffic before reconciling balance. Two accepted rounds from one double-click is a double-deduction candidate and must be confirmed against the balance delta before it is recorded as a game bug. Inject malformed-JSON faults only after the spin trigger is confirmed reachable, so a TimeoutError is not misread as a game failure.
- **[gushers-gold | perfectionist]** [target:UI-VISUAL-BASE-GAME-INITIAL] For rival-powered base-game visual checks, before treating a HUD/chrome similarity shortfall as a regression, confirm the logo/reel-frame overlap and symbol bleed against the design spec, and verify that no translucent ghost/hover element is present after canvas settle. If the artifacts are design-intended, re-baseline the visual-diff reference; if the score remains below threshold after settle, report as visual_regression with the specific region, not as a blocker.
- **[gushers-gold | perfectionist]** [target:UI-VISUAL-POST-SPIN-2] For rival-powered visual regression on post-spin frames, retake the capture only after reels have stopped and the canvas has settled (settle_frames=270). Reject any frame showing ghosted or doubled symbols, motion blur, or a translucent gold overlay as invalid. If the HUD/chrome similarity is still below 0.85 after settle, report visual_regression for the specific region (reel window and gold overlay, plus the bottom-left build label clipping) and do not treat it as a blocker. Confirm the overlay dismisses after settle before classifying it as a game defect.

## 7. Pending Review Rules (Quarantine)
- **[karak-forge | perfectionist]** [PENDING] Before asserting bet or balance changes, confirm the HUD numeric fields are readable (via OCR or WebSocket payloads); if they are not observed, configure per-game hud_regions in the game profile, since unreadable baseline bets block bet-increase and autoplay checks.
- **[gushers-gold | perfectionist]** [PENDING] After a network outage or tab backgrounding, treat any in-flight spin as ambiguous: reconcile its outcome via the prior round's tid/round_id (including any pending endround) and confirm the balance before issuing a new spin.
- **[crazy-faces | chaotic]** [PENDING] When HUD OCR reports FIN-001/004/005 as NOT_OBSERVED, treat unreadable balance/bet fields as a missing per-game hud_regions configuration gap to fix before running balance-dependent checks (AUTO-002, BET-003), not as a game-side blocker.
- **[karak-forge | perfectionist]** [PENDING] During bonus hunts, close any open autospin or paytable modal (autospin_close/paytable_close) before counting spins as unresponsive, and configure per-game hud_regions so WIN/BALANCE values are read by OCR when the DOM or canvas HUD is empty.
- **[gnome-sweet-home | diligent]** [PENDING] After a tab is backgrounded (visibility change), re-focus the game iframe and wait for the canvas to settle and balance to refresh before spinning, since the backgrounded game loop can leave spin state or balance out of sync.
- **[fur-balls | perfectionist]** [PENDING] [target:UI-VISUAL-POST-SPIN-2] Before evaluating UI-VISUAL-POST-SPIN-* visual diffs, confirm that a spin was registered (bet/balance/round counter changed or a spin response was observed). If no spin registered, classify the failure as an automation-state issue (stale iframe or unresolved overlay), re-run the startup modal dismissal, and do not count it as a game visual regression.
- **[karak-forge | perfectionist]** [PENDING] [target:AUTO-003] For gaming1 autoplay checks, decode Socket.IO '42[...]' frames to confirm autoplay start and per-spin results before asserting the spin count. If no autoplay start frame appears, classify as a possible demo-lobby autoplay disable rather than a timing failure. Configure hud_regions so spin count and bet can be read via OCR.
- **[gushers-gold | chaotic]** [PENDING] [target:FIN-012] For rival-powered games, merge the spin and endround responses that share tid/round_id, and wait for canvas settle, before running FIN-012 balance reconciliation. Do not read balance from a spin response alone.
- **[karak-forge | perfectionist]** [PENDING] For gaming1 demo lobbies, if AUTO-003 fails with autoplay unavailable, treat it as an automation/timing gap: raise timing.settle_frames before retrying, and do not classify it as a game bug. Configure hud_regions in the karak-forge profile so FIN-001/004/005 can be observed before trusting HUD assertions.
- **[karak-forge | diligent]** [PENDING] [target:BET-002] On gaming1, after each bet_plus/bet_minus click, wait for the settle window and confirm the bet change from the WS bet field before asserting. Verify the bet_plus/bet_minus coordinates against base-game-ready.png when BET checks are blocked or unchanged. If a balance delta equals exactly one bet amount, search WS traffic for duplicate bet requests before classifying the failure as a game bug.
- **[crazy-faces | diligent]** [PENDING] [target:BET-003] For espresso-games with HUD OCR NOT_OBSERVED, configure hud_regions for the crazy-faces profile before evaluating BET-003 and AUTO-002. Until then, report them as BLOCKED/automation_gap, not FAIL. Before classifying any BET-001 bet-increase mismatch as a game bug, re-verify bet_plus coordinates and extend the post-click settle, since BET-001 is flaky.
- **[karak-forge | perfectionist]** [PENDING] For karak-forge (gaming1), configure hud_regions in the game profile so HUD OCR activates and FIN-001/004/005 can be observed during perfectionist visual audits. Until then, rely on screenshot-based HUD inspection (base-game-ready.png, normal-spin-*-settled.png) and do not treat NOT_OBSERVED HUD findings as passes.
