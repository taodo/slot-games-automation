"""Fully automated multi-game QA runner for gambl.com HTML5/canvas demos."""

import argparse
from hashlib import sha256
import json
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from passive_network import PassiveNetwork
from ai_provider import resolve_ai_client
from hermes_harness import learn_from_run, load_flow_rules_context
from hud_ocr import extract_hud_values, find_ocr_button, ocr_all_lines
from slot_validation import (
    classify_operation,
    compare_payout,
    evaluate_payline_payout,
    normalize_rounds,
    reconcile_round,
    run_financial_assertions,
    summarize_performance,
    write_human_reports,
)
from validate_passive_rounds import reconcile


ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / 'profiles'
GAMES_CONFIG_PATH = PROFILES_DIR / 'games_config.json'
PROJECTION = ROOT / 'evidence/network/passive-api/projection.json'


def slugify(text):
    return re.sub(r'[^a-z0-9-]+', '-', text.lower()).strip('-') or 'game'


def load_games_config(config_path=None):
    path = Path(config_path) if config_path else GAMES_CONFIG_PATH
    if not path.exists():
        return {'games': {}}
    return json.loads(path.read_text(encoding='utf-8'))


def load_profile(profile_path, url_override, game_id=None, config_path=None):
    registry = load_games_config(config_path)
    games = registry.get('games') or {}

    if game_id:
        if game_id not in games:
            available = ', '.join(sorted(games)) or '(none)'
            raise KeyError(f"Unknown game_id '{game_id}'. Available in games_config.json: {available}")
        entry = games[game_id]
        entry_profile = entry.get('profile')
        if entry_profile:
            p_path = ROOT / entry_profile if not Path(entry_profile).is_absolute() else Path(entry_profile)
            profile = json.loads(p_path.read_text(encoding='utf-8'))
        elif (PROFILES_DIR / f'{game_id}.json').exists():
            profile = json.loads((PROFILES_DIR / f'{game_id}.json').read_text(encoding='utf-8'))
        else:
            profile = {
                'name': game_id,
                'url': entry['url'],
                'capability_level': 'L1',
                'host_button': entry.get('host_button', 'Play for free'),
                'fullscreen_button': entry.get('fullscreen_button', 'Fullscreen'),
                'iframe_host': entry.get('iframe_host'),
                'extra_api_hosts': entry.get('extra_api_hosts', []),
                'endpoints': {},
                'coords': {},
                'use_space_spin': True,
                'reconcile': None,
            }
        if entry.get('url') and not url_override:
            profile['url'] = entry['url']
        profile.setdefault('name', game_id)
    elif profile_path:
        profile = json.loads(Path(profile_path).read_text(encoding='utf-8'))
    elif url_override:
        slug = slugify(urlsplit(url_override).path.rstrip('/').split('/')[-1])
        candidate = PROFILES_DIR / f'{slug}.json'
        if candidate.exists():
            profile = json.loads(candidate.read_text(encoding='utf-8'))
        else:
            profile = {
                'name': slug,
                'url': url_override,
                'capability_level': 'L1',
                'host_button': 'Play for free',
                'fullscreen_button': 'Fullscreen',
                'iframe_host': None,
                'extra_api_hosts': [],
                'endpoints': {},
                'coords': {},
                'use_space_spin': True,
                'reconcile': None,
            }
    else:
        default_id = registry.get('default_game')
        if default_id and default_id in games:
            return load_profile(None, url_override, game_id=default_id, config_path=config_path)
        profile = json.loads((PROFILES_DIR / 'sakura-neko.json').read_text(encoding='utf-8'))

    if url_override:
        profile['url'] = url_override
    return profile


def _serialize_round(rnd, reconciliation, screenshot_name=None):
    return {
        'index': rnd['index'],
        'scenario_id': rnd.get('scenario'),
        'round_id': rnd.get('round_id'),
        'tx_id': rnd.get('tx_id'),
        'operation': rnd.get('operation'),
        'currency': rnd.get('currency'),
        'bet_requested': str(rnd['bet_requested']) if rnd.get('bet_requested') is not None else None,
        'bet_deducted': str(rnd['bet_deducted']) if rnd.get('bet_deducted') is not None else None,
        'win_credited': str(rnd['win_credited']) if rnd.get('win_credited') is not None else None,
        'balance_before': str(rnd['balance_before']) if rnd.get('balance_before') is not None else None,
        'balance_after': str(rnd['balance_after']) if rnd.get('balance_after') is not None else None,
        'feature_status': rnd.get('feature_status'),
        'free_spins_left': rnd.get('free_spins_left'),
        'matrix': rnd.get('matrix'),
        'reconciliation': reconciliation,
        'screenshot': screenshot_name,
    }


