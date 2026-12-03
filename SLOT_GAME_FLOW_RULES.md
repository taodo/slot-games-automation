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
- **Bet Adjustment (`+` / `-`):** Some games use `+`/`-` buttons while others open a stake-selection panel. If `+`/`-` clicks do not change the bet, inspect the stake panel.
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
4. **Wheel / Gamble / Hold & Spin:**
   - **Wheel:** Click the wheel or central `SPIN` button.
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
