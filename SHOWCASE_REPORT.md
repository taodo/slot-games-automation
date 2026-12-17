# Multi-Game Slot Automation & Financial Validation — Showcase Report

Generated: `2026-12-17T10:58:01.980172+00:00`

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
| cream-of-the-crop | `rival-powered` | `20261217T105159701543Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 12 / 0 / 1 | `MODERATE` |
| gnome-sweet-home | `rival-powered` | `20261217T104605732154Z-chaotic` | `CONDITIONAL — REVIEW BLOCKERS` | 18 / 0 / 4 | `MODERATE` |
| karak-forge | `gaming1` | `20261217T102906103304Z-chaotic` | `BLOCKED — DO NOT RELEASE` | 17 / 6 / 1 | `WARNING / LEAK RISK` |
| crazy-faces | `espresso-games` | `20261217T101623622015Z-diligent` | `BLOCKED — DO NOT RELEASE` | 14 / 1 / 6 | `MODERATE` |
| gushers-gold | `rival-powered` | `20261217T100825975326Z-diligent` | `BLOCKED — DO NOT RELEASE` | 17 / 2 / 1 | `MODERATE` |
| fur-balls | `pariplay` | `20261217T094920890559Z-diligent` | `CONDITIONAL — REVIEW BLOCKERS` | 28 / 0 / 2 | `MODERATE` |
