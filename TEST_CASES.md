# Slot QA Test Cases Catalog

Human-readable overview of every automated test suite, test case ID, persona ownership, and pass/fail criteria in this framework.

---

## Architecture at a Glance (Page Object Model)

- **Page Object (`pages/slot_game_page.py`):** Handles browser/iframe control, canvas clicks, WinRT OCR HUD reads, AI Vision fallback, and passive HTTP/WebSocket capture.
- **Test Suites (`suites/`):** Domain-grouped test functions operating on `SlotGamePage`:
  - `suites/gameplay_suite.py`
  - `suites/bet_suite.py`
  - `suites/autoplay_suite.py`
  - `suites/ui_visual_suite.py`
  - `suites/recovery_suite.py`
- **Financial & Math Oracles (`scripts/slot_validation.py`):** Automatically reconciles every spin's API/WS ledger and UI OCR values (`FIN-001..FIN-012`).
- **Personas (`personas/personas_config.json` + `personas/souls/*.md`):** Assigns specialized subsets to **The Perfectionist** (UI/Visual), **The Diligent Tester** (Bet/Autoplay/Bonus/Math), and **The Chaotic User** (Stress/Recovery/Fault Injection).

---

## 1. Gameplay & Core Spin (`suites/gameplay_suite.py`)

| Function | Test ID | Mode | Default Persona(s) | What Is Verified |
|---|---|---|---|---|
| `start_demo` | `SLOT-001` | LIVE | All | Loads demo URL, enters game iframe, clears intro/sound modals, confirms base game is ready. |
| `test_normal_spin` | `normal-spin-1`, `normal-spin-2` | LIVE | All | Triggers a single spin, waits for API/WS settlement & reel settle, confirms 1 logical round. |
| `test_normal_spin(..., click_count=2)` | `rapid-double-click` | LIVE | `chaotic` | Double-clicks Spin rapidly and verifies client/server rejects duplicate spin submission. |
| `test_slam_stop` | `UX-001` | LIVE | `chaotic` | Presses Spin/Spacebar mid-spin to slam-stop reels; verifies exactly 1 spin is charged with no soft-lock. |
| `test_bonus_hunt` | `BONUS-TRIGGER` | LIVE | `diligent` | Runs bounded spins (default max 20) to observe natural Free Spins/Bonus trigger and clean settlement. |

---

## 2. Bet Controls (`suites/bet_suite.py`)

| Function | Test ID | Mode | Default Persona(s) | What Is Verified |
|---|---|---|---|---|
| `test_bet_adjustments` | `BET-001` | LIVE | `diligent` | Increases stake (`Bet+` or Bet Modal) and confirms spin stake increases as expected. |
| `test_bet_adjustments` | `BET-002` | LIVE | `diligent` | Decreases stake (`Bet-` or Bet Modal) and confirms spin stake drops back as expected. |
| `test_bet_adjustments` | `BET-003` | LIVE | `diligent` | Verifies `balance_after == balance_before - new_bet + win` immediately after bet changes. |
| `test_bet_adjustments` | `BET-004` | LIVE | `diligent` | Pushes stake to Min Bet floor; confirms clamp at `min_bet > 0` (no zero/negative stake). |
| `test_bet_adjustments` | `BET-005` | LIVE | `diligent` | Pushes stake to Max Bet ceiling; confirms clamp at `max_bet` without overflow or negative balance. |
| `test_bet_adjustments` | `BET-006` | LIVE | `diligent` | Executes consecutive spins without touching bet controls and verifies stake persists. |
| `test_bet_adjustments` | `BET-007` | LIVE | `diligent` | Clicks `Bet+` and immediately spins to verify no race condition corrupts charged stake. |
| `test_mid_spin_bet_change` | `CHAOS-MID-SPIN-BET` | LIVE | `chaotic` | Attempts bet adjustment while reels are spinning; confirms no soft-lock or balance drift. |

---

## 3. Autoplay Lifecycle (`suites/autoplay_suite.py`)

| Function | Test ID | Mode | Default Persona(s) | What Is Verified |
|---|---|---|---|---|
| `test_autoplay_lifecycle` | `AUTO-001` | LIVE | `diligent` | Starts Autoplay, lets 3 spins run, clicks Stop, and confirms no runaway spins fire. |
| `test_autoplay_lifecycle` | `AUTO-002` | LIVE | `diligent` | Reconciles balance math for every losing and winning spin during Autoplay. |
| `test_autoplay_lifecycle` | `AUTO-003` | LIVE | `diligent` | Runs a bounded spin-count preset (when supported) and verifies exact spin count auto-stop. |
| `test_autoplay_lifecycle` | `AUTO-004` | MOCKED | `diligent` | Injects an insufficient-balance response mid-autoplay and confirms immediate halt. |
| `test_autoplay_lifecycle` | `AUTO-005` | LIVE | `diligent` | Confirms any bonus/free-spin feature triggered during Autoplay settles without soft-lock. |
| `test_autoplay_lifecycle` | `AUTO-006` | LIVE | `diligent` | Verifies bet amount stays locked and unchanged throughout the Autoplay session. |

---

## 4. UI, Settings, Paytable & Visual Integrity (`suites/ui_visual_suite.py`)

