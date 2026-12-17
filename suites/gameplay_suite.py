"""Gameplay & Core Spin Test Suite (POM): normal spins, rapid double-click, slam stop, and bonus hunt."""

from decimal import Decimal
from pathlib import Path
import sys
import time

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from hud_ocr import extract_hud_values


def test_normal_spin(self, name, click_count=1):
    if self.rounds_executed >= self.max_rounds:
        self.summary['tests'].append({'scenario': name, 'status': 'skipped', 'reason': 'max_rounds reached'})
        return None

    spin_xy = self.resolve_coord('spin')
    use_space = self.profile.get('use_space_spin', False) and click_count == 1
    if not spin_xy and not use_space and self.ai_client:
        spin_xy = self.ai_locate_control('spin', 'main SPIN button')
    if not spin_xy and not use_space:
        self.summary['tests'].append({
            'scenario': name,
            'status': 'skipped',
            'reason': 'No spin coordinates configured in profile',
        })
        return None

    prior_rids = {
        self._extract_round_id(b)
        for r, _, b in self.spin_requests_since(0)
        if r.get('status') in (200, 201) and isinstance(b, dict)
    } - {None}
    start = self.mark(name)
    self.screenshot(f'{name}-before')
    if spin_xy:
        self.click_coord(*spin_xy, count=click_count)
    else:
        self.page.keyboard.press('Space')

    if not self.wait_for(
        lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)),
        seconds=6,
    ):
        # Trigger OCR/DOM/AI Vision fallback (capped at 3x to prevent credit burn on stuck screens)
        recovered = False
        for _ in range(3):
            if not self.recover_from_blocking_screen(name):
                break
            recovered = True
            spin_xy = self.resolve_coord('spin') or self.ai_locate_control('spin', 'main SPIN button')
            if spin_xy:
                self.click_coord(*spin_xy, count=click_count)
            else:
                self.page.keyboard.press('Space')
            if self.wait_for(
                lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)),
                seconds=4,
            ):
                break
        if not any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)) and self.ai_client:
            # Let AI observe what is actually blocking (modal, bonus mini-game, or shifted Spin button)
            if self._ai_observe_and_decide(name):
                if not any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)):
                    spin_xy = self.resolve_coord('spin')
                    if spin_xy:
                        self.click_coord(*spin_xy, count=click_count)
                    else:
                        self.page.keyboard.press('Space')
        if not any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)) and not self.wait_for(
            lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(start)),
            seconds=6,
        ):
            self.summary['tests'].append({
                'scenario': name,
                'status': 'inconclusive',
                'reason': 'No spin response observed (even after OCR/DOM fallback)',
            })
            return None

    requests = self.spin_requests_since(start)
    accepted = [body for row, _, body in requests if row.get('status') in (200, 201) and isinstance(body, dict)]
    last_body = accepted[-1] if accepted else {}
    t_settle = time.monotonic()
    self.wait_for_canvas_settled(max_seconds=15, stable_checks=2)
    settle_ms = round((time.monotonic() - t_settle) * 1000, 1)
    self.spin_settle_times_ms.append(settle_ms)

    fs_left = self._free_spins_left(last_body)
    bonus_played = fs_left > 0
    if bonus_played:
        self.record_scenario('BONUS-TRIGGER', 'LIVE', 'PASS', f'Free spins triggered ({fs_left}) during {name}')
        self._play_through_free_spins(fs_left, start_idx=start)

    self.capture.flush()
    requests = self.spin_requests_since(start)
    accepted = [body for row, _, body in requests if row.get('status') in (200, 201) and isinstance(body, dict)]
    logical_spins = self._count_logical_spins(accepted, prior_round_ids=prior_rids)
    self.rounds_executed += logical_spins
    api_win = self._extract_win_from_spin(accepted)
    api_bal = self._extract_balance_from_spin(accepted)
    if api_win > 0:
        # Slot APIs return win results before reel/win count-up animation finishes on UI
        self.next_frame(150)
    settled_shot = self.screenshot(f'{name}-settled')
    hud_regs = self.profile.get('hud_regions') or {}
    if (api_win > 0 and hud_regs.get('win')) or hud_regs.get('balance'):
        fs_box = self.summary.get('fullscreen_bounding_box') or (self.summary.get('detected_iframe') or {}).get('bounding_box') or self.game_box
        for _ in range(3):
            try:
                hud_check = extract_hud_values(self.destination / settled_shot, hud_regs, fs_box)
                ui_w = (hud_check.get('win') or {}).get('value')
                ui_b = (hud_check.get('balance') or {}).get('value')
                win_settling = api_win > 0 and hud_regs.get('win') and (ui_w is None or abs(Decimal(str(ui_w)) - Decimal(str(api_win))) > Decimal('0.01'))
                bal_rollup_lag = (
                    api_win > 0 and api_bal is not None and ui_b is not None
                    and abs((Decimal(str(api_bal)) - Decimal(str(ui_b))) - Decimal(str(api_win))) <= Decimal('0.02')
                )
                bal_unreadable = hud_regs.get('balance') and ui_b is None
                if not win_settling and not bal_rollup_lag and not bal_unreadable:
                    break
                self.next_frame(90)
                self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
                settled_shot = self.screenshot(f'{name}-settled')
            except Exception:
                break
    _, _, live_shot_box = self.detect_game_frame()
    spin_status = (
        'pass' if (logical_spins == 1 or (bonus_played and logical_spins >= 1))
        else ('fail' if logical_spins > 1 else 'inconclusive')
    )
    self.summary['tests'].append({
        'scenario': name,
        'click_count': click_count,
        'spin_requests': len(requests),
        'accepted_spins': logical_spins,
        'bonus_triggered': bonus_played,
        'settle_ms': settle_ms,
        'status': spin_status,
        'screenshot': settled_shot,
        'iframe_box': live_shot_box or self.game_box,
        'video_offset_s': round(max(0.0, time.monotonic() - self.video_start_monotonic), 2),
    })
    return accepted


