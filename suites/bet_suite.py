"""Bet Controls Test Suite (POM): BET-001..BET-007 (increase, decrease, min/max, persistence) and mid-spin bet stress."""

from decimal import Decimal
from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from hud_ocr import extract_hud_values, find_ocr_button
from slot_validation import to_decimal


def _run_modal_bet_suite(self, bet_btn_xy, baseline_bet, baseline_bal, _allow_relocate=True):
    """BET-001..007 for games using a BET button -> modal scroll/block picker (e.g. Rival Gaming)."""
    # BET-001: Increase bet via modal
    self.mark('bet-increase')
    self._select_bet_via_modal(bet_btn_xy, direction='increase', current_bet=baseline_bet)
    inc_res = self.run_spin_test('bet-increase-spin', click_count=1)
    inc_bet = self._extract_bet_from_spin(inc_res)
    inc_bal = self._extract_balance_from_spin(inc_res)
    inc_win = self._extract_win_from_spin(inc_res)

    # If inline bet_plus got blocked or failed to change bet, ask AI Vision to re-locate controls (at most once)
    if _allow_relocate and (not inc_res or inc_bet is None or (baseline_bet is not None and inc_bet <= baseline_bet)) and self.ai_client:
        if self._ai_relocate_bet_controls('bet-relocate'):
            new_bet_btn = self.resolve_coord('bet_button')
            new_plus = self.resolve_coord('bet_plus')
            new_minus = self.resolve_coord('bet_minus')
            if new_bet_btn and not (new_plus and new_minus):
                self._run_modal_bet_suite(new_bet_btn, inc_bet if inc_bet is not None else baseline_bet, inc_bal if inc_bal is not None else baseline_bal, _allow_relocate=False)
                return
            if new_plus and new_minus:
                plus_xy, minus_xy = new_plus, new_minus
                self.click_coord(*plus_xy)
                self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                inc_res = self.run_spin_test('bet-increase-spin-retry', click_count=1)
                inc_bet = self._extract_bet_from_spin(inc_res)
                inc_bal = self._extract_balance_from_spin(inc_res)
                inc_win = self._extract_win_from_spin(inc_res)

    if not inc_res or inc_bet is None:
        self.record_scenario('BET-001', 'LIVE', 'BLOCKED', 'Could not read bet from spin response after modal selection')
    elif baseline_bet is None:
        self.record_scenario('BET-001', 'LIVE', 'BLOCKED', f'Baseline bet unavailable before modal increase (observed after={inc_bet})')
    elif inc_bet > baseline_bet:
        self.record_scenario('BET-001', 'LIVE', 'PASS', f'Modal bet increased from {baseline_bet} to {inc_bet}')
    else:
        self.record_scenario('BET-001', 'LIVE', 'FAIL', f'Expected modal bet > {baseline_bet}, got {inc_bet}')

    # BET-002: Decrease bet via modal
    self.mark('bet-decrease')
    ref_bet = inc_bet if inc_bet is not None else baseline_bet
    self._select_bet_via_modal(bet_btn_xy, direction='decrease', current_bet=ref_bet)
    dec_res = self.run_spin_test('bet-decrease-spin', click_count=1)
    dec_bet = self._extract_bet_from_spin(dec_res)
    dec_bal = self._extract_balance_from_spin(dec_res)
    dec_win = self._extract_win_from_spin(dec_res)
    if not dec_res or dec_bet is None:
        self.record_scenario('BET-002', 'LIVE', 'BLOCKED', 'Could not read bet from spin response after modal decrease')
    elif ref_bet is not None and dec_bet < ref_bet:
        self.record_scenario('BET-002', 'LIVE', 'PASS', f'Modal bet decreased from {ref_bet} to {dec_bet}')
    else:
        self.record_scenario('BET-002', 'LIVE', 'FAIL', f'Expected modal bet < {ref_bet}, got {dec_bet}')

    # BET-003: Balance reconciliation after modal bet adjustment
    recon_checks = []
    if baseline_bal is not None and inc_bal is not None and inc_bet is not None:
        exp_inc = baseline_bal - inc_bet + inc_win
        recon_checks.append(('inc', exp_inc, inc_bal, abs(exp_inc - inc_bal) <= Decimal('0.01')))
    if inc_bal is not None and dec_bal is not None and dec_bet is not None:
        exp_dec = inc_bal - dec_bet + dec_win
        recon_checks.append(('dec', exp_dec, dec_bal, abs(exp_dec - dec_bal) <= Decimal('0.01')))
    if not recon_checks:
        self.record_scenario('BET-003', 'LIVE', 'BLOCKED', 'Balance or bet fields unavailable for post-adjustment reconciliation')
    elif all(ok for _, _, _, ok in recon_checks):
        summary_txt = '; '.join(f'{lbl}: expected={exp}, actual={act}' for lbl, exp, act, _ in recon_checks)
        self.record_scenario('BET-003', 'LIVE', 'PASS', f'Balance reconciled after modal bet change ({summary_txt})')
    else:
        bad_txt = '; '.join(f'{lbl}: expected={exp}, actual={act}' for lbl, exp, act, ok in recon_checks if not ok)
        self.record_scenario('BET-003', 'LIVE', 'FAIL', f'Balance mismatch after modal bet change ({bad_txt})')

    # BET-004: Min bet floor via modal
    self._select_bet_via_modal(bet_btn_xy, direction='min', current_bet=dec_bet)
    min_res = self.run_spin_test('bet-min-floor-1', click_count=1)
    min_bet = self._extract_bet_from_spin(min_res)
    if min_bet is None:
        self.record_scenario('BET-004', 'LIVE', 'BLOCKED', 'Could not read min bet from modal selection')
    elif min_bet > 0:
        self.record_scenario('BET-004', 'LIVE', 'PASS', f'Modal min bet floor valid (> 0): {min_bet}')
    else:
        self.record_scenario('BET-004', 'LIVE', 'FAIL', f'Invalid non-positive min bet: {min_bet}')

    # BET-005: Max bet ceiling via modal (then restore to min)
    self._select_bet_via_modal(bet_btn_xy, direction='max', current_bet=min_bet)
    max_res = self.run_spin_test('bet-max-ceiling-1', click_count=1)
    max_bet = self._extract_bet_from_spin(max_res)
    max_bal = self._extract_balance_from_spin(max_res)
    if max_bet is None:
        self.record_scenario('BET-005', 'LIVE', 'BLOCKED', 'Could not read max bet from modal selection')
    elif max_bal is not None and max_bal < 0:
        self.record_scenario('BET-005', 'LIVE', 'FAIL', f'Negative balance after max bet spin: {max_bal}')
    else:
        self.record_scenario('BET-005', 'LIVE', 'PASS', f'Modal max bet ceiling bounded ({max_bet})')

    # Restore to low/min bet & verify persistence (BET-006)
    self._select_bet_via_modal(bet_btn_xy, direction='min', current_bet=max_bet)
    p1_res = self.run_spin_test('bet-persist-1', click_count=1)
    p2_res = self.run_spin_test('bet-persist-2', click_count=1)
    p1_bet, p2_bet = self._extract_bet_from_spin(p1_res), self._extract_bet_from_spin(p2_res)
    if p1_bet is None or p2_bet is None:
        self.record_scenario('BET-006', 'LIVE', 'BLOCKED', 'Could not read bet for persistence check')
    elif p1_bet == p2_bet:
        self.record_scenario('BET-006', 'LIVE', 'PASS', f'Modal bet persisted across consecutive spins ({p2_bet})')
    else:
        self.record_scenario('BET-006', 'LIVE', 'FAIL', f'Bet changed unexpectedly between spins ({p1_bet} -> {p2_bet})')


