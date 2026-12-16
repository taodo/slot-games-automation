# Provider Playbook: rival-powered

- **Transport & Settlement:** HTTP JSON spin/action requests; two-phase settlement (`spin` + `endround` sharing `tid`/`round_id`) must be merged before financial reconciliation.
- **UI & Modals:** Bet adjustment uses a bet modal (`bet_modal` -> `+`/`-` -> `bet_modal_close`). Dismiss `Continue`/`OK` sound prompts before spinning.
- **Free Spins & Bonus:** Always wait for canvas/animation settle before reading win/balance (`FIN-005` timing sensitivity).
- **Hermes Learned:** For rival-powered games, do not run balance reconciliation after an autoplay spin until the paired endround response (same tid/round_id) has been merged and the canvas has settled.

```json hermes-overrides
{
  "timing": {
    "post_reload_settle_s": 15,
    "post_offline_settle_s": 14,
    "post_bg_settle_s": 7,
    "settle_frames": 120
  },
  "flow": {
    "post_reload_modal_retries": 4,
    "post_bg_extra_wait_ms": 750,
    "post_offline_extra_wait_ms": 1000,
    "refocus_iframe_after_bg": true
  }
}
```
