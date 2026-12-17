# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-17T02:16:58.088745+00:00`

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
| gushers-gold | `rival-powered` | `20261216T144653701375Z-diligent` | `BLOCKED — DO NOT RELEASE` | 22 / 1 / 1 | `MODERATE` |
| gnome-sweet-home | `rival-powered` | `20261216T151918099021Z-diligent` | `BLOCKED — DO NOT RELEASE` | 25 / 1 / 6 | `WARNING / LEAK RISK` |
| cream-of-the-crop | `rival-powered` | `20261216T152625968265Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 16 / 5 / 6 | `WARNING / LEAK RISK` |
| karak-forge | `gaming1` | `20261216T150516524103Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 47 / 0 / 27 | `MODERATE` |
| crazy-faces | `espresso-games` | `20261216T145602609714Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 17 / 0 / 6 | `HEALTHY` |
| fur-balls | `pariplay` | `20261216T143852524831Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 23 / 0 / 1 | `MODERATE` |
