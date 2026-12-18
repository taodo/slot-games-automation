# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-18T05:54:28.922727+00:00`

## 1. Execution Summary

| Scope | Mode | Status | Summary |
|---|---|---|---|
| Deterministic framework & math unit tests | `SYNTHETIC` | `PASS` | `python -m unittest discover -s tests -v` (exit code 0). |
| Recovery & Edge-Case Suite (`REC-001`, `NET-001`, `BOUNDARY-001`, `NEG-004..011`) | `LIVE` / `MOCKED` | `PASS` (unit/mock) | Mid-round F5 reload, 3s offline/reconnect, Slow-3G rapid double-submit idempotency, and tab backgrounding checks implemented. |

## 2. Executive QA & Performance Dashboard
- `evidence/reports/showcase_report.html` renders the self-contained executive dashboard with interactive filters (`FAIL`, `BLOCKED`, `PERFORMANCE`, `PASS`) and plain-English diagnostics.

## 3. Latest Auto-Run Results by Game

| Game | Provider | Latest Run | Readiness | Pass / Fail / Blocked | Perf Health |
|---|---|---|---|---|---|
| cream-of-the-crop | `rival-powered` | `20261218T054724460843Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 13 / 0 / 1 | `MODERATE` |
| gnome-sweet-home | `rival-powered` | `20261218T053742131841Z-diligent` | `BLOCKED — DO NOT RELEASE` | 13 / 1 / 1 | `WARNING / LEAK RISK` |
| karak-forge | `gaming1` | `20261218T052904791870Z-diligent` | `BLOCKED — DO NOT RELEASE` | 4 / 5 / 23 | `HEALTHY` |
| crazy-faces | `espresso-games` | `20261218T051627442175Z-diligent` | `BLOCKED — DO NOT RELEASE` | 13 / 2 / 6 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261218T050856002009Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 18 / 0 / 2 | `MODERATE` |
| fur-balls | `pariplay` | `20261218T050003639685Z-chaotic` | `READY FOR RELEASE` | 19 / 0 / 0 | `WARNING / LEAK RISK` |
