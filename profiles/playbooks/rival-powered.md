# Provider Playbook: rival-powered

- **Transport & Settlement:** HTTP JSON spin/action requests; two-phase settlement (`spin` + `endround` sharing `tid`/`round_id`) must be merged before financial reconciliation.
- **UI & Modals:** Bet adjustment uses a bet modal (`bet_modal` -> `+`/`-` -> `bet_modal_close`). Dismiss `Continue`/`OK` sound prompts before spinning.
- **Free Spins & Bonus:** Always wait for canvas/animation settle before reading win/balance (`FIN-005` timing sensitivity).

```json hermes-overrides
{
  "timing": {
    "post_bg_settle_s": 7,
    "post_offline_settle_s": 14,
    "post_reload_settle_s": 15
  },
  "flow": {
    "refocus_iframe_after_bg": true,
    "post_bg_extra_wait_ms": 750,
    "post_offline_extra_wait_ms": 1000,
    "post_reload_modal_retries": 4
  }
}
```
