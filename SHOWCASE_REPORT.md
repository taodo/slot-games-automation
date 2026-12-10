# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-10T09:50:45.493847+00:00`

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
| cream-of-the-crop | `rival-powered` | `20261210T085444442266Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 27 / 2 / 9 | `MODERATE` |
| gnome-sweet-home | `rival-powered` | `20261210T083850358112Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 27 / 2 / 8 | `MODERATE` |
| karak-forge | `gaming1` | `20261210T083028445853Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 6 / 4 / 36 | `MODERATE` |
| fur-balls | `pariplay` | `20261210T081855363746Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 29 / 1 / 8 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261210T014545472361Z-perfectionist` | `CONDITIONAL — REVIEW BLOCKERS` | 28 / 0 / 5 | `MODERATE` |
| sakura-neko | `naga-games` | `20261210T002307309034Z-perfectionist` | `INCOMPLETE — NEEDS TRIAGE` | 0 / 0 / 12 | `HEALTHY` |
| crazy-faces | `espresso-games` | `20261209T090527885984Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 18 / 0 / 16 | `MODERATE` |