def test_slam_stop(self):
    """UX-001: Slam-stop reels mid-spin via rapid Spin/Space and verify single logical spin & clean math."""
    spin_xy = self.resolve_coord('spin')
    if not spin_xy:
        self.record_scenario('UX-001', 'LIVE', 'SKIPPED', 'Spin coordinate not configured')
        return
    start = self.mark('ux-slam-stop')
    self.click_coord(*spin_xy)
    self.next_frame(18)  # ~300ms into active reel spin
    self.click_coord(*spin_xy)
    self.next_frame(10)
    self.page.keyboard.press('Space')
    self.wait_for(lambda: any(r.get('status') in (200, 201) for r, _, _ in self.spin_requests_since(start)), seconds=8)
    self.wait_for_canvas_settled(max_seconds=5, stable_checks=2)
    shot = self.screenshot('ux-001-slam-stop')
    bodies = [b for r, _, b in self.spin_requests_since(start) if r.get('status') in (200, 201) and isinstance(b, dict)]
    logical = self._count_logical_spins(bodies)
    self.rounds_executed += logical
    if logical == 1:
        self.record_scenario('UX-001', 'LIVE', 'PASS', 'Slam-stop settled cleanly with exactly 1 logical spin (no duplicate charge)', shot)
    elif logical == 0:
        self.record_scenario('UX-001', 'LIVE', 'BLOCKED', 'No spin response observed during slam-stop check', shot)
    else:
        self.record_scenario('UX-001', 'LIVE', 'FAIL', f'Slam-stop triggered {logical} logical spins instead of 1', shot)


def test_bonus_hunt(self, max_spins=20, reserve_rounds=5):
    """BONUS-HUNT: Spin up to max_spins rounds while reserving at least reserve_rounds for end-of-suite checks."""
    if any(sc.get('id') == 'BONUS-TRIGGER' and sc.get('status') == 'PASS' for sc in self.summary['scenarios']):
        return
    hunt_cap = max(0, self.max_rounds - max(0, int(reserve_rounds)))
    triggered = False
    consecutive_misses = 0
    hunt_spins_done = 0
    for i in range(1, max_spins + 1):
        if self.rounds_executed >= hunt_cap:
            break
        res = self.run_spin_test(f'bonus-hunt-{i}', click_count=1)
        hunt_spins_done += 1
        if not res:
            consecutive_misses += 1
            if consecutive_misses >= 2:
                self.record_scenario('BONUS-TRIGGER', 'LIVE', 'BLOCKED', f'Stopped bonus hunt early after {consecutive_misses} unresponsive spins (UI modal may be blocking)')
                return
            continue
        consecutive_misses = 0
        last = res[-1]
        fs_left = (last.get('Balance') or {}).get('RoundsLeftAfter', last.get('freeSpins', 0))
        is_fs = (last.get('Ticket') or {}).get('IsFreeRound', False)
        if (isinstance(fs_left, int) and fs_left > 0) or is_fs:
            triggered = True
            self.record_scenario('BONUS-TRIGGER', 'LIVE', 'PASS', f'Bonus triggered on hunt spin {i}', f'bonus-hunt-{i}-settled.png')
            bonus_start_xy = self.resolve_coord('bonus_start')
            if bonus_start_xy:
                self.wait_for_canvas_settled(max_seconds=3)
                self.click_coord(*bonus_start_xy)
                self.wait_for_canvas_settled(max_seconds=3)
            # Play through free spins until RoundsLeftAfter / freeSpins reaches 0
            spin_ep = (self.profile.get('endpoints') or {}).get('spin')
            for fs_idx in range(1, (fs_left if isinstance(fs_left, int) and fs_left > 0 else 15) + 1):
                if self.rounds_executed >= hunt_cap:
                    break
                # Check if auto-free-spin already fired; otherwise trigger spin
                fs_start = self.mark(f'bonus-free-spin-{fs_idx}')
                if not self.wait_for(lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(fs_start)), seconds=5):
                    spin_xy = self.resolve_coord('spin')
                    if spin_xy:
                        self.click_coord(*spin_xy)
                    elif self.profile.get('use_space_spin', False):
                        self.page.keyboard.press('Space')
                    self.wait_for(lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(fs_start)), seconds=12)
                self.wait_for_canvas_settled(max_seconds=6)
                reqs = self.spin_requests_since(fs_start)
                acc = [b for r, _, b in reqs if r.get('status') in (200, 201) and isinstance(b, dict)]
                self.rounds_executed += len(acc)
                cur_left = (acc[-1].get('Balance') or {}).get('RoundsLeftAfter', acc[-1].get('freeSpins', 0)) if acc else 0
                if cur_left == 0:
                    break
            self.screenshot('bonus-summary')
            cont_xy = self.resolve_coord('bonus_continue') or self.resolve_coord('bonus_start')
            if cont_xy:
                self.wait_for_canvas_settled(max_seconds=3)
                self.click_coord(*cont_xy)
                self.wait_for_canvas_settled(max_seconds=3)
            self.screenshot('bonus-completed')
            break
    if not triggered:
        self.record_scenario(
            'BONUS-TRIGGER',
            'LIVE',
            'NOT_OBSERVED',
            f'No natural bonus/free spins triggered within {hunt_spins_done}/{max_spins} bonus-hunt spins (normal RNG variance)',
        )
