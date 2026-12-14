# Provider Playbook: pariplay

- **Transport & Settlement:** HTTP/JSON round endpoints with `balance`, `bet`, `win`, and `freeSpins` counters; watch for comma/thin-font OCR truncation on high balances.
- **UI & Modals:** Supports direct `bet_plus` / `bet_minus` and `autoplay` modal presets; dismiss startup promo/sound overlays before baseline capture.
- **Visual Regression:** Mask central spinning reels and top-left clock HUD to avoid false-positive diffs.
