# Provider Playbook: espresso-games

- **Transport & Settlement:** WebSocket + XML/LZF compressed payloads (`demo.espressogames.com`); currency may be redacted as a dict in demo captures.
- **UI & Modals:** Supports direct HUD bet controls; post-reload (`REC-001`) may require re-clearing a splash/continue overlay before the next spin is accepted.
- **Demo Mode:** Balance HUD may display `'FUN'` text alongside numeric coin counters—do not flag demo currency labels as missing balance.
