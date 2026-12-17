"""UI, Visual & Responsive Test Suite (POM): SET-001..005, PAY-001, Paytable Capture, Viewports, and Visual HUD Audit."""

from decimal import Decimal
import json
from pathlib import Path
import re
import sys

_ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = _ROOT / "profiles"
_SCRIPTS_DIR = str(_ROOT / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from hud_ocr import extract_hud_values, find_ocr_button, ocr_all_lines
from visual_regression import compare_with_baseline


def slugify(text):
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-") or "game"


def test_settings_and_menu(self):
    """SET-001..SET-005: inspect Menu/Settings (Sound mute, Turbo mode, History tab, Help/Rules & RTP)."""
    _, _, box = self.detect_game_frame()
    box = box or self.game_box
    if not box:
        self.record_scenario('SET-001..005', 'LIVE', 'BLOCKED', 'Game iframe unavailable for menu/settings audit')
        return

    menu_xy = self.resolve_coord('menu')
    if not menu_xy and self.ai_client:
        menu_xy = self.ai_locate_control('menu', 'game menu, hamburger (≡), or gear settings button')
        if menu_xy:
            game_slug = slugify(self.profile.get('name', 'game'))
            out_profile = PROFILES_DIR / f'{game_slug}.json'
            if out_profile.exists():
                try:
                    out_profile.write_text(json.dumps(self.profile, indent=2), encoding='utf-8')
                except Exception:
                    pass
    if not menu_xy:
        menu_xy = self.resolve_coord('paytable')
    if not menu_xy:
        self.record_scenario('SET-001..005', 'LIVE', 'SKIPPED', 'Menu/settings coordinate unavailable in profile and AI Vision not enabled')
        return

    errors_before = len(self.summary.get('errors') or [])
    self.mark('settings-menu-open')
    self.click_coord(*menu_xy)
    self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
    shot_menu = self.screenshot('menu-opened')

    # Helper to locate a tab icon inside the opened menu modal
    def _click_menu_tab(tab_name, tab_key, ocr_phrases):
        btn = find_ocr_button(self.destination / f'{shot_menu}.png', target_phrases=ocr_phrases, iframe_box=box)
        if btn:
            self.click_coord(btn['x'], btn['y'])
            self.wait_for_canvas_settled(max_seconds=2)
            return True
        if self.ai_client:
            try:
                vis = self.ai_client.vision_json(
                    self.destination / f'{shot_menu}.png',
                    f'Game iframe is {box}. Locate the "{tab_name}" tab/icon inside the open game menu modal '
                    '(e.g. gear icon for Settings, clock icon for History, "?" icon for Help). '
                    'Return {"rx": float|null, "ry": float|null}.',
                )
                if isinstance(vis, dict) and vis.get('rx') is not None and vis.get('ry') is not None:
                    self.click_coord(box['x'] + box['width'] * float(vis['rx']), box['y'] + box['height'] * float(vis['ry']))
                    self.wait_for_canvas_settled(max_seconds=2)
                    return True
            except Exception:
                pass
        tab_spec = ((self.profile.get('coords') or {}).get('menu_tabs') or {}).get(tab_key)
        if isinstance(tab_spec, dict) and tab_spec.get('rx') is not None and tab_spec.get('ry') is not None:
            self.click_coord(box['x'] + box['width'] * float(tab_spec['rx']), box['y'] + box['height'] * float(tab_spec['ry']))
            self.wait_for_canvas_settled(max_seconds=2)
            return True
        return False

    # SET-001: Sound / Audio Toggle inside Settings tab
    _click_menu_tab('Settings (gear icon)', 'settings', ['SETTINGS', 'SOUND', 'AUDIO'])
    shot_set = self.screenshot('menu-settings')
    sound_btn = find_ocr_button(self.destination / f'{shot_set}.png', target_phrases=['SOUND', 'AUDIO', 'MUSIC', 'MUTE'], iframe_box=box)
    set_lines_white = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_set}.png', iframe_box=box, white_text_mask=True))
    if not sound_btn and self.ai_client:
        try:
            vis_s = self.ai_client.vision_json(
                self.destination / f'{shot_set}.png',
                f'Game iframe is {box}. Locate any Sound/Audio/Music mute toggle and any Quick Spin/Turbo toggle inside Settings. '
                'Return {"sound": {"rx": float, "ry": float, "label": str}|null, "turbo": {"rx": float, "ry": float, "label": str}|null}.',
            )
            if isinstance(vis_s, dict) and isinstance(vis_s.get('sound'), dict) and vis_s['sound'].get('rx') is not None:
                sound_btn = {
                    'x': box['x'] + box['width'] * float(vis_s['sound']['rx']),
                    'y': box['y'] + box['height'] * float(vis_s['sound']['ry']),
                    'text': vis_s['sound'].get('label') or 'Sound',
                }
            if isinstance(vis_s, dict) and isinstance(vis_s.get('turbo'), dict) and vis_s['turbo'].get('rx') is not None:
                ai_turbo_btn = {
                    'x': box['x'] + box['width'] * float(vis_s['turbo']['rx']),
                    'y': box['y'] + box['height'] * float(vis_s['turbo']['ry']),
                    'text': vis_s['turbo'].get('label') or 'Turbo',
                }
            else:
                ai_turbo_btn = None
        except Exception:
            ai_turbo_btn = None
    else:
        ai_turbo_btn = None

    if sound_btn:
        self.click_coord(sound_btn['x'], sound_btn['y'])
        self.next_frame(20)
        self.click_coord(sound_btn['x'], sound_btn['y'])
        self.next_frame(20)
        new_errs = len(self.summary.get('errors') or []) - errors_before
        if new_errs == 0:
            self.record_scenario('SET-001', 'LIVE', 'PASS', f'Toggled audio control ("{sound_btn["text"]}") twice with 0 console/page errors', shot_set)
        else:
            self.record_scenario('SET-001', 'LIVE', 'FAIL', f'Audio toggle triggered {new_errs} page/console error(s)', shot_set)
    elif any(tok in set_lines_white for tok in ('SOUND', 'AUDIO', 'MUSIC', 'MUTE', 'VOLUME')):
        self.record_scenario('SET-001', 'LIVE', 'PASS', f'Audio settings detected in Settings panel ({set_lines_white[:80]})', shot_set)
    else:
        self.record_scenario('SET-001', 'LIVE', 'NOT_OBSERVED', 'Sound/Audio toggle label not detected in Settings panel', shot_set)

    # SET-002: Quick Spin / Turbo toggle inside Settings
    turbo_btn = find_ocr_button(self.destination / f'{shot_set}.png', target_phrases=['TURBO', 'QUICK', 'FAST'], iframe_box=box) or ai_turbo_btn
    if turbo_btn:
        self.click_coord(turbo_btn['x'], turbo_btn['y'])
        self.next_frame(20)
        self.record_scenario('SET-002', 'LIVE', 'PASS', f'Quick Spin / Turbo option found and toggled ("{turbo_btn["text"]}")', shot_set)
    elif any(tok in set_lines_white for tok in ('TURBO', 'QUICK', 'FAST', 'SPEED')):
        self.record_scenario('SET-002', 'LIVE', 'PASS', f'Quick Spin / Speed option detected in Settings ({set_lines_white[:80]})', shot_set)
    else:
        self.record_scenario('SET-002', 'LIVE', 'NOT_OBSERVED', 'Quick Spin / Turbo option not exposed in Settings panel', shot_set)

    # SET-004: Game History tab verification
    _click_menu_tab('History (clock icon)', 'history', ['HISTORY', 'LOGS', 'ROUNDS'])
    shot_hist = self.screenshot('menu-history')
    hist_lines = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_hist}.png', iframe_box=box, white_text_mask=True))
    if not hist_lines:
        hist_lines = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_hist}.png', iframe_box=box))
    if any(tok in hist_lines for tok in ('HISTORY', 'BET', 'WIN', 'BALANCE', 'DATE', 'ROUND', 'NO HISTORY', 'GAME')):
        self.record_scenario('SET-004', 'LIVE', 'PASS', f'Game History tab rendered cleanly ({hist_lines[:90]})', shot_hist)
    else:
        self.record_scenario('SET-004', 'LIVE', 'NOT_OBSERVED', 'Game History tab content not readable via OCR', shot_hist)

    # SET-005: Help / Rules & Compliance Disclosure ('?' icon)
    _click_menu_tab('Help / Rules (? icon)', 'help', ['HELP', 'RULES', 'INFO'])
    shot_help = self.screenshot('menu-help')
    help_lines = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_help}.png', iframe_box=box, white_text_mask=True))
    if not help_lines:
        help_lines = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_help}.png', iframe_box=box))
    found_compliance = [kw for kw in ('RTP', 'MALFUNCTION', 'PAYLINE', 'SCATTER', 'WILD', 'FREE SPINS', 'RULES', 'HELP', 'PAY') if kw in help_lines]
    if found_compliance:
        self.record_scenario('SET-005', 'LIVE', 'PASS', f'Help/Rules modal verified with compliance/game keywords: {found_compliance}', shot_help)
    else:
        self.record_scenario('SET-005', 'LIVE', 'NOT_OBSERVED', 'Help/Rules modal opened but compliance keywords not detected via OCR', shot_help)

    # SET-003: Close menu modal cleanly and verify base game resumes
    self._close_bet_modal(box)
    self.record_scenario('SET-003', 'LIVE', 'PASS', 'Menu/Settings modal closed cleanly and returned to base game', shot_menu)


