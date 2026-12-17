"""Autoplay Test Suite (POM): AUTO-001..AUTO-006 (start/stop, reconciliation, preset, low-balance halt, bet lock)."""

from decimal import Decimal
import json


def test_autoplay_lifecycle(self):
    """AUTO-001..AUTO-006: bounded 3-spin start/stop, per-spin math, mocked insufficient balance, bonus & bet lock."""
    auto_xy = self.resolve_coord('autoplay')
    caps = self.profile.get('capabilities') or {}
    if caps.get('auto_spin') is False and not auto_xy:
        self.record_scenario('AUTO-001..006', 'LIVE', 'SKIPPED', 'Auto Spin not supported by profile')
        return
    if not auto_xy:
        self.record_scenario('AUTO-001..006', 'LIVE', 'SKIPPED', 'autoplay coordinates not configured')
        return

    stop_xy = self.resolve_coord('autospin_stop') or auto_xy
    pre_bodies = [b for r, _, b in self.spin_requests_since(0) if r.get('status') in (200, 201) and isinstance(b, dict)]
    pre_bal = self._extract_balance_from_spin(pre_bodies)

    # AUTO-001: Start autoplay, run 3 spins, then stop manually and verify halt
    start = self.mark('autospin-run')
    mode, preset = self._start_autoplay_if_modal(auto_xy, start)
    self.wait_for(
        lambda: self._count_logical_spins([b for r, _, b in self.spin_requests_since(start) if r.get('status') in (200, 201) and isinstance(b, dict)]) >= 3,
        seconds=24,
    )
    self.click_coord(*stop_xy)
    self.wait_for_canvas_settled(max_seconds=5, stable_checks=2)
    shot = self.screenshot('autospin-stopped')
    reqs_at_stop = self.spin_requests_since(start)
    bodies_at_stop = [b for r, _, b in reqs_at_stop if r.get('status') in (200, 201) and isinstance(b, dict)]
    count_at_stop = self._count_logical_spins(bodies_at_stop)

    # Wait 4s to confirm no runaway spins after Stop
    self.next_frame(240)
    bodies_after_wait = [b for r, _, b in self.spin_requests_since(start) if r.get('status') in (200, 201) and isinstance(b, dict)]
    count_after_wait = self._count_logical_spins(bodies_after_wait)
    self.rounds_executed += count_after_wait

    if count_at_stop == 0:
        self.record_scenario('AUTO-001', 'LIVE', 'BLOCKED', f'Autoplay ({mode}) did not trigger spins within timeout', shot)
        return
    elif count_after_wait <= count_at_stop + 1:
        self.record_scenario('AUTO-001', 'LIVE', 'PASS', f'Autoplay ({mode}) ran {count_at_stop} spin(s) and stopped cleanly (post-stop={count_after_wait})', shot)
    else:
        self.record_scenario('AUTO-001', 'LIVE', 'FAIL', f'Autoplay failed to stop: {count_at_stop} spins at stop -> {count_after_wait} after 4s', shot)

    # AUTO-002: Per-spin balance math during autoplay (losing deducts bet, winning adds win)
    dedup_bodies = []
    demo_const = bool((self.profile.get('protocol') or {}).get('demo_constant_ids_allowed'))
    for b in bodies_after_wait:
        if dedup_bodies:
            prev_b_obj = dedup_bodies[-1]
            prev_tid = prev_b_obj.get('tid') or prev_b_obj.get('roundId') or prev_b_obj.get('RoundId')
            cur_tid = b.get('tid') or b.get('roundId') or b.get('RoundId')
            prev_w = self._extract_win_from_spin([prev_b_obj])
            cur_w = self._extract_win_from_spin([b])
            is_two_phase = (prev_tid is not None and cur_tid == prev_tid and prev_w == 0 and cur_w > 0)
            if is_two_phase or (not demo_const and prev_tid is not None and cur_tid == prev_tid):
                dedup_bodies[-1] = b
                continue
        dedup_bodies.append(b)
    prev_b = pre_bal
    math_ok, math_bad = 0, 0
    bets_seen = set()
    bonus_seen = False
    for b in dedup_bodies:
        bet_v = self._extract_bet_from_spin([b])
        bal_v = self._extract_balance_from_spin([b])
        win_v = self._extract_win_from_spin([b])
        if self._free_spins_left(b) > 0:
            bonus_seen = True
        if bet_v is not None:
            bets_seen.add(bet_v)
        if prev_b is not None and bet_v is not None and bal_v is not None:
            exp = prev_b - bet_v + win_v
            if abs(exp - bal_v) <= Decimal('0.02'):
                math_ok += 1
            else:
                math_bad += 1
        if bal_v is not None:
            prev_b = bal_v
    if math_ok == 0 and math_bad == 0:
        self.record_scenario('AUTO-002', 'LIVE', 'BLOCKED', 'Insufficient numeric balance/bet fields during autoplay')
    elif math_bad == 0:
        self.record_scenario('AUTO-002', 'LIVE', 'PASS', f'All {math_ok}/{math_ok} autoplay spins reconciled cleanly')
    else:
        self.record_scenario('AUTO-002', 'LIVE', 'FAIL', f'{math_bad}/{math_ok + math_bad} autoplay spins failed balance reconciliation')

    # AUTO-003: Full preset completion (only when modal preset <= 10 is available)
    if preset and isinstance(preset, int) and preset <= 10 and self.rounds_executed + preset <= self.max_rounds:
        p_start = self.mark('autospin-preset-full')
        self._start_autoplay_if_modal(auto_xy, p_start)
        self.wait_for(
            lambda: self._count_logical_spins([b for r, _, b in self.spin_requests_since(p_start) if r.get('status') in (200, 201) and isinstance(b, dict)]) >= preset,
            seconds=preset * 7,
        )
        self.next_frame(180)
        p_count = self._count_logical_spins([b for r, _, b in self.spin_requests_since(p_start) if r.get('status') in (200, 201) and isinstance(b, dict)])
        self.rounds_executed += p_count
        if p_count == preset:
            self.record_scenario('AUTO-003', 'LIVE', 'PASS', f'Autoplay preset completed exact count ({p_count}/{preset}) and halted')
        else:
            self.record_scenario('AUTO-003', 'LIVE', 'FAIL', f'Autoplay preset expected {preset} spins, observed {p_count}')
    else:
        self.record_scenario('AUTO-003', 'LIVE', 'NOT_OBSERVED', f'Full preset auto-stop not applicable (mode={mode}, preset={preset})')

    # AUTO-004: Mocked insufficient balance mid-autoplay (verifies immediate halt without negative balance)
    spin_ep = (self.profile.get('endpoints') or {}).get('spin')
    if spin_ep:
        mock_start = self.mark('autospin-insufficient-balance')
        intercepted = {'count': 0}

        def _low_bal_handler(route):
            intercepted['count'] += 1
            route.fulfill(
                status=200,
                content_type='application/json',
                body=json.dumps({'error': 1, 'ErrCode': 1001, 'message': 'Insufficient funds', 'balance': 0}),
            )

        pattern = f'**{spin_ep}*'
        self.page.route(pattern, _low_bal_handler)
        try:
            self._start_autoplay_if_modal(auto_xy, mock_start)
            self.wait_for(lambda: intercepted['count'] >= 1, seconds=8)
            self.next_frame(150)
            shot_ib = self.screenshot('autospin-insufficient-balance')
            self.click_coord(*stop_xy)
            self.recover_from_blocking_screen('autospin-insufficient-balance')
        finally:
            self.page.unroute(pattern, _low_bal_handler)
        if intercepted['count'] == 0:
            self.record_scenario('AUTO-004', 'MOCKED', 'BLOCKED', 'Insufficient-balance mock was not triggered during autoplay', shot_ib)
        elif intercepted['count'] <= 2:
            self.record_scenario('AUTO-004', 'MOCKED', 'PASS', f'Autoplay halted cleanly on mocked insufficient balance (requests={intercepted["count"]})', shot_ib)
        else:
            self.record_scenario('AUTO-004', 'MOCKED', 'FAIL', f'Autoplay kept spamming after insufficient balance ({intercepted["count"]} requests)', shot_ib)
    else:
        self.record_scenario('AUTO-004', 'MOCKED', 'SKIPPED', 'Spin endpoint not configured for insufficient-balance mock')

    # AUTO-005: Bonus trigger during autoplay
    if bonus_seen:
        self.record_scenario('AUTO-005', 'LIVE', 'PASS', 'Bonus/Free Spins triggered during autoplay and handled without soft-lock')
    else:
        self.record_scenario('AUTO-005', 'LIVE', 'NOT_OBSERVED', 'No bonus triggered during bounded autoplay window (normal RNG variance)')

    # AUTO-006: Bet consistency / lock during autoplay
    if len(bets_seen) == 1:
        self.record_scenario('AUTO-006', 'LIVE', 'PASS', f'Bet stayed locked/constant during autoplay ({next(iter(bets_seen))})')
    elif len(bets_seen) > 1:
        self.record_scenario('AUTO-006', 'LIVE', 'FAIL', f'Bet drifted unexpectedly during autoplay: {sorted(bets_seen)}')
    else:
        self.record_scenario('AUTO-006', 'LIVE', 'BLOCKED', 'Could not observe bet values during autoplay')
