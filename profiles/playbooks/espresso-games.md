# Provider Playbook: espresso-games

- **Transport & Settlement:** WebSocket + XML/LZF compressed payloads (`demo.espressogames.com`); currency may be redacted as a dict in demo captures.
- **UI & Modals:** Supports direct HUD bet controls; post-reload (`REC-001`) may require re-clearing a splash/continue overlay before the next spin is accepted.
- **Demo Mode:** Balance HUD may display `'FUN'` text alongside numeric coin counters—do not flag demo currency labels as missing balance.
- **Hermes Learned:** For espresso-games with HUD OCR NOT_OBSERVED, a bet-increase check that still reads the minimum bet after bet_plus must first verify the bet_plus coordinates and extend the post-click settle before it is classified as a game bug. Treat unreadable bet/balance fields as a missing hud_regions configuration gap, not a game-side failure.
- **Hermes Learned:** For crazy-faces (espresso-games), configure hud_regions in the game profile before running visual HUD assertions. If FIN-001/004/005 are NOT_OBSERVED, mark UI-VISUAL-* results as inconclusive rather than game failures, and extend the post-spin settle before re-checking HUD alignment.

```json hermes-overrides
{
  "timing": {
    "post_reload_settle_s": 16,
    "post_reload_iframe_wait_s": 15
  },
  "flow": {
    "post_reload_modal_retries": 4,
    "refocus_iframe_after_bg": true
  }
}
```
