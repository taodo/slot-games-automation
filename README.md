# Slot Games Automation & Multi-Persona AI QA Platform

End-to-end automated QA framework for **HTML5 / Canvas / WebGL slot games** across multiple game providers, combining **Playwright**, **passive HTTP/WebSocket protocol capture**, **WinRT OCR**, **visual regression**, **deterministic payout/financial oracles**, **Multi-Persona AI QA**, and **Hermes self-healing** with **Slack CI alerting**.

---

## Architecture Overview

```mermaid
flowchart LR
    A[Playwright Runner<br/>Multi-Persona & Replay] --> B[Passive Network & WS Capture<br/>HTTP / Socket.IO / XML / LZF]
    A --> C[Canvas & HUD Oracles<br/>WinRT OCR + Visual Diff + AI Vision]
    B --> D[Protocol Normalizer &<br/>Financial / Math Oracles FIN-001..012]
    C --> D
    D --> E[Hermes Self-Healing<br/>Profiles + SLOT_GAME_FLOW_RULES.md]
    D --> F[Observability & CI<br/>Showcase HTML + Flakiness + 30s Video + HAR]
    F --> G[Slack Bot & Thread Evidence]
```

### Key Engineering Highlights
- **Multi-Persona QA Agent (`perfectionist`, `diligent`, `chaotic`):** Evaluates every game from three distinct user perspectives — UI/UX & multi-viewport integrity, math/gameplay/autoplay coverage, and adversarial edge cases (mid-spin bet spam, F5 reload recovery `REC-001`, 3s offline outage `NET-001`, slow-3G double-submit `BOUNDARY-001`, WebSocket fault injection `NEG-005`/`NEG-010`).
- **Deterministic Replay (`action_trace.json`):** Every executed step is traced so any bug discovered by `chaotic` or `diligent` can be replayed deterministically via `--replay`.
- **Financial & Payout Math Oracles (`FIN-001..012`):** Reconciles UI OCR balance/bet/win against normalized server/WebSocket payloads and evaluates paytable/ways payout matrices. Zero-false-positive separation between true `FAIL` bugs and `BLOCKED` environment/RNG gates.
- **Provider Protocol Templates (Zero-Hardcode):** Shared provider defaults under `profiles/providers/` (`rival-powered`, `pariplay`, `gaming1`, `espresso-games`) with per-game overrides in `profiles/*.json`.
- **AI Cost & Hang Guardrails:** Bounded AI Vision fallback & onboarding with a per-persona circuit breaker (`AI_MAX_CALLS_PER_RUN=40`, `~$0.10–$0.20` per full 6-game multi-persona run on Claude Haiku) and `2700s` per-game CI timeout.
- **Fail-Only Diagnostics & Slack Threading:** Automatically trims `fail_*.webm` clips (`±15s` around failures), slims `failure_network.har` for Slack thread upload, tracks historical flakiness trends (`memory/run_history.jsonl`), and publishes `evidence/reports/showcase_report.html`.

---

## Prerequisites & Fresh Machine Setup

1. **Clone or pull `main`:**
   ```powershell
   git clone https://github.com/taodo/slot-games-automation.git
   cd slot-games-automation
   # or: git pull origin main
   ```
2. **Install Python dependencies & Chromium (Python 3.12+ recommended):**
   ```powershell
   pip install playwright pillow
   python -m playwright install chromium
   # Optional (Windows 11 native WinRT OCR):
   pip install winsdk
   ```
3. **Configure environment variables (`.env`):**
   Copy `.env.example` to `.env` and fill in your API key / Slack credentials (only needed for `--API-key YES` and Slack notifications).
4. **Verify installation & run a single-game multi-persona smoke check:**
   ```powershell
   python -m unittest discover -s tests -v
   python scripts/run_full_suite.py --game crazy-faces --persona all --threads 3 --API-key YES
   ```

---

## Quick Start (3-Minute Demo)

### 1. Run Offline Unit, Math, Financial & Protocol Tests (`< 1s`)
```powershell
python -m unittest discover -s tests -v
```
Covers deterministic payout evaluation, financial reconciliation, WebSocket/LZF/XML decoding, visual regression masking, deterministic replay, Slack alert formatting, and AI call budget circuit-breaking.

