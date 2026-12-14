# Provider Playbook: gaming1

- **Transport & Settlement:** Binary/Socket.IO WebSocket frames (`42[...]`) inside `game-lobby.gaming1.com`; decode WS payloads before asserting bet/win/balance.
- **UI & Modals:** Startup sound/promo overlays block spin until dismissed; `bet` and `menu` controls sit on the lower bar—use AI Vision or `startup_clicks` if spin produces 0 frames.
- **Edge Cases:** Rapid bet clicks can emit duplicate requests (`bet-rapid-adjust-spin`); `autoplay` may be disabled on some demo lobbies (`AUTO-003`).
