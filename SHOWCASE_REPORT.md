# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-11T22:00:33.922161+00:00`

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
| gnome-sweet-home | `rival-powered` | `20261211T214123774960Z-diligent` | `BLOCKED — DO NOT RELEASE` | 28 / 8 / 6 | `MODERATE` |
| cream-of-the-crop | `rival-powered` | `20261211T214306092935Z-diligent` | `BLOCKED — DO NOT RELEASE` | 31 / 3 / 4 | `WARNING / LEAK RISK` |
| karak-forge | `gaming1` | `20261211T213848917731Z-diligent` | `BLOCKED — DO NOT RELEASE` | 35 / 2 / 14 | `WARNING / LEAK RISK` |
| crazy-faces | `espresso-games` | `20261211T211718342102Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 33 / 0 / 6 | `MODERATE` |
| fur-balls | `pariplay` | `20261211T211109047262Z-diligent` | `BLOCKED — DO NOT RELEASE` | 40 / 1 / 4 | `WARNING / LEAK RISK` |
| gushers-gold | `rival-powered` | `20261211T210032860647Z-perfectionist` | `BLOCKED — DO NOT RELEASE` | 37 / 3 / 19 | `WARNING / LEAK RISK` |
