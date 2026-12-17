# Provider Playbook: pariplay

- **Transport & Settlement:** HTTP/JSON round endpoints with `balance`, `bet`, `win`, and `freeSpins` counters; watch for comma/thin-font OCR truncation on high balances.
- **UI & Modals:** Supports direct `bet_plus` / `bet_minus` and `autoplay` modal presets; dismiss startup promo/sound overlays before baseline capture.
- **Visual Regression:** Mask central spinning reels and top-left clock HUD to avoid false-positive diffs.
- **Hermes Learned:** After a reload, re-acquire the game page and iframe handles. If the reload raises TargetClosedError, reopen the game URL in a fresh page before marking recovery as failed, and re-run the startup modal dismissal sequence.
- **Hermes Learned:** Before evaluating FIN-001/004/005, verify that the game profile defines hud_regions.balance (and bet/win where applicable) for this game and that OCR is active. If they are NOT_OBSERVED, mark the finance checks as automation_gap rather than game_bug, and calibrate hud_regions (e.g., balance rx/rw) against a base-game screenshot.

```json hermes-overrides
{
  "timing": {
    "post_offline_settle_s": 12,
    "post_bg_settle_s": 6,
    "settle_frames": 210
  },
  "flow": {
    "post_bg_extra_wait_ms": 500,
    "refocus_iframe_after_bg": true
  }
}
```
