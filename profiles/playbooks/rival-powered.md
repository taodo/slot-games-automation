# Provider Playbook: rival-powered

- **Transport & Settlement:** HTTP JSON spin/action requests; two-phase settlement (`spin` + `endround` sharing `tid`/`round_id`) must be merged before financial reconciliation.
- **UI & Modals:** Bet adjustment uses a bet modal (`bet_modal` -> `+`/`-` -> `bet_modal_close`). Dismiss `Continue`/`OK` sound prompts before spinning.
- **Free Spins & Bonus:** Always wait for canvas/animation settle before reading win/balance (`FIN-005` timing sensitivity).
- **Hermes Learned:** For rival-powered games, do not run balance reconciliation after an autoplay spin until the paired endround response (same tid/round_id) has been merged and the canvas has settled.
- **Hermes Learned:** For rival-powered bet-modal flows, after each bet_modal +/- press and bet_modal_close, wait for the paired endround response (same tid/round_id) and canvas settle before reading bet, balance, or win. If the bet is still unreadable, treat BET-* as BLOCKED rather than FAIL, and dismiss any open modal or sound prompt before the next spin.
- **Hermes Learned:** For rival-powered Slow-3G double-submit checks, count distinct round_id/tid pairs from spin and endround traffic before reconciling balance. Two accepted rounds from one double-click is a double-deduction candidate and must be confirmed against the balance delta before it is recorded as a game bug. Inject malformed-JSON faults only after the spin trigger is confirmed reachable, so a TimeoutError is not misread as a game failure.
- **Hermes Learned:** For rival-powered base-game visual checks, before treating a HUD/chrome similarity shortfall as a regression, confirm the logo/reel-frame overlap and symbol bleed against the design spec, and verify that no translucent ghost/hover element is present after canvas settle. If the artifacts are design-intended, re-baseline the visual-diff reference; if the score remains below threshold after settle, report as visual_regression with the specific region, not as a blocker.
- **Hermes Learned:** For rival-powered games, merge the spin and endround responses that share tid/round_id, and wait for canvas settle, before running FIN-012 balance reconciliation. Do not read balance from a spin response alone.
- **Hermes Learned:** For rival-powered games, wait for the paired endround response (same tid/round_id) and canvas settle (settle_frames=120) before reading win or balance for FIN-005-class financial checks. Do not record a game bug until the balance delta is confirmed after settle.
- **Hermes Learned:** For rival-powered games, after an offline/reconnect cycle, do not declare recovery from a screenshot alone. Wait for canvas settle and confirm a spin-trigger reachable state (spin control present and a spin POST accepted, or a clean spin request observed on SlotsService) before recording NET-001 PASS or FAIL. If no spin POST is observed within the settle window, mark NET-001 as BLOCKED/inconclusive and do not trigger malformed-JSON faults (NEG-010) until the spin trigger is confirmed reachable.

```json hermes-overrides
{
  "timing": {
    "settle_frames": 120,
    "post_reload_settle_s": 15,
    "post_offline_settle_s": 14,
    "post_bg_settle_s": 7
  },
  "flow": {
    "post_reload_modal_retries": 4,
    "post_bg_extra_wait_ms": 750,
    "post_offline_extra_wait_ms": 1000,
    "refocus_iframe_after_bg": true
  }
}
```