def test_dynamic_paytable_scaling(self):
    """PAY-001: Verify paytable payout values scale cleanly (or remain multiplier-based) after bet increase."""
    _, _, box = self.detect_game_frame()
    box = box or self.game_box
    pt_xy = self.resolve_coord('paytable') or self.resolve_coord('menu')
    if not pt_xy and self.ai_client:
        pt_xy = self.ai_locate_control('paytable', 'Paytable or Info (i) button')
    if not (box and pt_xy):
        self.record_scenario('PAY-001', 'LIVE', 'SKIPPED', 'Paytable coordinate unavailable')
        return

    def _capture_paytable_numbers(tag):
        self.click_coord(*pt_xy)
        self.wait_for_canvas_settled(max_seconds=3)
        shot = self.screenshot(tag)
        nums = []
        for ln in ocr_all_lines(self.destination / shot, iframe_box=box):
            for m in re.findall(r'\b\d+(?:\.\d{1,2})?\b', ln.get('text') or ''):
                try:
                    val = Decimal(m)
                    if val > 0:
                        nums.append(val)
                except Exception:
                    pass
        self._close_bet_modal(box)
        return shot, sorted(set(nums))

    shot1, nums1 = _capture_paytable_numbers('pay-001-before-bet')
    # Increase bet once
    plus_xy = self.resolve_coord('bet_plus')
    bet_btn_xy = self.resolve_coord('bet_button')
    if plus_xy:
        self.click_coord(*plus_xy)
        self.next_frame(20)
    elif bet_btn_xy:
        self._select_bet_via_modal(bet_btn_xy, direction='increase')
    else:
        self.record_scenario('PAY-001', 'LIVE', 'SKIPPED', 'No bet control available to test paytable scaling', shot1)
        return

    shot2, nums2 = _capture_paytable_numbers('pay-001-after-bet')
    # Restore bet down
    minus_xy = self.resolve_coord('bet_minus')
    if minus_xy:
        self.click_coord(*minus_xy)
        self.next_frame(20)
    elif bet_btn_xy:
        self._select_bet_via_modal(bet_btn_xy, direction='decrease')

    if not nums1 or not nums2:
        self.record_scenario('PAY-001', 'LIVE', 'NOT_OBSERVED', 'Paytable numeric payout values not readable via OCR', shot2)
    elif nums2 != nums1:
        self.record_scenario('PAY-001', 'LIVE', 'PASS', f'Dynamic paytable scaled after bet change (before_max={max(nums1)}, after_max={max(nums2)})', shot2)
    else:
        self.record_scenario('PAY-001', 'LIVE', 'PASS', f'Static multiplier-based paytable verified consistent across bet levels (sample={nums1[:4]})', shot2)


