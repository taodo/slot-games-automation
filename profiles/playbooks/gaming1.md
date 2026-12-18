# Provider Playbook: gaming1

- **Transport & Settlement:** Binary/Socket.IO WebSocket frames (`42[...]`) inside `game-lobby.gaming1.com`; decode WS payloads before asserting bet/win/balance.
- **UI & Modals:** Startup sound/promo overlays block spin until dismissed; `bet` and `menu` controls sit on the lower bar—use AI Vision or `startup_clicks` if spin produces 0 frames.
- **Edge Cases:** Rapid bet clicks can emit duplicate requests (`bet-rapid-adjust-spin`); `autoplay` may be disabled on some demo lobbies (`AUTO-003`).
- **Hermes Learned:** On gaming1, after each bet_plus/bet_minus click, wait for the settle window and confirm the bet change from the WS bet field before asserting. Verify the bet_plus/bet_minus coordinates against base-game-ready.png when BET checks are blocked or unchanged. If a balance delta equals exactly one bet amount, search WS traffic for duplicate bet requests before classifying the failure as a game bug.

```json hermes-overrides
{
  "timing": {
    "post_reload_settle_s": 16,
    "post_reload_iframe_wait_s": 16,
    "post_offline_settle_s": 14,
    "post_bg_settle_s": 7
  },
  "flow": {
    "post_reload_modal_retries": 4,
    "post_offline_modal_retries": 2,
    "post_offline_extra_wait_ms": 1000,
    "post_bg_extra_wait_ms": 750,
    "refocus_iframe_after_bg": true
  }
}
```