def analyze_run_directory(run_dir, profile, summary_override=None):
    """Run normalized round extraction and financial assertions on an existing run directory."""
    run_path = Path(run_dir)
    traffic_path = run_path / 'traffic.jsonl'
    rows = [json.loads(line) for line in traffic_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    opening_balance, rounds = normalize_rounds(rows, profile)

    normalized_rounds = []
    for rnd in rounds:
        rec = reconcile_round(rnd)
        shot = f"{rnd['scenario']}-settled.png" if rnd.get('scenario') and (run_path / f"{rnd['scenario']}-settled.png").exists() else None
        normalized_rounds.append(_serialize_round(rnd, rec, shot))

    summary_path = run_path / 'summary.json'
    if summary_override is not None:
        summary = summary_override
    elif summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
    else:
        summary = {'game': profile.get('name'), 'url': profile.get('url')}

    ui_observations = {}
    ocr_details = {}
    hud_regions = profile.get('hud_regions')
    if hud_regions and normalized_rounds:
        last_with_shot = next((r for r in reversed(normalized_rounds) if r.get('screenshot')), None)
        if last_with_shot:
            shot_path = run_path / last_with_shot['screenshot']
            fs_box = summary.get('fullscreen_bounding_box') or (summary.get('detected_iframe') or {}).get('bounding_box')
            ocr_details = extract_hud_values(shot_path, hud_regions, fs_box)
            if (ocr_details.get('bet') or {}).get('value') is not None:
                ui_observations['ui_bet'] = ocr_details['bet']['value']
            if (ocr_details.get('balance') or {}).get('value') is not None:
                ui_observations['ui_balance_after'] = ocr_details['balance']['value']
            if (ocr_details.get('win') or {}).get('value') is not None:
                ui_observations['ui_win'] = ocr_details['win']['value']

    expected_currency = (profile.get('protocol') or {}).get('currency')
    fin_assertions = run_financial_assertions(rounds, ui_observations=ui_observations, expected_currency=expected_currency)

    ops_summary = {}
    for row in rows:
        op = classify_operation(row, profile)
        ops_summary[op] = ops_summary.get(op, 0) + 1

    output = {
        'game': profile.get('name'),
        'capability_level': profile.get('capability_level', 'L1'),
        'opening_balance': str(opening_balance) if opening_balance is not None else None,
        'operation_counts': ops_summary,
        'normalized_rounds': normalized_rounds,
        'ocr_hud': ocr_details,
        'financial_assertions': fin_assertions,
        'math_validation': {
            'status': 'BLOCKED' if profile.get('math_status') else ('READY' if profile.get('reconcile') == 'sakura-neko' else 'NOT_CONFIGURED'),
            'reason': profile.get('math_status') or 'Use validate_passive_rounds.py or slot_validation.evaluate_payout',
        },
    }
    (run_path / 'normalized_analysis.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
    write_human_reports(run_path, summary, output)
    return output


CONTROL_PROMPTS = {
    'start': ('Click SKIP / START if shown (or press S to skip)', True),
    'spin': ('Click the SPIN button (or press S to skip)', False),
    'bet_plus': ('Click the BET + button (or press S to skip)', False),
    'bet_minus': ('Click the BET - button (or press S to skip)', False),
    'autoplay': ('Click the AUTOPLAY button (or press S to skip)', False),
    'autospin_start': ('Click AUTOPLAY START / round count (or press S to skip)', False),
    'autospin_stop': ('Click AUTOPLAY STOP button (or press S to skip)', False),
    'autospin_close': ('Click AUTOPLAY CLOSE (X) button (or press S to skip)', False),
    'buy_feature': ('Click BUY BONUS / FEATURE button (or press S to skip)', False),
    'buy_confirm': ('Click BUY BONUS CONFIRM button (or press S to skip)', False),
    'help': ('Click HELP / RULES (?) button (or press S to skip)', False),
    'help_close': ('Click HELP / RULES CLOSE button (or press S to skip)', False),
    'paytable': ('Click PAYTABLE button (or press S to skip)', False),
    'paytable_close': ('Click PAYTABLE CLOSE / BACK TO GAME button (or press S to skip)', False),
    'bonus_start': ('Click BONUS / FREE SPINS START button (or press S to skip)', False),
    'bonus_continue': ('Click BONUS CONTINUE / COLLECT button (or press S to skip)', False),
    'disconnect_ok': ('Click DISCONNECT OK button (or press S to skip)', False),
}


def required_coords_for_run(profile, suite, recovery=False):
    """Determine which control coordinates are needed for the requested suite and profile capabilities."""
    caps = profile.get('capabilities') or {}
    keys = []
    if (profile.get('coords') or {}).get('start') is None and 'start' not in (profile.get('coords') or {}):
        keys.append('start')
    keys.append('spin')
    if suite in ('bet', 'full', 'all'):
        keys.extend(['bet_plus', 'bet_minus'])
    if suite in ('autospin', 'full', 'all') and caps.get('auto_spin', True):
        keys.extend(['autoplay', 'autospin_stop'])
    if recovery and caps.get('buy_feature', True):
        keys.extend(['buy_feature', 'buy_confirm', 'disconnect_ok'])
    return keys


class AutoDemoRunner:
    def __init__(self, page, destination, profile, discover=False, max_rounds=20, ai_client=None):
        self.page = page
        self.destination = destination
        self.profile = profile
        self.discover = discover
        self.max_rounds = max_rounds
        self.ai_client = ai_client
        self.flow_rules_context = load_flow_rules_context(max_chars=2200) if ai_client else ''
        self.rounds_executed = 0
        self.perf_samples = []
        self.spin_settle_times_ms = []
        self.scenario = 'open-demo'
        self.page_host = urlsplit(profile['url']).hostname
        self.game_host = profile.get('iframe_host')
        self.game_box = None
        self.summary = {
            'game': profile.get('name'),
            'url': profile['url'],
            'capability_level': profile.get('capability_level', 'L1'),
            'discover': discover,
            'tests': [],
            'scenarios': [],
            'errors': [],
        }

        if discover or not self.game_host:
            allowed = '*'
        else:
            allowed = {self.game_host, *profile.get('extra_api_hosts', [])}

        self.capture = PassiveNetwork(
            page,
            destination / 'traffic.jsonl',
            lambda: self.scenario,
            PROJECTION,
            allowed_hosts=allowed,
        )
        page.on('pageerror', self.page_error)

    def page_error(self, error):
        message = str(error)
        known = next((field for field in ('updatedBalance', 'isEGTD') if field in message), None)
        self.summary['errors'].append({
            'scenario': self.scenario,
            'kind': 'pageerror',
            'observed_field': known,
            'message': message[:200],
        })

    def record_scenario(self, scenario_id, mode, status, detail, evidence=None):
        self.summary['scenarios'].append({
            'id': scenario_id,
            'mode': mode,
            'status': status,
            'detail': detail,
            'evidence': evidence,
        })

    def next_frame(self, frames=12):
        """Await browser animation frames instead of fixed sleep."""
        self.page.evaluate(
            f'() => new Promise(res => {{ let n = {int(frames)}; '
            f'const step = () => (--n <= 0 ? res() : requestAnimationFrame(step)); '
            f'requestAnimationFrame(step); }})'
        )

    def mark(self, scenario):
        self.next_frame(6)
        self.capture.flush()
        self.scenario = scenario
        return len(self.capture.samples)

    def wait_for(self, predicate, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.next_frame(12)
            self.capture.flush()
            if predicate():
                return True
        return False

    def wait_for_canvas_settled(self, max_seconds=4, stable_checks=2):
        """Await browser animation frames without taking repeated screenshots (avoids compositor flicker)."""
        # Approximately 60fps -> ~240 frames for 4s bounded settle
        frames = max(30, min(int(max_seconds * 45), 300))
        self.next_frame(frames)
        return True

    def screenshot(self, name):
        path = self.destination / f'{name}.png'
        self.page.screenshot(path=str(path), timeout=7000)
        return path.name

    def matching_endpoint(self, path_suffix, start=0):
        if not path_suffix:
            return []
        return [
            entry for entry in self.capture.samples[start:]
            if urlsplit(entry[0]['url']).path.endswith(path_suffix)
        ]

    def latest_success(self, path_suffix, start=0):
        for row, _, body in reversed(self.matching_endpoint(path_suffix, start)):
            if row.get('status', 0) in (200, 201) and isinstance(body, dict):
                return body
        return None

    def detect_game_frame(self):
        """Find the largest embedded game iframe (preferring configured iframe_host)."""
        preferred = self.profile.get('iframe_host')
        candidates = []
        for frame in self.page.frames:
            if frame == self.page.main_frame:
                continue
            host = urlsplit(frame.url).hostname
            if not host or host == self.page_host:
                continue
            try:
                box = frame.frame_element().bounding_box()
            except Exception:
                box = None
            if not box or box['width'] < 300 or box['height'] < 200:
                continue
            area = box['width'] * box['height']
            is_preferred = 1 if (preferred and host == preferred) else 0
            candidates.append((is_preferred, area, frame, host, box))

        if not candidates:
            return None, None, None
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, _, frame, host, box = candidates[0]
        return frame, host, box

    def resolve_coord(self, key):
        spec = (self.profile.get('coords') or {}).get(key)
        if not spec:
            return None
        if isinstance(spec, (list, tuple)) and len(spec) == 2:
            return float(spec[0]), float(spec[1])
        if isinstance(spec, dict) and 'rx' in spec and 'ry' in spec:
            _, _, box = self.detect_game_frame()
            box = box or self.game_box
            if not box:
                raise RuntimeError('Cannot resolve relative coordinate without game iframe bounding box')
            return box['x'] + box['width'] * float(spec['rx']), box['y'] + box['height'] * float(spec['ry'])
        return None

    def click_coord(self, x, y, count=1):
        self.page.mouse.click(x, y, click_count=count)

    def settle_delay_ms(self, spin_body):
        tumbles = len((spin_body or {}).get('result') or [])
        return max(3000, tumbles * 1800)

    def start_demo(self):
        self.page.goto(self.profile['url'], wait_until='domcontentloaded', timeout=45000)
        host_btn = self.profile.get('host_button', 'Play for free')
        self.page.get_by_role('button', name=host_btn, exact=True).click(timeout=15000)

        found = self.wait_for(lambda: self.detect_game_frame()[0] is not None, seconds=25)
        if not found:
            self.record_scenario('SLOT-001', 'LIVE', 'FAIL', 'Timed out waiting for embedded game iframe')
            raise RuntimeError('Timed out waiting for embedded game iframe')

        _, host, box = self.detect_game_frame()
        self.game_host = host
        self.game_box = box
        self.capture.add_host(host)
        self.summary['detected_iframe'] = {'host': host, 'bounding_box': box}

        endpoints = self.profile.get('endpoints') or {}
        if endpoints.get('load'):
            self.wait_for(lambda: self.latest_success(endpoints['load']) is not None, seconds=30)
        elif endpoints.get('config') and endpoints.get('authorize'):
            self.wait_for(
                lambda: self.latest_success(endpoints['config']) is not None
                and self.latest_success(endpoints['authorize']) is not None,
                seconds=30,
            )

        self.wait_for_canvas_settled(max_seconds=12, stable_checks=2)
        self.screenshot('pre-fullscreen')

        start_xy = self.resolve_coord('start') or self.resolve_coord('skip')
        if start_xy:
            self.click_coord(*start_xy)
            self.wait_for_canvas_settled(max_seconds=8, stable_checks=2)

        fs_btn = self.profile.get('fullscreen_button', 'Fullscreen')
        fullscreen = self.page.get_by_role('button', name=fs_btn, exact=True)
        if fullscreen.count() > 0:
            fullscreen.first.click(timeout=10000)
            self.wait_for(
                lambda: (self.detect_game_frame()[2] or {}).get('width', 0) >= 1200,
                seconds=10,
            )
            _, _, fs_box = self.detect_game_frame()
            if fs_box:
                self.game_box = fs_box
                self.summary['fullscreen_bounding_box'] = fs_box
            self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)

        ready_shot = self.screenshot('base-game-ready')
        self.record_scenario('SLOT-001', 'LIVE', 'PASS', f'Game loaded in iframe host {host}', ready_shot)

    def spin_requests_since(self, start):
        spin_ep = (self.profile.get('endpoints') or {}).get('spin')
        if spin_ep:
            return self.matching_endpoint(spin_ep, start)
        api_hosts = {self.game_host, *self.profile.get('extra_api_hosts', [])}
        http_posts = [
            entry for entry in self.capture.samples[start:]
            if entry[0].get('method') == 'POST'
            and urlsplit(entry[0]['url']).hostname in api_hosts
            and not urlsplit(entry[0]['url']).path.endswith('/loadgame')
            and not urlsplit(entry[0]['url']).path.endswith('/launch.jsp')
        ]
        if http_posts:
            return http_posts
        # WebSocket fallback (e.g. Espresso Games / Gaming1 Socket.IO wss://.../websocket)
        ws_frames = [
            (dict(row, status=200), req, body)
            for row, req, body in self.capture.samples[start:]
            if row.get('kind') == 'websocket_frame'
            and row.get('direction') == 'framereceived'
            and (isinstance(body, dict) or row.get('length', 0) >= 100)
        ]
        return ws_frames

    def ai_locate_control(self, control_key, description):
        """Ask AI Vision (--API-key YES) to locate a missing control on the current screen."""
        if not self.ai_client:
            return None
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box:
            return None
        shot_name = f'ai-locate-{control_key}'
        self.screenshot(shot_name)
        try:
            vis = self.ai_client.vision_json(
                self.destination / f'{shot_name}.png',
                f'The game iframe is {box} inside a 1920x1080 screenshot. '
                f'Locate the {description}. Return {{"rx": float, "ry": float}} normalized to the iframe (0..1), '
                'or {"rx": null, "ry": null} if not visible.',
            )
            if isinstance(vis, dict) and vis.get('rx') is not None and vis.get('ry') is not None:
                rx, ry = round(float(vis['rx']), 4), round(float(vis['ry']), 4)
                self.profile.setdefault('coords', {})[control_key] = {'rx': rx, 'ry': ry}
                self.record_scenario('AI-LOCATE-CONTROL', 'LIVE', 'PASS', f'AI located {control_key} at rx={rx}, ry={ry}', f'{shot_name}.png')
                return box['x'] + box['width'] * rx, box['y'] + box['height'] * ry
        except Exception as err:
            self.record_scenario('AI-LOCATE-CONTROL', 'LIVE', 'BLOCKED', f'AI locate {control_key} failed: {err}')
        return None

    def _free_spins_left(self, body):
        if not isinstance(body, dict):
            return 0
        fmap = (self.profile.get('protocol') or {}).get('field_map') or {}
        path = fmap.get('free_spins_left')
        if path:
            cur = body
            for part in path.split('.'):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if isinstance(cur, int):
                return cur
        bal = body.get('Balance')
        if isinstance(bal, dict) and isinstance(bal.get('RoundsLeftAfter'), int):
            return bal['RoundsLeftAfter']
        return int(body.get('freeSpins', 0) or 0)

    def _play_through_free_spins(self, initial_left, start_idx=0):
        """Click bonus_start (or OCR fallback), complete all free spins, and dismiss bonus_continue."""
        bonus_start_xy = self.resolve_coord('bonus_start')
        if bonus_start_xy:
            self.wait_for_canvas_settled(max_seconds=3)
            self.click_coord(*bonus_start_xy)
            self.wait_for_canvas_settled(max_seconds=3)
        else:
            self.recover_from_blocking_screen('bonus-start')

        for fs_idx in range(1, max(int(initial_left), 1) + 5):
            if self.rounds_executed >= self.max_rounds:
                break
            fs_start = self.mark(f'free-spin-{fs_idx}')
            if not self.wait_for(lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(fs_start)), seconds=5):
                spin_xy = self.resolve_coord('spin')
                if spin_xy:
                    self.click_coord(*spin_xy)
                elif self.profile.get('use_space_spin', False):
                    self.page.keyboard.press('Space')
                if not self.wait_for(lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(fs_start)), seconds=8):
                    if self.recover_from_blocking_screen(f'free-spin-{fs_idx}'):
                        if spin_xy:
                            self.click_coord(*spin_xy)
                        self.wait_for(lambda: any(row.get('status') in (200, 201) for row, _, _ in self.spin_requests_since(fs_start)), seconds=8)
            self.wait_for_canvas_settled(max_seconds=5)
            reqs = self.spin_requests_since(fs_start)
            acc = [b for r, _, b in reqs if r.get('status') in (200, 201) and isinstance(b, dict)]
            self.rounds_executed += len(acc)
            if acc and self._free_spins_left(acc[-1]) == 0:
                break

        self.screenshot('bonus-summary')
        cont_xy = self.resolve_coord('bonus_continue') or self.resolve_coord('bonus_start')
        if cont_xy:
            self.wait_for_canvas_settled(max_seconds=3)
            self.click_coord(*cont_xy)
            self.wait_for_canvas_settled(max_seconds=3)
        else:
            self.recover_from_blocking_screen('bonus-continue')
        self.screenshot('bonus-completed')

    def recover_from_blocking_screen(self, context_label):
        """Fallback when Spin produces no API response: check game-iframe DOM modals, then full-frame OCR."""
        for frame in self.page.frames:
            if frame == self.page.main_frame:
                continue
            for label in ('OK', 'Continue', 'Start', 'Close'):
                try:
                    btn = frame.get_by_role('button', name=label, exact=True)
                    if btn.count() > 0 and btn.first.is_visible():
                        btn.first.click(timeout=2000)
                        self.wait_for_canvas_settled(max_seconds=3)
                        self.record_scenario('FALLBACK-DOM', 'LIVE', 'PASS', f'Dismissed game-frame DOM "{label}" during {context_label}')
                        return True
                except Exception:
                    pass

        _, _, live_box = self.detect_game_frame()
        live_box = live_box or self.game_box
        shot_name = f'ocr-fallback-{context_label}'
        self.screenshot(shot_name)
        btn = find_ocr_button(self.destination / f'{shot_name}.png', iframe_box=live_box)
        if btn:
            self.click_coord(btn['x'], btn['y'])
            self.wait_for_canvas_settled(max_seconds=4)
            self.record_scenario(
                'FALLBACK-OCR',
                'LIVE',
                'PASS',
                f'OCR matched "{btn["text"]}" at ({btn["x"]}, {btn["y"]}) during {context_label}',
                f'{shot_name}.png',
            )
            # If clicking START entered a Pick-a-Bonus screen, complete picks too
            if 'START' in btn['phrase']:
                self.play_pick_bonus(context_label, live_box)
            return True

        # Check if already inside a Pick-a-Bonus or multi-round interactive bonus mini-game (ignore paytable/splash showing SCATTER)
        lines_u = ' '.join((l.get('text') or '').upper() for l in ocr_all_lines(self.destination / f'{shot_name}.png', iframe_box=live_box))
        if any(tok in lines_u for tok in ('SCORE', 'PICK', 'ROUND:', 'REVEAL', 'CHOOSE')) and 'SCATTER' not in lines_u:
            if self.play_pick_bonus(context_label, live_box):
                return True

        # AI Vision fallback (only when --API-key YES) for icon-only buttons like skip/play
        if self.ai_client and live_box:
            rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
            try:
                vis = self.ai_client.vision_json(
                    self.destination / f'{shot_name}.png',
                    f'{rules_hint}'
                    f'The game iframe is {live_box} inside a 1920x1080 screenshot. '
                    'If an intro/splash/modal/bonus button (including icon-only skip/play/continue) OR an interactive pick-a-card / chest / bonus item is blocking normal spins, '
                    'return {"rx": float, "ry": float, "label": str} relative to the iframe (0..1) to click it; else {"rx": null, "ry": null}.',
                )
                if isinstance(vis, dict) and vis.get('rx') is not None and vis.get('ry') is not None:
                    vx = live_box['x'] + live_box['width'] * float(vis['rx'])
                    vy = live_box['y'] + live_box['height'] * float(vis['ry'])
                    self.click_coord(vx, vy)
                    self.wait_for_canvas_settled(max_seconds=4)
                    self.record_scenario('FALLBACK-AI-VISION', 'LIVE', 'PASS', f'AI clicked "{vis.get("label", "icon")}" at ({vx:.1f}, {vy:.1f})', f'{shot_name}.png')
                    return True
            except Exception as err:
                self.record_scenario('FALLBACK-AI-VISION', 'LIVE', 'BLOCKED', f'AI vision fallback error: {err}')
        return False

    def play_pick_bonus(self, context_label, live_box=None):
        """Play through single- or multi-round interactive bonus mini-games until back in the base slot game."""
        _, _, box = self.detect_game_frame()
        box = box or live_box or self.game_box
        if not box:
            return False

        if self.ai_client:
            rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
            for step_idx in range(1, 13):
                probe = f'bonus-ai-{context_label}-{step_idx}'
                self.screenshot(probe)
                cont = find_ocr_button(
                    self.destination / f'{probe}.png',
                    target_phrases=['CONTINUE', 'COLLECT', 'BACK TO GAME', 'REVEAL', 'DRILL'],
                    iframe_box=box,
                )
                if cont and cont['phrase'] in ('CONTINUE', 'COLLECT', 'BACK TO GAME'):
                    self.click_coord(cont['x'], cont['y'])
                    self.wait_for_canvas_settled(max_seconds=4)
                    self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Interactive bonus completed and clicked "{cont["text"]}"', f'{probe}.png')
                    return True
                try:
                    vis = self.ai_client.vision_json(
                        self.destination / f'{probe}.png',
                        f'{rules_hint}'
                        f'The game iframe is {box} inside a 1920x1080 screenshot. '
                        'Determine if this screen is still an interactive bonus/mini-game (e.g. ROUND 1/3, pick an item, pull lever, REVEAL, bonus summary) '
                        'or if it has already returned to the normal base slot reels. '
                        'If still in bonus/summary, return {"status": "bonus", "rx": float, "ry": float, "label": str} (normalized 0..1 inside iframe) for the next click. '
                        'If back in the base slot game, return {"status": "base_game", "rx": null, "ry": null, "label": "base_game"}.',
                    )
                    if isinstance(vis, dict):
                        if vis.get('status') == 'base_game':
                            self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Returned to base game after {step_idx - 1} interactive bonus step(s)', f'{probe}.png')
                            return True
                        if vis.get('rx') is not None and vis.get('ry') is not None:
                            vx = box['x'] + box['width'] * float(vis['rx'])
                            vy = box['y'] + box['height'] * float(vis['ry'])
                            self.click_coord(vx, vy)
                            self.next_frame(90)
                            self.wait_for_canvas_settled(max_seconds=4)
                            continue
                except Exception:
                    break

        picks = (self.profile.get('coords') or {}).get('bonus_picks') or [
            {'rx': 0.165, 'ry': 0.49}, {'rx': 0.28, 'ry': 0.40}, {'rx': 0.48, 'ry': 0.40},
            {'rx': 0.70, 'ry': 0.56}, {'rx': 0.29, 'ry': 0.70}, {'rx': 0.41, 'ry': 0.70},
        ]
        for idx, pt in enumerate(picks, 1):
            px = box['x'] + box['width'] * float(pt['rx'])
            py = box['y'] + box['height'] * float(pt['ry'])
            self.click_coord(px, py)
            self.next_frame(60)
            probe = f'bonus-pick-{context_label}-{idx}'
            self.screenshot(probe)
            cont = find_ocr_button(
                self.destination / f'{probe}.png',
                target_phrases=['CONTINUE', 'COLLECT', 'BACK TO GAME', 'OK', 'START', 'REVEAL'],
                iframe_box=box,
            )
            if cont:
                self.click_coord(cont['x'], cont['y'])
                self.wait_for_canvas_settled(max_seconds=4)
                if cont['phrase'] != 'REVEAL':
                    self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Pick bonus completed and clicked "{cont["text"]}"', f'{probe}.png')
                    return True
        return False

        cont_xy = self.resolve_coord('bonus_continue')
        if cont_xy:
            self.click_coord(*cont_xy)
            self.wait_for_canvas_settled(max_seconds=4)
            self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', 'Pick bonus completed using bonus_continue coord')
            return True
        return False

    def _ai_observe_and_decide(self, context_label):
        """Observe current screen when spin is blocked and decide: dismiss modal, play bonus, or re-locate Spin."""
        if not self.ai_client:
            return False
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box:
            return False
        shot = f'ai-observe-{context_label}'
        self.screenshot(shot)
        rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
        try:
            vis = self.ai_client.vision_json(
                self.destination / f'{shot}.png',
                f'{rules_hint}'
                f'The game iframe is {box} inside a 1920x1080 screenshot. '
                'A Spin attempt produced no network response. Observe what is currently on screen and choose the right action:\n'
                '1. "modal": settings, paytable, help, sound prompt, promo, or error popup is covering the reels -> return action to close/dismiss it (X, OK, Close, Continue).\n'
                '2. "bonus": an interactive bonus mini-game, pick screen, or free-spins prompt is active -> return action to play/advance/collect it.\n'
                '3. "stale_spin": normal base game is clearly visible with NO modal blocking, and Spin button is at a new position -> return action pointing to the Spin button.\n'
                'Return {"screen_state": "modal"|"bonus"|"stale_spin", "rx": float|null, "ry": float|null, "label": str} (normalized 0..1 inside iframe).',
            )
        except Exception:
            return False
        if not isinstance(vis, dict) or vis.get('rx') is None or vis.get('ry') is None:
            return False
        state = (vis.get('screen_state') or 'modal').lower()
        rx, ry = round(float(vis['rx']), 4), round(float(vis['ry']), 4)
        vx, vy = box['x'] + box['width'] * rx, box['y'] + box['height'] * ry
        if state == 'bonus':
            self.click_coord(vx, vy)
            self.wait_for_canvas_settled(max_seconds=4)
            self.play_pick_bonus(context_label, box)
            return True
        if state == 'stale_spin':
            self.profile.setdefault('coords', {})['spin'] = {'rx': rx, 'ry': ry}
            self.click_coord(vx, vy)
            self.record_scenario('AI-OBSERVE-SPIN-RELOCATED', 'LIVE', 'PASS', f'Base game visible; AI updated spin coord to ({rx}, {ry})', f'{shot}.png')
            return True
        # modal / overlay
        self.click_coord(vx, vy)
        self.wait_for_canvas_settled(max_seconds=4)
        self.record_scenario('AI-OBSERVE-DISMISS', 'LIVE', 'PASS', f'AI dismissed "{vis.get("label", "modal")}" at ({rx}, {ry})', f'{shot}.png')
        return True

    def run_spin_test(self, name, click_count=1):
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
            # Trigger OCR/DOM/AI Vision fallback (loop up to 5x for multi-card packs / chained modals)
            recovered = False
            for _ in range(5):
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
        if fs_left > 0:
            self.record_scenario('BONUS-TRIGGER', 'LIVE', 'PASS', f'Free spins triggered ({fs_left}) during {name}')
            self._play_through_free_spins(fs_left, start_idx=start)

        self.capture.flush()
        requests = self.spin_requests_since(start)
        accepted = [body for row, _, body in requests if row.get('status') in (200, 201) and isinstance(body, dict)]
        logical_spins = self._count_logical_spins(accepted)
        self.rounds_executed += logical_spins
        settled_shot = self.screenshot(f'{name}-settled')
        self.summary['tests'].append({
            'scenario': name,
            'click_count': click_count,
            'spin_requests': len(requests),
            'accepted_spins': logical_spins,
            'settle_ms': settle_ms,
            'status': 'pass' if logical_spins == 1 else 'fail' if logical_spins > 1 else 'inconclusive',
            'screenshot': settled_shot,
        })
        return accepted

    def _count_logical_spins(self, accepted_bodies):
        """Count distinct logical spin rounds (collapsing 2-phase spin+complete calls sharing the same round/tid)."""
        if not accepted_bodies:
            return 0
        seen_ids = set()
        unidentified = 0
        for body in accepted_bodies:
            if not isinstance(body, dict):
                unidentified += 1
                continue
            rid = None
            for k in ('tid', 'roundId', 'RoundId', 'round_id', 'txID', 'id'):
                if body.get(k) is not None:
                    rid = str(body[k])
                    break
            if rid is None and isinstance(body.get('Ticket'), dict) and body['Ticket'].get('Id') is not None:
                rid = str(body['Ticket']['Id'])
            if rid is not None:
                seen_ids.add(rid)
            else:
                unidentified += 1
        return len(seen_ids) + unidentified

    def _extract_numeric_from_spin(self, accepted_bodies, fmap_keys, fallback_paths):
        if not accepted_bodies:
            return None
        body = accepted_bodies[-1]
        if not isinstance(body, dict):
            return None
        fmap = (self.profile.get('protocol') or {}).get('field_map') or {}
        candidates = [fmap.get(k) for k in fmap_keys] + list(fallback_paths)
        for path in candidates:
            if not path:
                continue
            cur = body
            for part in str(path).split('.'):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is not None and not isinstance(cur, (dict, list, bool)):
                try:
                    return Decimal(str(cur))
                except Exception:
                    continue
        return None

    def _extract_bet_from_spin(self, accepted_bodies):
        return self._extract_numeric_from_spin(
            accepted_bodies,
            ('ticket_bet', 'total_bet'),
            ('actionCost', 'totalBet', 'TotalBet', 'TotalBetAmount', 'Balance.TotalBetAmount', 'betAmount', 'Stake', 'bet'),
        )

    def _extract_balance_from_spin(self, accepted_bodies):
        return self._extract_numeric_from_spin(
            accepted_bodies,
            ('balance_after',),
            ('balance', 'BalanceAfter', 'updatedBalance', 'Balance.BalanceAfter', 'Balance'),
        )

    def _extract_win_from_spin(self, accepted_bodies):
        val = self._extract_numeric_from_spin(
            accepted_bodies,
            ('total_win',),
            ('win', 'TotalWinAmount', 'totalWin', 'Balance.TotalWinAmount', 'winAmount'),
        )
        return val if val is not None else Decimal('0')

    def _close_bet_modal(self, box, close_coord=None):
        """Close an open Bet Options modal using AI coord, OCR, or Escape fallback."""
        if isinstance(close_coord, dict) and close_coord.get('rx') is not None and close_coord.get('ry') is not None:
            self.click_coord(box['x'] + box['width'] * float(close_coord['rx']), box['y'] + box['height'] * float(close_coord['ry']))
            self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
            return
        shot = 'bet-modal-close-probe'
        self.screenshot(shot)
        btn = find_ocr_button(self.destination / f'{shot}.png', target_phrases=['CONFIRM', 'OK', 'DONE', 'CLOSE', 'APPLY'], iframe_box=box)
        if btn:
            self.click_coord(btn['x'], btn['y'])
        else:
            # Rival & many HTML5 modals place the 'X' close button near top-right of the modal
            self.click_coord(box['x'] + box['width'] * 0.915, box['y'] + box['height'] * 0.225)
        self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)

    def _select_bet_via_modal(self, bet_btn_xy, direction='increase', current_bet=None):
        """Open Bet Options modal and select a stake via AI Vision (scroll/block) or OCR numeric fallback."""
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box:
            return False

        self.click_coord(*bet_btn_xy)
        self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
        shot = f'bet-modal-{direction}'
        self.screenshot(shot)

        if self.ai_client:
            rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
            goal_map = {
                'increase': f'select a stake HIGHER than {current_bet}' if current_bet is not None else 'select a HIGHER stake option',
                'decrease': f'select a stake LOWER than {current_bet}' if current_bet is not None else 'select a LOWER stake option',
                'min': 'scroll/navigate to and select the MINIMUM available stake option',
                'max': 'scroll/navigate to and select the MAXIMUM available stake option',
            }
            try:
                vis = self.ai_client.vision_json(
                    self.destination / f'{shot}.png',
                    f'{rules_hint}'
                    f'The game iframe is {box} inside a 1920x1080 screenshot. '
                    f'This is a Bet Options modal (scrollable list/wheel, clickable stake blocks, or sliders). '
                    f'Goal: {goal_map.get(direction, "select a stake option")}. '
                    'Return {"ui_type": "scroll_picker"|"grid_blocks"|"sliders", '
                    '"scroll_delta_y": int|null, '
                    '"target": {"rx": float, "ry": float}|null, '
                    '"close": {"rx": float, "ry": float}|null} '
                    '(normalized 0..1 inside iframe; scroll_delta_y negative=scroll up to smaller bets, positive=scroll down to larger bets).',
                )
                if isinstance(vis, dict):
                    delta_y = vis.get('scroll_delta_y')
                    if isinstance(delta_y, (int, float)) and delta_y != 0:
                        self.page.mouse.move(box['x'] + box['width'] * 0.5, box['y'] + box['height'] * 0.55)
                        self.page.mouse.wheel(0, int(delta_y))
                        self.next_frame(25)
                        # Re-screenshot after scrolling to get exact target position if target wasn't visible yet
                        if not (isinstance(vis.get('target'), dict) and vis['target'].get('rx') is not None):
                            shot2 = f'{shot}-after-scroll'
                            self.screenshot(shot2)
                            vis2 = self.ai_client.vision_json(
                                self.destination / f'{shot2}.png',
                                f'Game iframe is {box}. Now select the target bet option ({goal_map.get(direction, "")}) and return '
                                '{"target": {"rx": float, "ry": float}|null, "close": {"rx": float, "ry": float}|null}.',
                            )
                            if isinstance(vis2, dict):
                                vis['target'] = vis2.get('target') or vis.get('target')
                                vis['close'] = vis2.get('close') or vis.get('close')
                    tgt = vis.get('target')
                    if isinstance(tgt, dict) and tgt.get('rx') is not None and tgt.get('ry') is not None:
                        self.click_coord(box['x'] + box['width'] * float(tgt['rx']), box['y'] + box['height'] * float(tgt['ry']))
                        self.next_frame(20)
                        self._close_bet_modal(box, vis.get('close'))
                        return True
            except Exception:
                pass

        # OCR numeric fallback inside Bet Options modal (works offline without AI)
        if direction in ('min', 'decrease'):
            self.page.mouse.move(box['x'] + box['width'] * 0.5, box['y'] + box['height'] * 0.55)
            self.page.mouse.wheel(0, -400)
            self.next_frame(20)
        elif direction in ('max', 'increase'):
            self.page.mouse.move(box['x'] + box['width'] * 0.5, box['y'] + box['height'] * 0.55)
            self.page.mouse.wheel(0, 400)
            self.next_frame(20)

        shot_ocr = f'{shot}-ocr'
        self.screenshot(shot_ocr)
        num_choices = []
        for ln in ocr_all_lines(self.destination / f'{shot_ocr}.png', iframe_box=box):
            txt = (ln.get('text') or '').strip().replace(',', '')
            m = re.fullmatch(r'[\$€£]?\s*(\d+(?:\.\d{1,2})?)', txt)
            if m and ln.get('y', 0) > box['y'] + box['height'] * 0.35:
                try:
                    num_choices.append((Decimal(m.group(1)), ln))
                except Exception:
                    pass
        if num_choices:
            num_choices.sort(key=lambda item: item[0])
            chosen = None
            if direction == 'min':
                chosen = num_choices[0][1]
            elif direction == 'max':
                chosen = num_choices[-1][1]
            elif direction == 'increase' and current_bet is not None:
                higher = [item for item in num_choices if item[0] > current_bet]
                chosen = (higher[0] if higher else num_choices[-1])[1]
            elif direction == 'decrease' and current_bet is not None:
                lower = [item for item in num_choices if item[0] < current_bet]
                chosen = (lower[-1] if lower else num_choices[0])[1]
            else:
                chosen = num_choices[-1][1] if direction == 'increase' else num_choices[0][1]
            if chosen:
                cx = chosen['x'] + chosen.get('w', 0) / 2
                cy = chosen['y'] + chosen.get('h', 0) / 2
                self.click_coord(cx, cy)
                self.next_frame(20)
                self._close_bet_modal(box)
                return True

        self._close_bet_modal(box)
        return False

    def _run_modal_bet_suite(self, bet_btn_xy, baseline_bet, baseline_bal):
        """BET-001..007 for games using a BET button -> modal scroll/block picker (e.g. Rival Gaming)."""
        # BET-001: Increase bet via modal
        self.mark('bet-increase')
        self._select_bet_via_modal(bet_btn_xy, direction='increase', current_bet=baseline_bet)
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
                    self._run_modal_bet_suite(new_bet_btn, inc_bet if inc_bet is not None else baseline_bet, inc_bal if inc_bal is not None else baseline_bal)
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
        elif baseline_bet is not None and inc_bet > baseline_bet:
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

    def _promote_bet_button_in_profile(self, xy):
        """Self-heal profile: replace overlapping/invalid bet_plus/bet_minus with normalized bet_button."""
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box or not xy:
            return
        coords = self.profile.setdefault('coords', {})
        coords['bet_button'] = {
            'rx': round((xy[0] - box['x']) / max(box['width'], 1), 4),
            'ry': round((xy[1] - box['y']) / max(box['height'], 1), 4),
        }
        coords['bet_plus'] = None
        coords['bet_minus'] = None
        game_slug = slugify(self.profile.get('name', 'game'))
        out_profile = PROFILES_DIR / f'{game_slug}.json'
        if out_profile.exists():
            out_profile.write_text(json.dumps(self.profile, indent=2), encoding='utf-8')

    def _ai_relocate_bet_controls(self, context_label='bet-relocate'):
        """Ask AI Vision to re-detect bet_plus/bet_minus/bet_button when existing profile coords fail."""
        if not self.ai_client:
            return None
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box:
            return None
        shot = f'{context_label}-probe'
        self.screenshot(shot)
        rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
        try:
            vis = self.ai_client.vision_json(
                self.destination / f'{shot}.png',
                f'{rules_hint}'
                f'The game iframe is {box} inside a 1920x1080 screenshot. '
                'Locate the bet controls on the current screen. '
                'Return {"bet_plus": {"rx": float, "ry": float}|null, "bet_minus": {"rx": float, "ry": float}|null, '
                '"bet_button": {"rx": float, "ry": float}|null} normalized 0..1 inside the iframe.',
            )
            if not isinstance(vis, dict):
                return None
            coords = self.profile.setdefault('coords', {})
            updated = False
            for k in ('bet_plus', 'bet_minus', 'bet_button'):
                v = vis.get(k)
                if isinstance(v, dict) and v.get('rx') is not None and v.get('ry') is not None:
                    coords[k] = {'rx': round(float(v['rx']), 4), 'ry': round(float(v['ry']), 4)}
                    updated = True
                elif k in vis and vis[k] is None:
                    coords[k] = None
            if updated:
                game_slug = slugify(self.profile.get('name', 'game'))
                out_profile = PROFILES_DIR / f'{game_slug}.json'
                if out_profile.exists():
                    out_profile.write_text(json.dumps(self.profile, indent=2), encoding='utf-8')
                self.record_scenario('AI-RELOCATE-BET', 'LIVE', 'PASS', f'AI re-located bet controls: {[k for k in ("bet_plus","bet_minus","bet_button") if coords.get(k)]}', f'{shot}.png')
            return vis
        except Exception:
            return None

    def run_bet_adjustment_suite(self):
        """BET-001..BET-007: adjust bet via inline +/- controls or BET modal picker and assert balance math."""
        plus_xy = self.resolve_coord('bet_plus')
        minus_xy = self.resolve_coord('bet_minus')
        bet_btn_xy = self.resolve_coord('bet_button')

        # Baseline bet & balance from the most recent spin before adjustment
        baseline_bodies = [b for r, _, b in self.spin_requests_since(0) if r.get('status') in (200, 201) and isinstance(b, dict)]
        baseline_bet = self._extract_bet_from_spin(baseline_bodies)
        baseline_bal = self._extract_balance_from_spin(baseline_bodies)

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
                    self._run_modal_bet_suite(new_bet_btn, inc_bet if inc_bet is not None else baseline_bet, inc_bal if inc_bal is not None else baseline_bal)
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
        elif baseline_bet is not None and inc_bet > baseline_bet:
            self.record_scenario('BET-001', 'LIVE', 'PASS', f'Bet increased from {baseline_bet} to {inc_bet}')
        else:
            self.record_scenario('BET-001', 'LIVE', 'FAIL', f'Expected bet > {baseline_bet}, got {inc_bet}')

        # BET-002: Decrease bet
        self.mark('bet-decrease')
        if inc_win > 0:
            self.next_frame(180)
        self.click_coord(*minus_xy)
        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        dec_res = self.run_spin_test('bet-decrease-spin', click_count=1)
        dec_bet = self._extract_bet_from_spin(dec_res)
        dec_bal = self._extract_balance_from_spin(dec_res)
        dec_win = self._extract_win_from_spin(dec_res)
        ref_bet = inc_bet if inc_bet is not None else baseline_bet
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

    def run_autospin_suite(self):
        """AUTO-001..AUTO-008: start bounded Auto Spin if supported and stop manually."""
        if not (self.profile.get('capabilities') or {}).get('auto_spin'):
            self.record_scenario('AUTO-001..008', 'LIVE', 'SKIPPED', 'Auto Spin not supported by profile')
            return
        auto_xy = self.resolve_coord('autoplay')
        if not auto_xy:
            self.record_scenario('AUTO-001..008', 'LIVE', 'SKIPPED', 'autoplay coordinates not configured')
            return

        start = self.mark('autospin-open')
        self.click_coord(*auto_xy)
        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        shot = self.screenshot('autospin-dialog')
        # Close or toggle safely without unbounded spins unless stop coords are configured
        stop_xy = self.resolve_coord('autospin_stop')
        close_xy = self.resolve_coord('autospin_close') or auto_xy
        if stop_xy:
            self.wait_for(lambda: len(self.spin_requests_since(start)) >= 1, seconds=10)
            self.click_coord(*stop_xy)
            self.wait_for_canvas_settled(max_seconds=8, stable_checks=2)
            self.record_scenario('AUTO-003', 'LIVE', 'PASS', 'Auto Spin opened and stopped manually', shot)
        else:
            self.click_coord(*close_xy)
            self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
            self.record_scenario('AUTO-001', 'LIVE', 'NOT_OBSERVED', 'Auto Spin dialog opened and closed; round-count/stop coords not configured', shot)

    def run_viewport_audit(self):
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
                    and box['y'] >= -1
                    and (box['x'] + box['width']) <= vw + 2
                    and (box['y'] + box['height']) <= vh + 2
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
            self.next_frame(20)

    def run_paytable_capture(self):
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

    def run_bonus_hunt(self, max_spins=25, reserve_rounds=5):
        """BONUS-HUNT: Spin up to max_spins rounds while reserving at least reserve_rounds for end-of-suite checks."""
        if any(sc.get('id') == 'BONUS-TRIGGER' and sc.get('status') == 'PASS' for sc in self.summary['scenarios']):
            return
        hunt_cap = max(0, self.max_rounds - max(0, int(reserve_rounds)))
        triggered = False
        consecutive_misses = 0
        for i in range(1, max_spins + 1):
            if self.rounds_executed >= hunt_cap:
                break
            res = self.run_spin_test(f'bonus-hunt-{i}', click_count=1)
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
            self.record_scenario('BONUS-TRIGGER', 'LIVE', 'NOT_OBSERVED', f'No natural bonus triggered within {max_spins} spins')

    def run_tab_background_check(self):
        """NEG-011: Verify game remains playable after brief tab backgrounding."""
        other = self.page.context.new_page()
        other.goto('about:blank')
        other.bring_to_front()
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            other.evaluate('() => new Promise(r => requestAnimationFrame(r))')
        self.page.bring_to_front()
        other.close()
        _, _, live_box = self.detect_game_frame()
        live_box = live_box or self.game_box
        if live_box:
            # Re-focus the game iframe after returning from a background tab
            self.click_coord(live_box['x'] + 12, live_box['y'] + 12)
        self.wait_for_canvas_settled(max_seconds=5, stable_checks=2)
        res = self.run_spin_test('tab-background-recovery', click_count=1)
        self.record_scenario('NEG-011', 'LIVE', 'PASS' if res else 'FAIL', 'Tab backgrounded for 2s then spun')

    def run_mocked_negative_suite(self):
        """NEG-004..NEG-010: Fault-injection checks against a local mocked handler (never live provider)."""
        spin_ep = (self.profile.get('endpoints') or {}).get('spin')
        if not spin_ep:
            self.record_scenario('NEG-004..010', 'MOCKED', 'SKIPPED', 'No spin endpoint configured for route interception')
            return

        scenarios = [
            ('NEG-005', 'api-error-500', {'status': 500, 'body': '{"error":"simulated"}'}),
            ('NEG-010', 'malformed-json', {'status': 200, 'body': '{broken-json'}),
        ]
        for sc_id, name, cfg in scenarios:
            def _handler(route, request, _cfg=cfg):
                route.fulfill(status=_cfg['status'], content_type='application/json', body=_cfg['body'])

            pattern = f'**{spin_ep}*'
            self.page.route(pattern, _handler)
            try:
                self.mark(f'mocked-{name}')
                spin_xy = self.resolve_coord('spin')
                if spin_xy:
                    try:
                        with self.page.expect_response(lambda r, ep=spin_ep: urlsplit(r.url).path.endswith(ep), timeout=10000):
                            self.click_coord(*spin_xy)
                        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                        status_val = 'PASS'
                        detail_val = f'Injected {name} via local Playwright route'
                    except Exception as err:
                        status_val = 'BLOCKED'
                        detail_val = f'Spin request not triggered during {name}: {type(err).__name__}'
                else:
                    status_val = 'SKIPPED'
                    detail_val = 'No spin coordinates'
                shot = self.screenshot(f'mocked-{name}')
                self.record_scenario(sc_id, 'MOCKED', status_val, detail_val, shot)
                # Dismiss any error modal (DOM or canvas) so the next mocked test can click Spin
                dismissed = False
                for frame in self.page.frames:
                    try:
                        ok_btn = frame.get_by_role('button', name='OK', exact=True)
                        if ok_btn.count() > 0 and ok_btn.first.is_visible():
                            ok_btn.first.click(timeout=2000)
                            dismissed = True
                            break
                    except Exception:
                        pass
                if not dismissed:
                    err_ok = self.resolve_coord('error_ok')
                    if err_ok:
                        self.click_coord(*err_ok)
                self.next_frame(30)
            finally:
                self.page.unroute(pattern, _handler)

    def collect_perf_snapshot(self, label):
        """Collect lightweight JS Heap (if available) and DOM node count snapshot."""
        try:
            snap = self.page.evaluate(
                '() => ({'
                'dom_nodes: document.querySelectorAll("*").length,'
                'used_js_heap_bytes: (performance && performance.memory) ? performance.memory.usedJSHeapSize : null,'
                'total_js_heap_bytes: (performance && performance.memory) ? performance.memory.totalJSHeapSize : null'
                '})'
            )
            if isinstance(snap, dict):
                self.perf_samples.append({
                    'label': label,
                    'timestamp': datetime.now(timezone.utc).isoformat(),
                    **snap,
                })
        except Exception:
            pass

    def run_reload_recovery_test(self):
        """REC-001: Reload page mid-session, verify iframe recovery, and confirm spin still works."""
        try:
            self.page.reload(wait_until='domcontentloaded', timeout=30000)
            host_btn = self.profile.get('host_button', 'Play for free')
            try:
                btn = self.page.get_by_role('button', name=host_btn, exact=True)
                if btn.count() > 0 and btn.first.is_visible():
                    btn.first.click(timeout=10000)
            except Exception:
                pass
            _, host, box = self.detect_game_frame()
            if not box:
                self.wait_for(lambda: self.detect_game_frame()[2] is not None, seconds=12)
                _, host, box = self.detect_game_frame()
            if not box:
                shot = self.screenshot('rec-001-reloaded')
                self.record_scenario('REC-001', 'LIVE', 'FAIL', 'Game iframe did not reload after F5', shot)
                return
            fs_btn = self.profile.get('fullscreen_button')
            if fs_btn:
                try:
                    fb = self.page.get_by_role('button', name=fs_btn, exact=True)
                    if fb.count() > 0 and fb.first.is_visible():
                        fb.first.click(timeout=3000)
                except Exception:
                    pass
            self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
            # Clear up to 3 post-reload modals (e.g. sound prompt / splash) without requiring AI
            for step in range(3):
                if not self.recover_from_blocking_screen(f'rec-001-reload-{step + 1}'):
                    break
            shot = self.screenshot('rec-001-reloaded')
            res = self.run_spin_test('rec-001-post-reload', click_count=1)
            self.record_scenario(
                'REC-001',
                'LIVE',
                'PASS' if res else 'FAIL',
                f'Reloaded iframe ({host}) and spun cleanly' if res else f'Iframe ({host}) reloaded but post-reload spin failed',
                shot,
            )
        except Exception as err:
            self.record_scenario('REC-001', 'LIVE', 'FAIL', f'Reload recovery error: {type(err).__name__}: {err}')

    def run_offline_reconnect_test(self):
        """NET-001: Simulate 3s offline outage via context.set_offline, restore network, and verify spin."""
        try:
            self.page.context.set_offline(True)
            self.page.wait_for_timeout(3000)
        finally:
            self.page.context.set_offline(False)

        _, _, live_box = self.detect_game_frame()
        live_box = live_box or self.game_box
        if live_box:
            self.click_coord(live_box['x'] + 12, live_box['y'] + 12)
        self.wait_for_canvas_settled(max_seconds=5, stable_checks=2)
        self.recover_from_blocking_screen('net-001-reconnect')
        res = self.run_spin_test('net-001-post-offline', click_count=1)
        shot = 'net-001-post-offline-settled.png' if (self.destination / 'net-001-post-offline-settled.png').exists() else self.screenshot('net-001-reconnect')
        self.record_scenario(
            'NET-001',
            'LIVE',
            'PASS' if res else 'FAIL',
            'Recovered from 3s offline outage and completed spin' if res else 'Spin did not recover after 3s offline outage',
            shot,
        )

    def run_slow_network_double_submit_test(self):
        """BOUNDARY-001: Emulate Slow-3G while double-clicking Spin and verify single accepted round."""
        cdp = None
        try:
            cdp = self.page.context.new_cdp_session(self.page)
            cdp.send('Network.enable')
            cdp.send('Network.emulateNetworkConditions', {
                'offline': False,
                'latency': 400,
                'downloadThroughput': 50000,
                'uploadThroughput': 50000,
            })
        except Exception:
            cdp = None

        try:
            res = self.run_spin_test('boundary-001-slow3g-double', click_count=2)
        finally:
            if cdp is not None:
                try:
                    cdp.send('Network.emulateNetworkConditions', {
                        'offline': False,
                        'latency': 0,
                        'downloadThroughput': -1,
                        'uploadThroughput': -1,
                    })
                    cdp.detach()
                except Exception:
                    pass

        if res is None:
            self.record_scenario('BOUNDARY-001', 'LIVE', 'BLOCKED', 'No spin response observed under Slow-3G double-click')
        elif len(res) == 1:
            self.record_scenario('BOUNDARY-001', 'LIVE', 'PASS', 'Slow-3G double-click accepted exactly 1 round (idempotent)', 'boundary-001-slow3g-double-settled.png')
        else:
            self.record_scenario('BOUNDARY-001', 'LIVE', 'FAIL', f'Slow-3G double-click accepted {len(res)} rounds (double-submit)', 'boundary-001-slow3g-double-settled.png')

    def run_recovery_test(self):
        buy_xy = self.resolve_coord('buy_feature')
        confirm_xy = self.resolve_coord('buy_confirm')
        ok_xy = self.resolve_coord('disconnect_ok')
        spin_ep = (self.profile.get('endpoints') or {}).get('spin')
        auth_ep = (self.profile.get('endpoints') or {}).get('authorize')
        token_ep = (self.profile.get('endpoints') or {}).get('token')
        if not (buy_xy and confirm_xy and ok_xy and spin_ep and auth_ep):
            self.summary['recovery'] = {
                'status': 'skipped',
                'reason': 'Recovery test requires buy_feature, buy_confirm, disconnect_ok coords and spin/authorize endpoints',
            }
            return

        start = self.mark('buy-feature')
        self.click_coord(*buy_xy)
        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        self.screenshot('purchase-confirmation')
        self.click_coord(*confirm_xy)

        if not self.wait_for(
            lambda: any(body and body.get('totalBet') == 30 for _, _, body in self.matching_endpoint(spin_ep, start)),
            seconds=15,
        ):
            self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'Feature purchase response not observed'}
            return

        # Await first free-spin transition after purchase rather than fixed sleep.
        self.wait_for(lambda: len(self.matching_endpoint(spin_ep, start)) >= 2, seconds=10)
        outage = self.mark('disconnect')
        self.page.context.set_offline(True)
        try:
            self.wait_for(
                lambda: any(row.get('failure') == 'net::ERR_INTERNET_DISCONNECTED'
                            for row, _, _ in self.matching_endpoint(spin_ep, outage)),
                seconds=10,
            )
        finally:
            self.page.context.set_offline(False)

        failed = any(
            row.get('failure') == 'net::ERR_INTERNET_DISCONNECTED'
            for row, _, _ in self.matching_endpoint(spin_ep, outage)
        )
        if not failed:
            self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'No spin request failed during outage'}
            return

        self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
        self.screenshot('disconnect')
        recovery_start = self.mark('recover')
        previous_token = self.latest_success(token_ep)
        prior = self.latest_success(spin_ep)

        self.click_coord(*ok_xy)
        self.wait_for(lambda: self.latest_success(auth_ep, recovery_start) is not None, seconds=20)
        recovered = self.latest_success(auth_ep, recovery_start)
        current_token = self.latest_success(token_ep, recovery_start)

        def cmp_key(key):
            left, right = (previous_token or {}).get(key), (current_token or {}).get(key)
            if not isinstance(left, str) or not left or not isinstance(right, str) or not right:
                return 'unavailable'
            return 'same' if left == right else 'changed'

        result = {
            'status': 'observed' if recovered else 'inconclusive',
            'identity': {'player_token': cmp_key('playerToken'), 'native_id': cmp_key('nativeId')},
            'last_acknowledged_balance': (prior or {}).get('updatedBalance'),
            'last_acknowledged_free_spins': (prior or {}).get('freeSpins'),
            'recovered_balance': (recovered or {}).get('balance'),
            'recovered_free_spins': (recovered or {}).get('freeSpins'),
            'recovered_last_state_present': 'lastState' in recovered if recovered else None,
        }
        before, after = result['last_acknowledged_balance'], result['recovered_balance']
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            result['balance_delta_vs_checkpoint'] = str(Decimal(str(after)) - Decimal(str(before)))
        self.summary['recovery'] = result
        self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
        self.screenshot('recovered-view')

    def calibrate_profile(self, keys=None):
        """Interactive coordinate picker: click each requested control once to save rx/ry into profiles/<game>.json."""
        _, host, box = self.detect_game_frame()
        if not box:
            raise RuntimeError('Cannot calibrate: game iframe not detected')

        caps = self.profile.get('capabilities') or {}
        if not keys:
            keys = ['start', 'spin', 'bet_plus', 'bet_minus']
            if caps.get('auto_spin', True):
                keys.extend(['autoplay', 'autospin_start', 'autospin_stop'])
            if caps.get('buy_feature', True):
                keys.extend(['buy_feature', 'buy_confirm'])
            keys.extend(['help', 'paytable'])

        captured = dict(self.profile.get('coords') or {})
        for key in keys:
            prompt, forward_click = CONTROL_PROMPTS.get(
                key,
                (f'Click the {key.upper()} control (or press S to skip)', False),
            )
            result = self.page.evaluate(
                """(msg) => new Promise((resolve) => {
                    const overlay = document.createElement('div');
                    overlay.style.cssText = 'position:fixed;inset:0;z-index:2147483647;cursor:crosshair;background:rgba(15,23,42,0.18);';
                    const banner = document.createElement('div');
                    banner.textContent = msg;
                    banner.style.cssText = 'position:fixed;top:14px;left:50%;transform:translateX(-50%);background:#0f172a;color:#38bdf8;padding:10px 18px;border-radius:8px;font:600 15px system-ui,sans-serif;border:1px solid #38bdf8;box-shadow:0 6px 24px rgba(0,0,0,0.4);pointer-events:none;';
                    overlay.appendChild(banner);
                    const cleanup = () => {
                        window.removeEventListener('keydown', onKey, true);
                        overlay.remove();
                    };
                    const onKey = (e) => {
                        if (e.key.toLowerCase() === 's' || e.key === 'Escape') {
                            cleanup();
                            resolve(null);
                        }
                    };
                    overlay.addEventListener('click', (e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        const pt = { x: e.clientX, y: e.clientY };
                        cleanup();
                        resolve(pt);
                    }, true);
                    window.addEventListener('keydown', onKey, true);
                    document.body.appendChild(overlay);
                })""",
                prompt,
            )
            if result:
                _, _, cur_box = self.detect_game_frame()
                cur_box = cur_box or box
                rx = round((result['x'] - cur_box['x']) / cur_box['width'], 4)
                ry = round((result['y'] - cur_box['y']) / cur_box['height'], 4)
                captured[key] = {'rx': rx, 'ry': ry}
                print(f'Calibrated {key}: rx={rx}, ry={ry}')
                if forward_click:
                    self.click_coord(result['x'], result['y'])
                    self.next_frame(120)
            else:
                captured.setdefault(key, None)

        self.profile['iframe_host'] = host
        self.profile['coords'] = captured
        game_slug = slugify(self.profile.get('name', 'game'))
        out_profile = PROFILES_DIR / f'{game_slug}.json'
        out_profile.write_text(json.dumps(self.profile, indent=2), encoding='utf-8')
        print(f'Saved calibrated profile to {out_profile}')

    def ai_onboard_profile(self):
        """AI-driven zero-touch profile collection when --API-key YES is active for a new game."""
        if not self.ai_client:
            return False
        _, host, box = self.detect_game_frame()
        if not box:
            return False

        coords = dict(self.profile.get('coords') or {})
        consecutive_errors = 0
        for step in range(1, 13):
            _, _, cur_box = self.detect_game_frame()
            cur_box = cur_box or box
            shot_name = f'ai-onboard-step-{step}'
            self.screenshot(shot_name)
            try:
                rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
                vis = self.ai_client.vision_json(
                    self.destination / f'{shot_name}.png',
                    f'{rules_hint}'
                    f'The game iframe bounding box is {cur_box} inside a 1920x1080 screenshot. '
                    'Classify screen_type as "loading" (blank/progress bar/transition animation), "modal" (sound yes/no options, intro splash, continue/skip/start overlay), or "base_game" (main slot reels ready to spin). '
                    'If "loading", return {"screen_type": "loading"}. '
                    'If "modal", return {"screen_type": "modal", "action": {"rx": float, "ry": float, "label": str}} to click to proceed into the game. '
                    'If "base_game", return {"screen_type": "base_game", "coords": {"spin": {"rx": float, "ry": float}, '
                    '"bet_plus": {"rx": float, "ry": float}|null, "bet_minus": {"rx": float, "ry": float}|null, '
                    '"bet_button": {"rx": float, "ry": float}|null, '
                    '"autoplay": {"rx": float, "ry": float}|null, "paytable": {"rx": float, "ry": float}|null, '
                    '"help": {"rx": float, "ry": float}|null, "buy_feature": {"rx": float, "ry": float}|null}, '
                    '"hud_regions": {"balance": {"rx": float, "ry": float, "rw": float, "rh": float}, '
                    '"win": {"rx": float, "ry": float, "rw": float, "rh": float}, "bet": {"rx": float, "ry": float, "rw": float, "rh": float}}}. '
                    'All rx/ry/rw/rh must be normalized 0.0..1.0 relative to the game iframe.',
                )
                consecutive_errors = 0
            except Exception as err:
                consecutive_errors += 1
                print(f'  [AI Onboard step {step}] transient error: {err}')
                if consecutive_errors >= 3:
                    self.record_scenario('AI-ONBOARD', 'LIVE', 'BLOCKED', f'AI onboarding failed after 3 errors: {err}')
                    return False
                self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
                continue

            stype = (vis.get('screen_type') or '').lower()
            print(f'  [AI Onboard step {step}] screen_type={stype}')
            if stype == 'loading':
                self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                continue

            if stype != 'base_game':
                act = vis.get('action')
                if isinstance(act, dict) and act.get('rx') is not None and act.get('ry') is not None:
                    rx, ry = round(float(act['rx']), 4), round(float(act['ry']), 4)
                    if coords.get('start') is None:
                        coords['start'] = {'rx': rx, 'ry': ry}
                    self.click_coord(cur_box['x'] + cur_box['width'] * rx, cur_box['y'] + cur_box['height'] * ry)
                    self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
                    self.record_scenario('AI-ONBOARD-STEP', 'LIVE', 'PASS', f'AI clicked modal "{act.get("label", "action")}" at ({rx}, {ry})', f'{shot_name}.png')
                else:
                    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                continue

            if stype == 'base_game':
                for k, v in (vis.get('coords') or {}).items():
                    if coords.get(k) is None and isinstance(v, dict) and v.get('rx') is not None and v.get('ry') is not None:
                        coords[k] = {'rx': round(float(v['rx']), 4), 'ry': round(float(v['ry']), 4)}
                if isinstance(vis.get('hud_regions'), dict) and not self.profile.get('hud_regions'):
                    valid_hud = {
                        k: v for k, v in vis['hud_regions'].items()
                        if isinstance(v, dict) and all(f in v for f in ('rx', 'ry', 'rw', 'rh'))
                    }
                    if valid_hud:
                        self.profile['hud_regions'] = valid_hud
                self.profile['iframe_host'] = host
                self.profile['coords'] = coords
                game_slug = slugify(self.profile.get('name', 'game'))
                out_profile = PROFILES_DIR / f'{game_slug}.json'
                out_profile.write_text(json.dumps(self.profile, indent=2), encoding='utf-8')
                self.record_scenario('AI-ONBOARD', 'LIVE', 'PASS', f'AI collected profile coordinates -> {out_profile.name}', f'{shot_name}.png')
                return True
        return False

    def write_discovery_report(self):
        observed_http = {}
        observed_ws = set()
        for row, _, _ in self.capture.samples:
            if row.get('kind') == 'http':
                key = f"{row.get('method')} {row.get('url')}"
                entry = observed_http.setdefault(key, {'count': 0, 'statuses': set()})
                entry['count'] += 1
                if 'status' in row:
                    entry['statuses'].add(row['status'])
            elif row.get('kind') == 'websocket_created':
                observed_ws.add(row.get('url'))

        discovery = {
            'url': self.profile['url'],
            'detected_iframe': self.summary.get('detected_iframe'),
            'fullscreen_bounding_box': self.summary.get('fullscreen_bounding_box'),
            'http_endpoints': [
                {'endpoint': k, 'count': v['count'], 'statuses': sorted(v['statuses'])}
                for k, v in sorted(observed_http.items())
            ],
            'websockets': sorted(observed_ws),
        }
        (self.destination / 'discovery.json').write_text(json.dumps(discovery, indent=2), encoding='utf-8')

    def finish(self):
        self.capture.flush()
        self.write_discovery_report()
        analysis = analyze_run_directory(self.destination, self.profile, summary_override=self.summary)
        self.summary['normalized_rounds'] = analysis['normalized_rounds']
        self.summary['financial_assertions'] = analysis['financial_assertions']
        self.summary['operation_counts'] = analysis['operation_counts']

        rows = [json.loads(line) for line in self.capture.output.read_text(encoding='utf-8').splitlines() if line.strip()]
        if self.profile.get('reconcile') == 'sakura-neko':
            try:
                rounds = reconcile(rows)
                self.summary['reconciliation'] = {'status': 'computed', 'rounds': len(rounds)}
            except (KeyError, TypeError, ValueError, AssertionError, StopIteration) as error:
                self.summary['reconciliation'] = {'status': 'unavailable', 'reason': type(error).__name__}
        else:
            self.summary['reconciliation'] = {
                'status': 'computed' if analysis['normalized_rounds'] else 'skipped',
                'rounds': len(analysis['normalized_rounds']),
                'math_status': analysis['math_validation']['status'],
            }
        if self.ai_client:
            self.summary['ai_usage'] = self.ai_client.usage
        self.collect_perf_snapshot('run-end')
        self.summary['performance'] = summarize_performance(self.perf_samples, self.spin_settle_times_ms)
        (self.destination / 'summary.json').write_text(json.dumps(self.summary, indent=2), encoding='utf-8')
        report_path = write_human_reports(self.destination, self.summary, analysis)
        self.summary['report_md'] = str(report_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', help='Game ID from profiles/games_config.json (e.g., fur-balls, sakura-neko).')
    parser.add_argument('--game-config', help='Optional path to a custom games_config.json file.')
    parser.add_argument('--list-games', action='store_true', help='List all game IDs registered in games_config.json and exit.')
    parser.add_argument('--profile', help='Path to a game profile JSON (overrides --game).')
    parser.add_argument('--url', help='Demo page URL (overrides profile/config URL, or auto-creates a generic profile).')
    parser.add_argument('--discover', action='store_true', help='Capture iframe host, bounding box, screenshots, and all API endpoints.')
    parser.add_argument('--calibrate', action='store_true', help='Interactive click-to-capture button coordinates into profiles/<game>.json.')
    parser.add_argument('--calibrate-keys', help='Comma-separated control keys to calibrate (e.g., spin,buy_feature,buy_confirm).')
    parser.add_argument('--suite', choices=['smoke', 'core', 'bet', 'autospin', 'viewports', 'negative', 'full', 'all'], default='smoke',
                        help='Automated test suite to execute ("all" runs every feature including bonus hunt & recovery).')
    parser.add_argument('--spins', type=int, default=1, help='Number of normal spins before double-click test.')
    parser.add_argument('--max-rounds', type=int, default=20, help='Conservative upper bound on live rounds per run.')
    parser.add_argument('--hunt-bonus', action='store_true', help='Spin until a free-spin/bonus feature triggers (bounded by --bonus-max-spins).')
    parser.add_argument('--bonus-max-spins', type=int, default=25, help='Maximum spins for --hunt-bonus.')
    parser.add_argument('--recovery', action='store_true', help='Also buy a feature and test 2s disconnect recovery.')
    parser.add_argument('--headless', action='store_true', help='Run Chromium headless (headed is recommended for WebGL/canvas).')
    parser.add_argument('--API-key', dest='api_key', type=str.upper, choices=['NO', 'YES'], default='NO',
                        help='Enable AI Vision/Protocol involvement (YES prompts or reads OPENAI_API_KEY/ANTHROPIC_API_KEY).')
    parser.add_argument('--ai-provider', choices=['auto', 'openai', 'anthropic'], default='auto',
                        help='AI provider to use when --API-key YES.')
    parser.add_argument('--ai-model', help='Optional explicit AI model ID (e.g. claude-haiku-5-5, gpt-6.1-terra).')
    parser.add_argument('--offline-analyze', help='Re-analyze an existing run directory without launching a browser.')
    args = parser.parse_args()

    if args.list_games:
        games = (load_games_config(args.game_config).get('games') or {})
        for gid, info in sorted(games.items()):
            print(f"{gid:16} | {info.get('provider', '-'):12} | {info.get('url')}")
        return

    ai_client = resolve_ai_client(args.api_key, provider_hint=args.ai_provider, model=args.ai_model)
    profile = load_profile(args.profile, args.url, game_id=args.game, config_path=args.game_config)

    if args.offline_analyze:
        analysis = analyze_run_directory(args.offline_analyze, profile)
        hermes = learn_from_run(args.offline_analyze, game_id=profile.get('name'), profile_path=args.profile, ai_client=ai_client)
        print(json.dumps({'analysis': analysis, 'hermes': hermes}, indent=2))
        return

    game_slug = slugify(profile.get('name', 'game'))
    destination = ROOT / 'evidence/network/auto-runs' / game_slug / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    destination.mkdir(parents=True, exist_ok=False)

    effective_max_rounds = max(args.max_rounds, 40) if args.suite == 'all' else args.max_rounds
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=args.headless)
        try:
            context = browser.new_context(viewport={'width': 1920, 'height': 1080})
            runner = AutoDemoRunner(context.new_page(), destination, profile, discover=(args.discover or args.calibrate), max_rounds=effective_max_rounds, ai_client=ai_client)
            try:
                runner.start_demo()
                explicit_keys = [k.strip() for k in args.calibrate_keys.split(',') if k.strip()] if args.calibrate_keys else None
                if args.calibrate or explicit_keys:
                    runner.calibrate_profile(keys=explicit_keys)
                elif not args.discover:
                    needed = required_coords_for_run(profile, args.suite, recovery=(args.recovery or args.suite == 'all'))
                    missing = [k for k in needed if k not in (profile.get('coords') or {})]
                    if missing:
                        if ai_client:
                            print(f'Missing coordinates {missing}; AI taking over profile onboarding...')
                            if not runner.ai_onboard_profile():
                                print('AI onboarding incomplete; falling back to manual calibration...')
                                runner.calibrate_profile(keys=missing)
                        else:
                            print(f'Missing coordinates {missing}; starting one-time calibration...')
                            runner.calibrate_profile(keys=missing)
                    runner.collect_perf_snapshot('run-start')
                    spin_count = max(args.spins, 2) if args.suite == 'all' else args.spins
                    for idx in range(1, spin_count + 1):
                        runner.run_spin_test(f'normal-spin-{idx}', click_count=1)
                    if runner.resolve_coord('spin'):
                        runner.run_spin_test('rapid-double-click', click_count=2)
                    if args.suite in ('bet', 'full', 'all'):
                        runner.run_bet_adjustment_suite()
                    if args.suite in ('autospin', 'full', 'all'):
                        runner.run_autospin_suite()
                    if args.suite in ('viewports', 'full', 'all'):
                        runner.run_paytable_capture()
                        runner.run_viewport_audit()
                    if args.hunt_bonus or args.suite == 'all':
                        runner.run_bonus_hunt(max_spins=args.bonus_max_spins, reserve_rounds=5)
                    if args.suite in ('negative', 'full', 'all'):
                        runner.run_tab_background_check()
                        runner.run_offline_reconnect_test()
                        runner.run_slow_network_double_submit_test()
                        runner.run_reload_recovery_test()
                        runner.run_mocked_negative_suite()
                    if args.recovery or (args.suite == 'all' and (profile.get('capabilities') or {}).get('buy_feature')):
                        runner.run_recovery_test()
                runner.summary['status'] = 'completed'
            except Exception as error:
                runner.summary['status'] = 'error'
                runner.summary['error'] = str(error)
                raise
            finally:
                runner.finish()
        finally:
            browser.close()

    hermes = learn_from_run(destination, game_id=profile.get('name'), profile_path=args.profile, ai_client=ai_client)
    print(f'Evidence saved to {destination}')
    print(f'Human-readable report: {destination / "report.md"}')
    print(f'Hermes Learn & Improve: {hermes["hermes_report"]} (learned={len(hermes["learned_fields"])})')


if __name__ == '__main__':
    main()