### 2. List Registered Games
```powershell
python scripts/run_auto_demo.py --list-games
```

### 3. Run a Single Game with Multi-Persona AI QA
```powershell
python scripts/run_full_suite.py --game fur-balls --persona all --threads 3 --API-key YES
```

### 4. Deterministic Replay of a Recorded Bug Trace
```powershell
python scripts/run_auto_demo.py --game fur-balls --replay evidence/network/auto-runs/fur-balls/<RUN_ID>/action_trace.json
```

### 5. Generate Showcase Dashboard & Dispatch Slack Report
```powershell
python scripts/generate_report.py
python scripts/notify_qa_alerts.py --always
```
Outputs the interactive multi-game dashboard at `evidence/reports/showcase_report.html` and per-game persona comparison matrices at `evidence/reports/persona_run_report_<game>.html`.

---

## Full Suite & CI Commands (`run_full_suite.py`)

Pipeline: **Unit Tests -> Live All-Features QA -> Hermes Learn & Improve -> Showcase Report -> Slack Alert**.

- **All registered games concurrently (`--all-games`, `--threads 3`):**
  ```powershell
  python scripts/run_full_suite.py --all-games --persona all --threads 3 --API-key YES
  ```
- **Filter by provider (`--game-provider`):**
  ```powershell
  python scripts/run_full_suite.py --game-provider rival-powered --persona all --threads 3 --API-key YES
  ```
- **Deterministic mode without AI (`--API-key NO`):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls --API-key NO
  ```
- **Specify OpenAI or Anthropic model:**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider anthropic
  python scripts/run_full_suite.py --game karak-forge --API-key YES --ai-provider openai --ai-model gpt-6.1-terra
  ```
- **Offline Hermes analysis + report regeneration (no browser):**
  ```powershell
  python scripts/run_full_suite.py --game karak-forge --skip-live --API-key YES --ai-provider anthropic
  ```
- **Headless Chromium (`--headless`):**
  ```powershell
  python scripts/run_full_suite.py --game fur-balls --headless
  ```
  > Note: Some demo host sites block default headless Chromium; omit `--headless` for live runs on those hosts.

---

## Advanced `run_auto_demo.py` Commands

- **Zero-touch run against any new demo URL:**
  ```powershell
  python scripts/run_auto_demo.py --url "<GAME_DEMO_URL>" --suite all --API-key YES
  ```
- **Run a specific suite (`smoke`, `core`, `bet`, `autospin`, `viewports`, `negative`, `full`, `all`):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --suite smoke
  python scripts/run_auto_demo.py --game fur-balls --suite full --API-key NO
  ```
- **Update visual regression baselines (`--update-baselines`):**
  ```powershell
  python scripts/run_auto_demo.py --game karak-forge --persona perfectionist --update-baselines
  ```
- **Manual coordinate calibration (non-AI mode):**
  ```powershell
  python scripts/run_auto_demo.py --game fur-balls --calibrate
  ```

---

## Configuration (`.env`)

Copy `.env.example` to `.env` (gitignored) to configure optional AI and Slack integrations:

```ini
ANTHROPIC_API_KEY=sk-ant-...
# OPENAI_API_KEY=sk-...
AI_MAX_CALLS_PER_RUN=40

SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C...
# QA_ALERT_WEBHOOK_URL=https://hooks.slack.com/services/...
```

---

## Related Documentation
- [TEST_CASES.md](TEST_CASES.md) — Complete human-readable catalog of all POM test suites (`suites/`), test case IDs, persona ownership, and financial assertions (`FIN-001..012`).
- [SLOT_GAME_FLOW_RULES.md](SLOT_GAME_FLOW_RULES.md) — HTML5 slot UI, bonus mode, network protocol rules, and Hermes auto-learned rules.
- [docs/case-study/QA_REPORT.md](docs/case-study/QA_REPORT.md) — Initial exploratory QA case study (Sakura Neko) that seeded the framework.
- [docs/case-study/API_NETWORK_REPORT.md](docs/case-study/API_NETWORK_REPORT.md) — Initial passive API & payout reconciliation case study.
- [evidence/README.md](evidence/README.md) — Evidence directory index and interpretation guide.
