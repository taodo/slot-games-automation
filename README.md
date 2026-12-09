# Slot Games Automation

Automated QA framework for HTML5 / Canvas / WebGL slot games (Playwright + Passive Network Capture + WinRT OCR + AI Vision + Hermes Self-Improvement).

---

## 1. List Registered Games
List all `game_id` entries configured in `profiles/games_config.json`:
```powershell
python scripts/run_auto_demo.py --list-games
```

---

## 2. Run Unit & Regression Tests (Offline)
Run the full offline test suite covering payout math, financial integrity assertions, OCR button detection, WebSocket/LZF/XML decoding, recovery checks, performance monitoring, and Hermes learning:
```powershell
python -m unittest discover -s tests -v
```

---

## 3. Run the Full QA Suite (`run_full_suite.py`)
End-to-end pipeline: Unit Tests -> Live All-Features QA -> Hermes Learn & Improve -> Showcase Report Generation.

- **Standard mode (no AI, `--API-key NO`):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls
  ```
- **AI-assisted mode (zero-touch onboarding for new games, AI Vision fallback on unfamiliar modals/bonuses, and Hermes auto-updating profiles & `SLOT_GAME_FLOW_RULES.md`):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider anthropic
  ```
  Or with OpenAI:
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider openai --ai-model gpt-6.1-terra
  ```
- **Multi-run loop for continuous Hermes learning (`--runs` / `--run`):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider anthropic --run=10
  ```
- **Offline mode (unit tests + Hermes analysis on the latest run + report generation, no browser):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --skip-live --API-key YES --ai-provider anthropic
  ```
- **Headless Chromium (`--headless`):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls --headless
  ```
  > Note: Some host sites (such as `gambl.com`) block default headless Chromium and do not render `Play for free`; omit `--headless` for live runs on those hosts.
- **Multi-Persona QA Agent (`--persona`):**
  Run a specific QA persona (`perfectionist`, `diligent`, `chaotic`) or all three sequentially with cross-persona synthesis (`persona_summary.json`) and reproducible `action_trace.json`:
  ```powershell
  python scripts/run_full_suite.py --game gushers-gold --persona chaotic --API-key YES
  python scripts/run_full_suite.py --game gushers-gold --persona all --API-key YES
  ```
- **Concurrent provider/batch execution (`--threads`):**
  ```powershell
  python scripts/run_full_suite.py --game-provider rival-powered --threads 3 --API-key YES
  ```

---

## 4. Advanced `run_auto_demo.py` Commands
- **Run against any new demo URL (auto-creates a generic profile if not registered):**
  ```powershell
  python scripts/run_auto_demo.py --url "https://www.gambl.com/games/gaming1/karak-forge" --suite all --API-key YES --ai-provider anthropic
  ```
- **Run a specific test suite (`smoke`, `core`, `bet`, `autospin`, `viewports`, `negative`, `full`, `all`):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --suite smoke
  python scripts/run_auto_demo.py --game fur-balls --suite full --API-key NO
  ```
- **Manual coordinate calibration (when running without AI):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --calibrate
  ```
- **Re-analyze an existing run directory offline:**
  ```powershell
  python scripts/run_auto_demo.py --game karak-forge --offline-analyze evidence/network/auto-runs/karak-forge/<RUN_ID> --API-key YES --ai-provider anthropic
  ```

---

## 5. Regenerate Showcase Report
```powershell
python scripts/generate_report.py
```

---

## Related Documentation
- [SLOT_GAME_FLOW_RULES.md](SLOT_GAME_FLOW_RULES.md) — HTML5 slot UI, bonus mode, network protocol rules, and Hermes auto-learned rules.
- [QA_REPORT.md](QA_REPORT.md) — Consolidated QA report.
- [evidence/README.md](evidence/README.md) — Evidence directory index and interpretation guide.
