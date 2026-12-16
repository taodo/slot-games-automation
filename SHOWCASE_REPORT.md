# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-15T08:55:29.615488+00:00`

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
| cream-of-the-crop | `rival-powered` | `20261215T083641627360Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 39 / 4 / 3 | `WARNING / LEAK RISK` |
| gnome-sweet-home | `rival-powered` | `20261215T081805741837Z-diligent` | `BLOCKED — DO NOT RELEASE` | 36 / 3 / 19 | `MODERATE` |
| karak-forge | `gaming1` | `20261215T075122723070Z-diligent` | `BLOCKED — DO NOT RELEASE` | 41 / 2 / 15 | `MODERATE` |
| crazy-faces | `espresso-games` | `20261215T073348145459Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 31 / 0 / 6 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261215T073157744765Z-perfectionist` | `INCOMPLETE — NEEDS TRIAGE` | 0 / 0 / 12 | `N/A` |
| fur-balls | `pariplay` | `20261215T072915447058Z-diligent` | `INCOMPLETE — NEEDS TRIAGE` | 0 / 0 / 12 | `N/A` |
