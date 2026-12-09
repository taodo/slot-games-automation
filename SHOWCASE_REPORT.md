# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-09T09:26:16.427868+00:00`

## 1. Execution Summary

| Scope | Mode | Status | Summary |
|---|---|---|---|
| Fur Balls baseline (`20261202T022322859503Z`) | `LIVE` | `PASS` (L1) / `BLOCKED` (L2 numeric/L3 math) | 1 `loadgame`, 3 `PlaceBet` spins (`normal-spin-1`, `normal-spin-2`, `rapid-double-click`), UI balance `$2,000.00 -> $1,998.50` observed in screenshots. |
| Sakura Neko passive API captures | `LIVE` | `PASS` | 21 spin responses, 33 tumble states, 0 discrepancies (`validate_passive_rounds.py`). |
| Deterministic framework & math unit tests | `SYNTHETIC` | `PASS` | `python -m unittest discover -s tests -v` (exit code 0). |
| Recovery & Edge-Case Suite (`REC-001`, `NET-001`, `BOUNDARY-001`, `NEG-004..011`) | `LIVE` / `MOCKED` | `PASS` (unit/mock) | Mid-round F5 reload, 3s offline/reconnect, Slow-3G rapid double-submit idempotency, and tab backgrounding checks implemented. |

## 2. Executive QA & Performance Dashboard
- `evidence/reports/showcase_report.html` renders the self-contained executive dashboard with interactive filters (`FAIL`, `BLOCKED`, `PERFORMANCE`, `PASS`) and plain-English diagnostics.

## 3. Latest Auto-Run Results by Game

| Game | Provider | Latest Run | Readiness | Pass / Fail / Blocked | Perf Health |
|---|---|---|---|---|---|
| karak-forge | `gaming1` | `20261209T091635246967Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 42 / 2 / 14 | `MODERATE` |
| fur-balls | `pariplay` | `20261209T091021672703Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 39 / 0 / 2 | `WARNING / LEAK RISK` |
| crazy-faces | `espresso-games` | `20261209T090527885984Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 18 / 0 / 16 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261209T051756528956Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 29 / 7 / 6 | `MODERATE` |
| gnome-sweet-home | `rival-powered` | `20261209T051500906029Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 31 / 0 / 8 | `MODERATE` |
| cream-of-the-crop | `rival-powered` | `20261209T051256626923Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 29 / 2 / 7 | `MODERATE` |