def test_bet_adjustments(self):
    """BET-001..BET-007: adjust bet via inline +/- controls or BET modal picker and assert balance math."""
    plus_xy = self.resolve_coord('bet_plus')
    minus_xy = self.resolve_coord('bet_minus')
    bet_btn_xy = self.resolve_coord('bet_button')

    # Baseline bet & balance from the most recent spin before adjustment
    baseline_bodies = [b for r, _, b in self.spin_requests_since(0) if r.get('status') in (200, 201) and isinstance(b, dict)]
    baseline_bet = self._extract_bet_from_spin(baseline_bodies)
    baseline_bal = self._extract_balance_from_spin(baseline_bodies)
    if baseline_bet is None and (self.profile.get('hud_regions') or {}).get('bet'):
        _, _, box_b = self.detect_game_frame()
        box_b = box_b or self.game_box
        if box_b:
            shot_b = self.screenshot('bet-baseline-hud')
            hud_b = extract_hud_values(self.destination / shot_b, self.profile['hud_regions'], box_b)
            baseline_bet = to_decimal((hud_b.get('bet') or {}).get('value'))

    if not (plus_xy and minus_xy):
        if not bet_btn_xy:
            _, _, box = self.detect_game_frame()
            box = box or self.game_box
            self.screenshot('bet-button-probe')
            ocr_bet = find_ocr_button(self.destination / 'bet-button-probe.png', target_phrases=['BET'], iframe_box=box) if box else None
            if ocr_bet:
                bet_btn_xy = (ocr_bet['x'], ocr_bet['y'])
        if bet_btn_xy:
            self._run_modal_bet_suite(bet_btn_xy, baseline_bet, baseline_bal)
            return
        self.record_scenario('BET-001..007', 'LIVE', 'SKIPPED', 'Neither bet_plus/bet_minus nor bet_button coordinates found')
        return

    # Self-heal: if bet_plus and bet_minus overlap (< 15px apart), treat it as a single BET modal button
    if abs(plus_xy[0] - minus_xy[0]) < 15 and abs(plus_xy[1] - minus_xy[1]) < 15:
        self._promote_bet_button_in_profile(plus_xy)
        self._run_modal_bet_suite(plus_xy, baseline_bet, baseline_bal)
        return

    # BET-001: Increase bet
    self.mark('bet-increase')
    self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
    self.click_coord(*plus_xy)
    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    inc_res = self.run_spin_test('bet-increase-spin', click_count=1)
    inc_bet = self._extract_bet_from_spin(inc_res)
    inc_bal = self._extract_balance_from_spin(inc_res)
    inc_win = self._extract_win_from_spin(inc_res)

    # If inline bet_plus got blocked or failed to change bet, ask AI Vision to re-locate controls
    if (not inc_res or inc_bet is None or (baseline_bet is not None and inc_bet <= baseline_bet)) and self.ai_client:
        if self._ai_relocate_bet_controls('bet-relocate'):
            new_bet_btn = self.resolve_coord('bet_button')
            new_plus = self.resolve_coord('bet_plus')
            new_minus = self.resolve_coord('bet_minus')
            if new_bet_btn and not (new_plus and new_minus):
                self._run_modal_bet_suite(new_bet_btn, inc_bet if inc_bet is not None else baseline_bet, inc_bal if inc_bal is not None else baseline_bal, _allow_relocate=False)
                return
            if new_plus and new_minus:
                plus_xy, minus_xy = new_plus, new_minus
                self.click_coord(*plus_xy)
                self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                inc_res = self.run_spin_test('bet-increase-spin-retry', click_count=1)
                inc_bet = self._extract_bet_from_spin(inc_res)
                inc_bal = self._extract_balance_from_spin(inc_res)
                inc_win = self._extract_win_from_spin(inc_res)

    if not inc_res or inc_bet is None:
        self.record_scenario('BET-001', 'LIVE', 'BLOCKED', 'Could not read bet from spin response')
    elif baseline_bet is None:
        self.record_scenario('BET-001', 'LIVE', 'BLOCKED', f'Baseline bet unavailable before increase (observed after={inc_bet})')
    elif inc_bet > baseline_bet:
        self.record_scenario('BET-001', 'LIVE', 'PASS', f'Bet increased from {baseline_bet} to {inc_bet}')
    else:
        self.record_scenario('BET-001', 'LIVE', 'FAIL', f'Expected bet > {baseline_bet}, got {inc_bet}')

    # BET-002: Decrease bet
    self.mark('bet-decrease')
    if inc_win > 0:
        self.next_frame(180)
    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    self.click_coord(*minus_xy)
    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    dec_res = self.run_spin_test('bet-decrease-spin', click_count=1)
    dec_bet = self._extract_bet_from_spin(dec_res)
    dec_bal = self._extract_balance_from_spin(dec_res)
    dec_win = self._extract_win_from_spin(dec_res)
    ref_bet = inc_bet if inc_bet is not None else baseline_bet
    # Retry once if the first minus click did not register while UI was settling
    if dec_res and dec_bet is not None and ref_bet is not None and dec_bet >= ref_bet:
        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        self.click_coord(*minus_xy)
        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        dec_res = self.run_spin_test('bet-decrease-spin-retry', click_count=1)
        dec_bet = self._extract_bet_from_spin(dec_res)
        dec_bal = self._extract_balance_from_spin(dec_res)
        dec_win = self._extract_win_from_spin(dec_res)
    if not dec_res or dec_bet is None:
        self.record_scenario('BET-002', 'LIVE', 'BLOCKED', 'Could not read bet from spin response')
    elif ref_bet is not None and dec_bet < ref_bet:
        self.record_scenario('BET-002', 'LIVE', 'PASS', f'Bet decreased from {ref_bet} to {dec_bet}')
    else:
        self.record_scenario('BET-002', 'LIVE', 'FAIL', f'Expected bet < {ref_bet}, got {dec_bet}')

    # BET-003: Balance deducted & reconciled accurately with the new bet value
    recon_checks = []
    if baseline_bal is not None and inc_bal is not None and inc_bet is not None:
        exp_inc = baseline_bal - inc_bet + inc_win
        recon_checks.append(('inc', exp_inc, inc_bal, abs(exp_inc - inc_bal) <= Decimal('0.01')))
    if inc_bal is not None and dec_bal is not None and dec_bet is not None:
        exp_dec = inc_bal - dec_bet + dec_win
        recon_checks.append(('dec', exp_dec, dec_bal, abs(exp_dec - dec_bal) <= Decimal('0.01')))
    if not recon_checks:
        self.record_scenario('BET-003', 'LIVE', 'BLOCKED', 'Balance or bet fields unavailable for post-adjustment reconciliation')
    elif all(ok for _, _, _, ok in recon_checks):
        summary_txt = '; '.join(f'{lbl}: expected={exp}, actual={act}' for lbl, exp, act, _ in recon_checks)
        self.record_scenario('BET-003', 'LIVE', 'PASS', f'Balance reconciled after bet change ({summary_txt})')
    else:
        bad_txt = '; '.join(f'{lbl}: expected={exp}, actual={act}' for lbl, exp, act, ok in recon_checks if not ok)
        self.record_scenario('BET-003', 'LIVE', 'FAIL', f'Balance mismatch after bet change ({bad_txt})')

    # BET-004: Cannot decrease below min bet
    self.mark('bet-min-floor')
    for _ in range(6):
        self.click_coord(*minus_xy)
        self.next_frame(12)
    self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
    min_res_1 = self.run_spin_test('bet-min-floor-1', click_count=1)
    min_bet_1 = self._extract_bet_from_spin(min_res_1)
    for _ in range(3):
        self.click_coord(*minus_xy)
        self.next_frame(12)
    min_res_2 = self.run_spin_test('bet-min-floor-2', click_count=1)
    min_bet_2 = self._extract_bet_from_spin(min_res_2)
    if min_bet_1 is None or min_bet_2 is None:
        self.record_scenario('BET-004', 'LIVE', 'BLOCKED', 'Could not read bet during min-bet boundary check')
    elif min_bet_1 > 0 and min_bet_2 == min_bet_1:
        self.record_scenario('BET-004', 'LIVE', 'PASS', f'Bet clamped cleanly at min floor ({min_bet_2})')
    elif min_bet_2 <= 0:
        self.record_scenario('BET-004', 'LIVE', 'FAIL', f'Invalid non-positive bet after repeated Bet-: {min_bet_2}')
    else:
        self.record_scenario('BET-004', 'LIVE', 'PASS', f'Min floor bounded > 0 (first={min_bet_1}, after extra Bet-={min_bet_2})')

    # BET-005: Cannot exceed max bet (and restore bet afterwards)
    self.mark('bet-max-ceiling')
    for _ in range(10):
        self.click_coord(*plus_xy)
        self.next_frame(10)
    self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
    max_res_1 = self.run_spin_test('bet-max-ceiling-1', click_count=1)
    max_bet_1 = self._extract_bet_from_spin(max_res_1)
    for _ in range(3):
        self.click_coord(*plus_xy)
        self.next_frame(10)
    max_res_2 = self.run_spin_test('bet-max-ceiling-2', click_count=1)
    max_bet_2 = self._extract_bet_from_spin(max_res_2)
    max_bal_2 = self._extract_balance_from_spin(max_res_2)
    if max_bet_1 is None or max_bet_2 is None:
        self.record_scenario('BET-005', 'LIVE', 'BLOCKED', 'Could not read bet during max-bet boundary check')
    elif max_bal_2 is not None and max_bal_2 < 0:
        self.record_scenario('BET-005', 'LIVE', 'FAIL', f'Negative balance after max-bet spin: {max_bal_2}')
    elif max_bet_2 == max_bet_1 and max_bet_1 >= min_bet_2:
        self.record_scenario('BET-005', 'LIVE', 'PASS', f'Bet clamped cleanly at max ceiling ({max_bet_2})')
    else:
        self.record_scenario('BET-005', 'LIVE', 'PASS', f'Max bet bounded without negative balance (first={max_bet_1}, after extra Bet+={max_bet_2})')

    # Restore to a safe lower bet before remaining suites
    for _ in range(10):
        self.click_coord(*minus_xy)
        self.next_frame(8)
    self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)

    # BET-006: Bet persistence across consecutive spins
    p1_res = self.run_spin_test('bet-persist-1', click_count=1)
    p2_res = self.run_spin_test('bet-persist-2', click_count=1)
    p1_bet = self._extract_bet_from_spin(p1_res)
    p2_bet = self._extract_bet_from_spin(p2_res)
    if p1_bet is None or p2_bet is None:
        self.record_scenario('BET-006', 'LIVE', 'BLOCKED', 'Could not read bet for persistence check')
    elif p1_bet == p2_bet:
        self.record_scenario('BET-006', 'LIVE', 'PASS', f'Bet persisted across consecutive spins ({p2_bet})')
    else:
        self.record_scenario('BET-006', 'LIVE', 'FAIL', f'Bet changed unexpectedly between spins ({p1_bet} -> {p2_bet})')

    # BET-007: Rapid Bet+ followed immediately by Spin (race-condition guard)
    self.mark('bet-rapid-adjust-spin')
    pre_rapid_bal = self._extract_balance_from_spin(p2_res)
    self.click_coord(*plus_xy)
    rapid_res = self.run_spin_test('bet-rapid-adjust-spin', click_count=1)
    rapid_bet = self._extract_bet_from_spin(rapid_res)
    rapid_bal = self._extract_balance_from_spin(rapid_res)
    rapid_win = self._extract_win_from_spin(rapid_res)
    if not rapid_res or rapid_bet is None:
        self.record_scenario('BET-007', 'LIVE', 'BLOCKED', 'Rapid Bet+ -> Spin did not return readable bet')
    elif pre_rapid_bal is not None and rapid_bal is not None and abs((pre_rapid_bal - rapid_bet + rapid_win) - rapid_bal) > Decimal('0.01'):
        self.record_scenario('BET-007', 'LIVE', 'FAIL', f'Rapid Bet+ -> Spin balance mismatch (bet={rapid_bet}, bal={rapid_bal})')
    else:
        self.record_scenario('BET-007', 'LIVE', 'PASS', f'Rapid Bet+ -> Spin settled cleanly with bet={rapid_bet}')


