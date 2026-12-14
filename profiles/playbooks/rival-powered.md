# Provider Playbook: rival-powered

- **Transport & Settlement:** HTTP JSON spin/action requests; two-phase settlement (`spin` + `endround` sharing `tid`/`round_id`) must be merged before financial reconciliation.
- **UI & Modals:** Bet adjustment uses a bet modal (`bet_modal` -> `+`/`-` -> `bet_modal_close`). Dismiss `Continue`/`OK` sound prompts before spinning.
- **Free Spins & Bonus:** Always wait for canvas/animation settle before reading win/balance (`FIN-005` timing sensitivity).
