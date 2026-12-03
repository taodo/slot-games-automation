# Rerun the Sakura Neko passive network checks

Run from the repository root with Python, Playwright and its Chromium browser installed. Use a terminal alongside the headed browser.

```powershell
python scripts/run_passive_demo.py
python scripts/run_passive_demo.py --recovery
```

The first command opens the free demo, captures normal spin and rapid double-click traffic, and collects the requests generated when you open Game History. The second also buys a feature with demo credits and goes offline for two seconds during free spins. Each invocation starts a fresh browser context.

The game renders its controls on a canvas. The script opens the page and fullscreen overlay with Playwright and uses coordinates from the original 1920×1080 run for Spin, Buy Feature and the disconnect dialog. Follow the terminal prompts to verify each screen before those actions. Start and Game History are operator actions. Wait for cascades and any naturally triggered bonus to finish before confirming a settled state. Type `q` if the layout differs or the requested screen is unavailable. The number of free spins and payout amounts depend on the live game.

Each run creates a new folder under `evidence/network/reusable-runs/`. `traffic.jsonl` contains sanitized HTTP and WebSocket records. `summary.json` contains the spin counts, duplicate paid request check, per-round reconciliation against the captured 0.40 paytable and, when requested, the recovery checkpoint. Screenshots record the game views, excluding the History screen with its visible transaction identifiers. Compare the screenshots with the summary when verifying settled UI values. Exact matching of UI History IDs still requires an operator check.

For recovery, the script compares the observed pre- and post-reload `playerToken` and `nativeId` in memory. The summary saves `same`, `changed`, or `unavailable` for each. If the offline window does not catch a spin request, the attempt is inconclusive. Balance differences are relative to the last acknowledged spin. Settlement of a request with no response remains unknown.

If the game shows “Network disconnected!” at launch, check `summary.json` for `demo startup blocked` and the failing endpoint. For example, the December 2 capture recorded HTTP 502 from the demo token endpoint before authorization or any spin. The runner captures the startup error and exits with code 1. The intentional offline test only runs with `--recovery`, after the demo is ready and a feature has started.

To recalculate the prior November 25 captures without launching a browser, run `python scripts/validate_passive_rounds.py`. The original [API network report](../API_NETWORK_REPORT.md) records the confirmed outcome and links to its original evidence.