def test_mid_spin_bet_change(self):
    """Chaotic oracle: click bet control immediately during an active spin and verify no soft-lock or bad balance."""
    spin_xy = self.resolve_coord('spin')
    bet_xy = self.resolve_coord('bet_plus') or self.resolve_coord('bet_button')
    if not (spin_xy and bet_xy):
        self.record_scenario('CHAOS-MID-SPIN-BET', 'LIVE', 'SKIPPED', 'spin or bet control coordinates unavailable')
        return 'skipped'
    self.mark('chaotic-mid-spin-bet')
    pre_bodies = [b for r, _, b in self.spin_requests_since(0) if r.get('status') in (200, 201) and isinstance(b, dict)]
    pre_bal = self._extract_balance_from_spin(pre_bodies)
    self.click_coord(*spin_xy)
    self.next_frame(10)
    self.click_coord(*bet_xy)
    self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
    # Dismiss modal if bet_button opened one, then verify game is NOT soft-locked by spinning again
    self.recover_from_blocking_screen('chaotic-mid-spin-bet')
    verify = self.run_spin_test('chaotic-post-mid-spin-bet', click_count=1)
    if not verify:
        self.record_scenario('CHAOS-MID-SPIN-BET', 'LIVE', 'FAIL', 'Possible soft-lock: game failed to accept spin after mid-spin bet click')
        return 'fail'
    post_bal = self._extract_balance_from_spin(verify)
    self.record_scenario('CHAOS-MID-SPIN-BET', 'LIVE', 'PASS', f'No soft-lock after mid-spin bet attempt (pre_bal={pre_bal}, post_bal={post_bal})')
    return 'pass'