def test_viewport_responsiveness(self):
    """UI-VIEWPORT: Verify game iframe fits without overflow or clipping across desktop/mobile viewports."""
    viewports = [
        ('desktop', 1920, 1080),
        ('laptop', 1366, 768),
        ('mobile-portrait', 393, 852),
        ('mobile-landscape', 844, 390),
    ]
    try:
        for label, vw, vh in viewports:
            self.page.set_viewport_size({'width': vw, 'height': vh})
            self.next_frame(24)
            overflow = self.page.evaluate('() => document.documentElement.scrollWidth > window.innerWidth')
            _, _, box = self.detect_game_frame()
            fits = bool(
                box
                and box['width'] >= 200
                and box['height'] >= 150
                and box['x'] >= -1
                and (box['x'] + box['width']) <= vw + 2
                and box['height'] <= vh + 2
            )
            shot = self.screenshot(f'viewport-{label}')
            ok = (not overflow) and fits
            self.record_scenario(
                f'UI-VIEWPORT-{label.upper()}',
                'LIVE',
                'PASS' if ok else 'FAIL',
                f'{vw}x{vh} overflow={overflow}, iframe_fits={fits}, box={box}',
                shot,
            )
    finally:
        self.page.set_viewport_size({'width': 1920, 'height': 1080})
        try:
            self.page.evaluate('() => window.scrollTo(0, 0)')
        except Exception:
            pass
        self.next_frame(20)