| Function | Test ID | Mode | Default Persona(s) | What Is Verified |
|---|---|---|---|---|
| `test_settings_and_menu` | `SET-001` | LIVE | `perfectionist` | Toggles Sound/Audio mute in Settings with zero console/WebAudio errors. |
| `test_settings_and_menu` | `SET-002` | LIVE | `perfectionist` | Locates and toggles Quick Spin / Turbo mode inside Settings (when available). |
| `test_settings_and_menu` | `SET-003` | LIVE | `perfectionist` | Closes Settings/Menu modal and confirms base game remains responsive. |
| `test_settings_and_menu` | `SET-004` | LIVE | `perfectionist` | Opens Game History tab and checks recent round entries render. |
| `test_settings_and_menu` | `SET-005` | LIVE | `perfectionist` | Opens Help/Rules and verifies RTP, payline, and malfunction disclosure text. |
| `test_dynamic_paytable_scaling` | `PAY-001` | LIVE | `perfectionist`, `diligent` | Compares Paytable payouts before and after a bet increase to confirm scaling. |
| `test_paytable_capture` | `RULES-PAYTABLE` | LIVE | `perfectionist` | Captures Paytable & Help modal screenshots for layout/text inspection. |
| `test_viewport_responsiveness` | `UI-VIEWPORT-*` | LIVE | `perfectionist` | Audits Desktop (`1920x1080`), Laptop (`1366x768`), Mobile Portrait, and Mobile Landscape for overflow/clipping. |
| `test_visual_hud_audit` | `UI-VISUAL-*` | LIVE | `perfectionist` | Checks canvas bounds, visual diff against baseline (`baselines/`), and AI Vision HUD alignment/overlap checks. |

---

## 5. Recovery & Fault Injection (`suites/recovery_suite.py`)

| Function | Test ID | Mode | Default Persona(s) | What Is Verified |
|---|---|---|---|---|
| `test_tab_background_recovery` | `NEG-011` | LIVE | `chaotic` | Switches to a background tab for 2s, returns focus, and confirms game resumes and spins cleanly. |
| `test_offline_reconnect` | `NET-001` | LIVE | `chaotic` | Drops network connectivity for 3s, reconnects, and confirms recovery on subsequent spin. |
| `test_slow_network_double_submit` | `BOUNDARY-001` | LIVE | `chaotic` | Throttles network to Slow-3G and rapidly double-clicks Spin; verifies at most 1 logical round is charged. |
| `test_reload_recovery` | `REC-001` | LIVE | `chaotic` | Forces mid-round F5 page reload, verifies iframe restores and balance/spins remain healthy. |
| `test_mocked_negative_faults` | `NEG-005`, `NEG-010` | MOCKED | `chaotic` | Injects HTTP 500 and malformed JSON/WS responses; verifies client does not freeze or corrupt balance. |
| `test_buy_feature_recovery` | `BUY-FEATURE` | LIVE | `diligent` | Exercises Buy Bonus flow & disconnect recovery (when supported by the game profile). |

---

## 6. Financial Integrity Assertions (`scripts/slot_validation.py`)

Evaluated automatically at the end of **every** run across all personas from captured HTTP/WebSocket traffic and OCR HUD readings:

| Test ID | Title | Pass Condition |
|---|---|---|
| `FIN-001` | UI Bet vs. Requested Bet | HUD displayed bet equals API requested bet. |
| `FIN-002` | Losing Round Reconciliation | Every losing round satisfies `balance_after == balance_before - bet_deducted` (`diff = 0.00`). |
| `FIN-003` | Winning Round Reconciliation | Every winning round satisfies `balance_after == balance_before - bet_deducted + win_credited` (`diff = 0.00`). |
| `FIN-004` | Settled UI Balance vs. API Balance | Settled HUD balance (OCR) matches API `balance_after`. |
| `FIN-005` | Settled UI Win vs. API Win | Settled HUD win (OCR) matches API `win_credited`. |
| `FIN-006` | Round & Transaction ID Consistency | Every spin has valid, unique `round_id` / `tx_id` (unless demo constant alias is configured). |
| `FIN-007` | Currency Consistency | Currency code stays consistent across all rounds in the session. |
| `FIN-008` | Monetary Precision & Rounding | All monetary fields match currency decimal precision with zero floating-point drift. |
| `FIN-009` | Cumulative Session Reconciliation | `opening_balance - total_bet + total_win == closing_balance`. |
| `FIN-010` | No Duplicate Bet Deduction | No duplicate deduction requests or balance mismatch across rounds. |
| `FIN-011` | No Duplicate Payout | No duplicate win credits or payout mismatch across rounds. |
| `FIN-012` | Rapid Double-Click Idempotency | Rapid double-click settles at most 1 logical round with accurate balance math. |

---

## How to Enable, Disable, or Run Specific Cases

- **Enable/disable actions per persona (no Python needed):** Edit `default_actions` in [`personas/personas_config.json`](personas/personas_config.json).
- **Run a single suite (standard mode):**
  ```powershell
  python scripts/run_auto_demo.py --game gushers-gold --suite bet --API-key NO
  # Available --suite values: smoke, core, bet, autospin, viewports, negative, full, all
  ```
- **Run full multi-persona suite for 1 game or all games:**
  ```powershell
  python scripts/run_full_suite.py --game gushers-gold --persona all --threads 3 --API-key YES
  python scripts/run_full_suite.py --all-games --persona all --threads 3 --API-key YES
  ```
