# Provider Playbook: rival-powered

- **Transport & Settlement:** HTTP JSON spin/action requests; two-phase settlement (`spin` + `endround` sharing `tid`/`round_id`) must be merged before financial reconciliation.
- **UI & Modals:** Bet adjustment uses a bet modal (`bet_modal` -> `+`/`-` -> `bet_modal_close`). Dismiss `Continue`/`OK` sound prompts before spinning.
- **Free Spins & Bonus:** Always wait for canvas/animation settle before reading win/balance (`FIN-005` timing sensitivity).
- **Hermes Learned:** For rival-powered games, do not run balance reconciliation after an autoplay spin until the paired endround response (same tid/round_id) has been merged and the canvas has settled.
- **Hermes Learned:** For rival-powered bet-modal flows, after each bet_modal +/- press and bet_modal_close, wait for the paired endround response (same tid/round_id) and canvas settle before reading bet, balance, or win. If the bet is still unreadable, treat BET-* as BLOCKED rather than FAIL, and dismiss any open modal or sound prompt before the next spin.
- **Hermes Learned:** For rival-powered Slow-3G double-submit checks, count distinct round_id/tid pairs from spin and endround traffic before reconciling balance. Two accepted rounds from one double-click is a double-deduction candidate and must be confirmed against the balance delta before it is recorded as a game bug. Inject malformed-JSON faults only after the spin trigger is confirmed reachable, so a TimeoutError is not misread as a game failure.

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
