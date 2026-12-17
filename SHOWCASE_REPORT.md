# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-17T07:46:48.030546+00:00`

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
| karak-forge | `gaming1` | `20261217T044514863950Z-diligent` | `BLOCKED — DO NOT RELEASE` | 21 / 4 / 8 | `WARNING / LEAK RISK` |
| gnome-sweet-home | `rival-powered` | `20261217T050350044509Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 16 / 0 / 4 | `WARNING / LEAK RISK` |
| cream-of-the-crop | `rival-powered` | `20261217T051144966168Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 16 / 0 / 4 | `HEALTHY` |
| crazy-faces | `espresso-games` | `20261217T043239104084Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 14 / 0 / 6 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261217T042619162608Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 15 / 0 / 1 | `HEALTHY` |
| fur-balls | `pariplay` | `20261217T041227481093Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 21 / 0 / 1 | `MODERATE` |