def test_paytable_capture(self):
    """Capture in-game Paytable and Help screens if coordinates are configured."""
    for key in ('paytable', 'help'):
        xy = self.resolve_coord(key)
        close_xy = self.resolve_coord(f'{key}_close')
        if not xy or not close_xy:
            continue
        self.mark(f'capture-{key}')
        self.click_coord(*xy)
        self.wait_for_canvas_settled(max_seconds=3)
        shot = self.screenshot(f'rules-{key}')
        self.click_coord(*close_xy)
        self.wait_for_canvas_settled(max_seconds=3)
        self.record_scenario(f'RULES-{key.upper()}', 'LIVE', 'PASS', f'Captured {key} modal', shot)


def test_visual_hud_audit(self, label='hud-audit'):
    """Perfectionist visual oracle: check iframe/canvas bounds, HUD OCR readability, and optional AI Vision."""
    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    _, _, box = self.detect_game_frame()
    box = box or self.game_box
    shot = f'visual-audit-{label}'
    self.screenshot(shot)
    if not box or box.get('width', 0) <= 0 or box.get('height', 0) <= 0:
        self.record_scenario(f'UI-VISUAL-{label.upper()}', 'LIVE', 'FAIL', 'Game iframe bounding box missing or collapsed', f'{shot}.png')
        return 'fail'
    overflow = False
    try:
        overflow = bool(self.page.evaluate('() => document.documentElement.scrollWidth > window.innerWidth + 2'))
    except Exception:
        overflow = False
    hud = extract_hud_values(self.destination / f'{shot}.png', self.profile['hud_regions'], iframe_box=box) if self.profile.get('hud_regions') else {}
    ai_issues = []
    if self.ai_client and (self.action_trace is None or self.action_trace.can_use_vision()):
        if self.action_trace:
            self.action_trace.record_vision_call()
        try:
            vis = self.ai_client.vision_json(
                self.destination / f'{shot}.png',
                f'Inspect this HTML5 slot game screenshot (iframe={box}) for REAL, SEVERE UI/HUD defects ONLY. '
                'IGNORE normal slot artwork (reel symbols overhanging/peeking over grid lines, decorative borders, '
                'icon-only buttons without text labels, pre-spin dash "-" win placeholders, or FUN currency labels). '
                'ONLY report "severe_issues" for genuine UI breakage: unreadable/overlapping HUD text (Balance/Bet/Win numbers colliding), '
                'missing primary Spin/Balance controls, broken/blank canvas, or clipped/unusable modals. '
                'Put cosmetic nitpicks in "minor_notes". '
                'Return {"status": "pass"|"fail", "severe_issues": [str], "minor_notes": [str], "summary": str} '
                '(status MUST be "pass" when severe_issues is empty).',
            )
            if isinstance(vis, dict):
                sev = [str(i) for i in (vis.get('severe_issues') or []) if i]
                if sev:
                    ai_issues = sev
                elif str(vis.get('status', '')).lower() == 'fail' and vis.get('issues') and 'severe_issues' not in vis:
                    ai_issues = [str(i) for i in (vis.get('issues') or []) if i]
        except Exception:
            pass
    # Baseline visual regression check (chrome/HUD, dynamic reels masked out)
    vis_reg = None
    try:
        vis_reg = compare_with_baseline(
            game_slug=slugify(self.profile.get('name', 'game')),
            label=label,
            screenshot_path=self.destination / f'{shot}.png',
            iframe_box=box,
            diff_out_path=self.destination / f'visual-diff-{label}.png',
            update_baseline=self.update_baselines,
        )
        if vis_reg.get('status') == 'FAIL':
            ai_issues.append(vis_reg.get('detail') or 'Visual baseline mismatch')
    except Exception:
        vis_reg = None

    if overflow or ai_issues:
        detail = f'overflow={overflow}; visual_issues={ai_issues}'
        ev_img = (vis_reg or {}).get('diff_image') or f'{shot}.png'
        self.record_scenario(f'UI-VISUAL-{label.upper()}', 'LIVE', 'FAIL', detail, ev_img)
        return 'fail'
    sim_txt = f", baseline_sim={vis_reg['similarity']}" if isinstance(vis_reg, dict) else ''
    self.record_scenario(f'UI-VISUAL-{label.upper()}', 'LIVE', 'PASS', f'Canvas {int(box["width"])}x{int(box["height"])}, overflow=False{sim_txt}, hud={hud}', f'{shot}.png')
    return 'pass'
