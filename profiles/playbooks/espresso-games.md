# Provider Playbook: espresso-games

- **Transport & Settlement:** WebSocket + XML/LZF compressed payloads (`demo.espressogames.com`); currency may be redacted as a dict in demo captures.
- **UI & Modals:** Supports direct HUD bet controls; post-reload (`REC-001`) may require re-clearing a splash/continue overlay before the next spin is accepted.
- **Demo Mode:** Balance HUD may display `'FUN'` text alongside numeric coin counters—do not flag demo currency labels as missing balance.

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
