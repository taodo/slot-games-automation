"""Fully automated multi-game QA runner for gambl.com HTML5/canvas demos."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
from hashlib import sha256
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from passive_network import PassiveNetwork
from ai_provider import AIProviderClient, resolve_ai_client
from generate_report import render_persona_comparison_html
from hermes_harness import (
    learn_from_run,
    load_flow_rules_context,
    load_provider_playbook_overrides,
    synthesize_cross_persona,
)
from hud_ocr import extract_hud_values, find_ocr_button, ocr_all_lines
from persona_planner import ActionTraceRecorder, build_persona_plan, build_plan_from_action_trace, list_persona_ids, load_persona_soul
from slot_validation import (
    classify_operation,
    compare_payout,
    evaluate_payline_payout,
    get_path,
    normalize_rounds,
    reconcile_round,
    run_financial_assertions,
    summarize_performance,
    to_decimal,
    write_human_reports,
)
from validate_passive_rounds import reconcile
from visual_regression import compare_with_baseline
import sys

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from suites import autoplay_suite, bet_suite, gameplay_suite, recovery_suite, ui_visual_suite


ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / 'profiles'
PROVIDERS_DIR = PROFILES_DIR / 'providers'
GAMES_CONFIG_PATH = PROFILES_DIR / 'games_config.json'
PROJECTION = ROOT / 'profiles/projection.json'


def _merge_template_defaults(target, defaults):
    """Deep-merge missing keys from a provider template into a game profile without overwriting explicit values."""
    if not isinstance(defaults, dict):
        return target
    for k, v in defaults.items():
        if k not in target or target[k] is None or target[k] == {} or target[k] == []:
            target[k] = copy.deepcopy(v)
        elif isinstance(target[k], dict) and isinstance(v, dict):
            _merge_template_defaults(target[k], v)
    return target


def apply_provider_template(profile, provider_name=None):
    """Inherit default endpoints/protocol/capabilities from provider template + procedural playbook overrides."""
    prov = (
        provider_name
        or profile.get('provider')
        or (profile.get('protocol') or {}).get('provider')
    )
    if not prov:
        return profile
    tpl_path = PROVIDERS_DIR / f'{slugify(str(prov))}.json'
    if tpl_path.exists():
        try:
            tpl = json.loads(tpl_path.read_text(encoding='utf-8'))
            _merge_template_defaults(profile, tpl)
        except Exception:
            pass
    pb_overrides = load_provider_playbook_overrides(prov)
    if pb_overrides:
        _merge_template_defaults(profile, pb_overrides)
    return profile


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
        if entry.get('provider'):
            profile.setdefault('provider', entry['provider'])
        apply_provider_template(profile, entry.get('provider'))
    elif profile_path:
        profile = json.loads(Path(profile_path).read_text(encoding='utf-8'))
        apply_provider_template(profile)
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
        apply_provider_template(profile)
    else:
        default_id = registry.get('default_game') or next(iter(games), None)
        if default_id and default_id in games:
            return load_profile(None, url_override, game_id=default_id, config_path=config_path)
        raise ValueError(f'No default_game or games registered in {config_path or GAMES_CONFIG_PATH}')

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
        test_boxes = {
            t.get('scenario'): t.get('iframe_box')
            for t in (summary.get('tests') or [])
            if isinstance(t, dict) and t.get('scenario') and t.get('iframe_box')
        }
        # Prefer a clean settled base-game spin (normal-spin-* / bet-persist-*) for FIN-004/005 OCR matching;
        # avoid stress/throttled/reload rounds (rec-001, boundary-001, net-001, mocked, tab-background) where UI lags intentionally.
        _stress_prefixes = ('rec-001', 'boundary-001', 'net-001', 'mocked', 'tab-background', 'rapid-double-click')
        last_idx_and_round = (
            next(
                (
                    (idx, r) for idx, r in reversed(list(enumerate(normalized_rounds)))
                    if r.get('screenshot') and str(r.get('scenario_id') or '').startswith(('normal-spin', 'bet-persist'))
                ),
                None,
            )
            or next(
                (
                    (idx, r) for idx, r in reversed(list(enumerate(normalized_rounds)))
                    if r.get('screenshot') and not str(r.get('scenario_id') or '').startswith(_stress_prefixes)
                ),
                None,
            )
            or next(((idx, r) for idx, r in reversed(list(enumerate(normalized_rounds))) if r.get('screenshot')), None)
        )
        if last_idx_and_round:
            rnd_idx, last_with_shot = last_idx_and_round
            ui_observations['round_index'] = rnd_idx
            shot_path = run_path / last_with_shot['screenshot']
            scen_id = str(last_with_shot.get('scenario_id') or '')
            if scen_id in test_boxes:
                fs_box = test_boxes[scen_id]
            elif scen_id.startswith('rec-001'):
                # Post-reload screenshots may no longer be in fullscreen; fall back to embedded iframe box
                fs_box = (summary.get('detected_iframe') or {}).get('bounding_box') or summary.get('fullscreen_bounding_box')
            else:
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
            'status': 'BLOCKED' if profile.get('math_status') else ('READY' if profile.get('reconcile') in ('passive-ways', 'ways') else 'NOT_CONFIGURED'),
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
    def __init__(self, page, destination, profile, discover=False, max_rounds=20, ai_client=None, persona='standard', update_baselines=False):
        self.page = page
        self.destination = destination
        self.profile = profile
        self.discover = discover
        self.max_rounds = max_rounds
        self.ai_client = ai_client
        self.persona = str(persona or 'standard').lower()
        self.update_baselines = bool(update_baselines)
        self.action_trace = None
        self.flow_rules_context = (
            load_flow_rules_context(max_chars=2400, provider=profile.get('provider'))
            if ai_client else ''
        )
        self.rounds_executed = 0
        self.perf_samples = []
        self.spin_settle_times_ms = []
        self.video_start_monotonic = time.monotonic()
        self.video_start_iso = datetime.now(timezone.utc).isoformat()
        self.scenario = 'open-demo'
        self.page_host = urlsplit(profile['url']).hostname
        self.game_host = profile.get('iframe_host')
        self.game_box = None
        self.summary = {
            'game': profile.get('name'),
            'url': profile['url'],
            'persona': self.persona,
            'video_start_iso': self.video_start_iso,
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
            'video_offset_s': round(max(0.0, time.monotonic() - self.video_start_monotonic), 2),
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
        learned_frames = (self.profile.get('timing') or {}).get('settle_frames')
        if max_seconds >= 10 and isinstance(learned_frames, (int, float)) and 120 <= int(learned_frames) <= 300:
            frames = int(learned_frames)
        else:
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

    def clear_startup_modals(self, context='startup'):
        """Deterministically clear learned startup/intro/sound modals without requiring AI Vision."""
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        if not box:
            return 0
        clicks_spec = list(self.profile.get('startup_clicks') or [])
        if not clicks_spec:
            coords = self.profile.get('coords') or {}
            for key in ('sound_yes', 'yes', 'start', 'skip'):
                pt = coords.get(key)
                if isinstance(pt, dict) and pt.get('rx') is not None and pt.get('ry') is not None:
                    # Avoid clicking nearly identical points twice unless explicitly listed in startup_clicks
                    if not any(abs(float(pt['rx']) - float(c['rx'])) < 0.02 and abs(float(pt['ry']) - float(c['ry'])) < 0.02 for c in clicks_spec):
                        clicks_spec.append({'rx': float(pt['rx']), 'ry': float(pt['ry']), 'label': key})

        clicked = 0
        for idx, pt in enumerate(clicks_spec[:4], 1):
            _, _, live_box = self.detect_game_frame()
            live_box = live_box or box
            if not live_box:
                break
            cx = live_box['x'] + live_box['width'] * float(pt['rx'])
            cy = live_box['y'] + live_box['height'] * float(pt['ry'])
            self.click_coord(cx, cy)
            clicked += 1
            self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
            # Clear any chained DOM/OCR modal that appears right after clicking
            if idx == len(clicks_spec[:4]):
                self.recover_from_blocking_screen(f'{context}-post-{idx}')
        if not clicks_spec:
            for step in range(2):
                if not self.recover_from_blocking_screen(f'{context}-ocr-{step + 1}'):
                    break
        return clicked

    def start_demo(self):
        last_goto_err = None
        for attempt in range(3):
            try:
                self.page.goto(self.profile['url'], wait_until='domcontentloaded', timeout=45000)
                last_goto_err = None
                break
            except Exception as err:
                last_goto_err = err
                if attempt < 2:
                    self.page.wait_for_timeout(5000)
        if last_goto_err is not None:
            raise last_goto_err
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

        self.clear_startup_modals('startup')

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
        ws_ops = [
            op for op in ((self.profile.get('protocol') or {}).get('operations') or [])
            if op.get('transport') == 'websocket'
            and op.get('operation') in ('spin_init', 'free_spin', 'spin', 'play')
        ]

        def _is_ws_spin_frame(row, body):
            if row.get('kind') != 'websocket_frame' or row.get('direction') != 'framereceived':
                return False
            if ws_ops:
                if not isinstance(body, dict):
                    return False
                for op in ws_ops:
                    r_key = op.get('response_has_key')
                    if r_key and get_path(body, r_key) is None:
                        continue
                    resp_eq = op.get('response_equals')
                    if resp_eq and any(get_path(body, k) != v for k, v in resp_eq.items()):
                        continue
                    return True
                return False
            if isinstance(body, dict):
                # Exclude common non-spin WS control/chat/promo frames
                if 'Messages' in body:
                    return False
                if 'Response' in body and isinstance(body['Response'], dict):
                    resp_obj = body['Response']
                    if 'txID' not in resp_obj and ('behaviour' in resp_obj or 'PromotionalTools' in resp_obj):
                        return False
                return True
            return row.get('length', 0) >= 100

        ws_frames = [
            (dict(row, status=200), req, body)
            for row, req, body in self.capture.samples[start:]
            if _is_ws_spin_frame(row, body)
        ]
        return ws_frames

    def ai_locate_control(self, control_key, description):
        """Ask AI Vision (--API-key YES) to locate a missing control on the current screen."""
        if not self.ai_client or (self.ai_client.usage or {}).get('budget_exhausted'):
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

    def _play_through_free_spins(self, initial_left, start_idx=0, max_seconds=90):
        """Click bonus_start (or OCR fallback), complete all free spins (bounded by max_seconds), and dismiss bonus_continue."""
        deadline = time.monotonic() + float(max_seconds)
        bonus_start_xy = self.resolve_coord('bonus_start')
        if bonus_start_xy:
            self.wait_for_canvas_settled(max_seconds=3)
            self.click_coord(*bonus_start_xy)
            self.wait_for_canvas_settled(max_seconds=3)
        else:
            self.recover_from_blocking_screen('bonus-start')

        for fs_idx in range(1, max(int(initial_left), 1) + 5):
            if self.rounds_executed >= self.max_rounds or time.monotonic() >= deadline:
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
            for label in ('OK', 'Continue', 'Start', 'Close', 'Relaunch the game', 'RELAUNCH THE GAME', 'Reconnect', 'Try again'):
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

        # AI Vision fallback (only when --API-key YES and budget not exhausted) for icon-only buttons like skip/play
        if self.ai_client and not (self.ai_client.usage or {}).get('budget_exhausted') and live_box:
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
                    rx_v = round(float(vis['rx']), 4)
                    ry_v = round(float(vis['ry']), 4)
                    vx = live_box['x'] + live_box['width'] * rx_v
                    vy = live_box['y'] + live_box['height'] * ry_v
                    self.click_coord(vx, vy)
                    self.wait_for_canvas_settled(max_seconds=4)
                    lbl_v = str(vis.get('label', 'icon'))[:40]
                    fc_list = self.summary.setdefault('learned_fallback_clicks', [])
                    if not any(abs(x.get('rx', -1) - rx_v) < 0.02 and abs(x.get('ry', -1) - ry_v) < 0.02 for x in fc_list):
                        fc_list.append({'rx': rx_v, 'ry': ry_v, 'label': lbl_v})
                    self.record_scenario('FALLBACK-AI-VISION', 'LIVE', 'PASS', f'AI clicked "{lbl_v}" at ({vx:.1f}, {vy:.1f})', f'{shot_name}.png')
                    return True
            except Exception as err:
                self.record_scenario('FALLBACK-AI-VISION', 'LIVE', 'BLOCKED', f'AI vision fallback error: {err}')

        # Deterministic replay of previously AI-learned icon-only fallback clicks (used when --API-key NO)
        if not self.ai_client and live_box:
            for fc in ((self.profile.get('coords') or {}).get('fallback_clicks') or [])[:5]:
                if not isinstance(fc, dict) or fc.get('rx') is None or fc.get('ry') is None:
                    continue
                fx = live_box['x'] + live_box['width'] * float(fc['rx'])
                fy = live_box['y'] + live_box['height'] * float(fc['ry'])
                self.click_coord(fx, fy)
                self.wait_for_canvas_settled(max_seconds=3)
                self.record_scenario('FALLBACK-REPLAY', 'LIVE', 'PASS', f'Replayed learned icon click "{fc.get("label", "icon")}" at ({fx:.1f}, {fy:.1f})', f'{shot_name}.png')
                return True
        return False

    def play_pick_bonus(self, context_label, live_box=None):
        """Play through single- or multi-round interactive bonus mini-games until back in the base slot game."""
        _, _, box = self.detect_game_frame()
        box = box or live_box or self.game_box
        if not box:
            return False

        if self.ai_client:
            rules_hint = f'Slot Flow Rules:\n{self.flow_rules_context}\n\n' if self.flow_rules_context else ''
            recorded_bonus_steps = []
            for step_idx in range(1, 11):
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
                    if recorded_bonus_steps:
                        self.summary['learned_bonus_actions'] = recorded_bonus_steps[:10]
                    self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Interactive bonus completed and clicked "{cont["text"]}"', f'{probe}.png')
                    return True
                try:
                    vis = self.ai_client.vision_json(
                        self.destination / f'{probe}.png',
                        f'{rules_hint}'
                        f'The game iframe is {box} inside a 1920x1080 screenshot. '
                        'Determine if this screen is still an interactive bonus/mini-game (e.g. ROUND 1/3, pick an item, pull a vertical lever down, REVEAL, bonus summary) '
                        'or if it has already returned to the normal base slot reels. '
                        'If a vertical lever/slider handle needs to be pulled down, return {"status": "bonus", "action_type": "drag", "rx": float, "ry": float, "to_rx": float, "to_ry": float, "label": str}. '
                        'If a button or item needs a click, return {"status": "bonus", "action_type": "click", "rx": float, "ry": float, "label": str}. '
                        'If back in the base slot game, return {"status": "base_game", "rx": null, "ry": null, "label": "base_game"}. '
                        'All rx/ry/to_rx/to_ry are normalized 0..1 inside the iframe.',
                    )
                    if isinstance(vis, dict):
                        if vis.get('status') == 'base_game':
                            if recorded_bonus_steps:
                                self.summary['learned_bonus_actions'] = recorded_bonus_steps[:10]
                            self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Returned to base game after {step_idx - 1} interactive bonus step(s)', f'{probe}.png')
                            return True
                        if vis.get('rx') is not None and vis.get('ry') is not None:
                            rx_v = round(float(vis['rx']), 4)
                            ry_v = round(float(vis['ry']), 4)
                            vx = box['x'] + box['width'] * rx_v
                            vy = box['y'] + box['height'] * ry_v
                            if str(vis.get('action_type', 'click')).lower() == 'drag' and vis.get('to_rx') is not None and vis.get('to_ry') is not None:
                                trx_v = round(float(vis['to_rx']), 4)
                                try_v = round(float(vis['to_ry']), 4)
                                tx = box['x'] + box['width'] * trx_v
                                ty = box['y'] + box['height'] * try_v
                                self.page.mouse.move(vx, vy)
                                self.page.mouse.down()
                                self.page.mouse.move(tx, ty, steps=12)
                                self.page.mouse.up()
                                recorded_bonus_steps.append({
                                    'action_type': 'drag', 'rx': rx_v, 'ry': ry_v,
                                    'to_rx': trx_v, 'to_ry': try_v, 'label': str(vis.get('label', 'drag'))[:40],
                                })
                            else:
                                self.click_coord(vx, vy)
                                recorded_bonus_steps.append({
                                    'action_type': 'click', 'rx': rx_v, 'ry': ry_v,
                                    'label': str(vis.get('label', 'click'))[:40],
                                })
                            self.next_frame(90)
                            self.wait_for_canvas_settled(max_seconds=4)
                            continue
                except Exception:
                    break

        # Deterministic replay of AI-learned bonus action sequence (supports both click and drag levers in --API-key NO)
        learned_actions = (self.profile.get('coords') or {}).get('bonus_actions') or []
        for idx, act in enumerate(learned_actions[:10], 1):
            if not isinstance(act, dict) or act.get('rx') is None or act.get('ry') is None:
                continue
            ax = box['x'] + box['width'] * float(act['rx'])
            ay = box['y'] + box['height'] * float(act['ry'])
            if str(act.get('action_type', 'click')).lower() == 'drag' and act.get('to_rx') is not None and act.get('to_ry') is not None:
                tx = box['x'] + box['width'] * float(act['to_rx'])
                ty = box['y'] + box['height'] * float(act['to_ry'])
                self.page.mouse.move(ax, ay)
                self.page.mouse.down()
                self.page.mouse.move(tx, ty, steps=12)
                self.page.mouse.up()
            else:
                self.click_coord(ax, ay)
            self.next_frame(60)
            probe = f'bonus-replay-{context_label}-{idx}'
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
                    self.record_scenario('BONUS-PICK-COMPLETE', 'LIVE', 'PASS', f'Deterministic replay of learned bonus actions completed ("{cont["text"]}")', f'{probe}.png')
                    return True

        picks = (self.profile.get('coords') or {}).get('bonus_picks') or []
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
        """Delegate to suites.gameplay_suite.test_normal_spin."""
        return gameplay_suite.test_normal_spin(self, name, click_count=click_count)

    def _extract_round_id(self, body):
        """Extract canonical round/transaction ID from a spin response dict."""
        if not isinstance(body, dict):
            return None
        fmap_rid = ((self.profile.get('protocol') or {}).get('field_map') or {}).get('round_id')
        if fmap_rid:
            val = get_path(body, fmap_rid)
            if val is not None:
                return str(val)
        for k in ('tid', 'roundId', 'RoundId', 'round_id', 'txID', 'id'):
            if body.get(k) is not None:
                return str(body[k])
        for nested_path in ('Ticket.Id', 'Response.txID', 'MasterGameResponse.ID'):
            val = get_path(body, nested_path)
            if val is not None:
                return str(val)
        return None

    def _count_logical_spins(self, accepted_bodies, prior_round_ids=None):
        """Count distinct logical spin rounds (collapsing 2-phase calls and ignoring stale pre-spin WS acks)."""
        if not accepted_bodies:
            return 0
        if (self.profile.get('protocol') or {}).get('demo_constant_ids_allowed'):
            # On demo servers reusing a constant tid, collapse only 2-phase (win=0 -> win>0) pairs
            count = 0
            prev_win = None
            for body in accepted_bodies:
                w = self._extract_win_from_spin([body]) if isinstance(body, dict) else Decimal('0')
                if count > 0 and prev_win == 0 and w > 0:
                    prev_win = w
                    continue
                count += 1
                prev_win = w
            return count
        seen_ids = set()
        unidentified = 0
        for body in accepted_bodies:
            if not isinstance(body, dict):
                unidentified += 1
                continue
            rid = self._extract_round_id(body)
            if rid is not None:
                seen_ids.add(rid)
            else:
                unidentified += 1
        if prior_round_ids and seen_ids:
            new_ids = seen_ids - set(prior_round_ids)
            if new_ids:
                seen_ids = new_ids
        return len(seen_ids) + unidentified

    def _extract_numeric_from_spin(self, accepted_bodies, fmap_keys, fallback_paths):
        if not accepted_bodies:
            return None
        fmap = (self.profile.get('protocol') or {}).get('field_map') or {}
        candidates = [fmap.get(k) for k in fmap_keys] + list(fallback_paths)
        for body in reversed(accepted_bodies):
            if not isinstance(body, dict):
                continue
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
        """Close an open Bet Options modal using AI coord, cached bet_modal_close, OCR, or top-right fallback."""
        if isinstance(close_coord, dict) and close_coord.get('rx') is not None and close_coord.get('ry') is not None:
            rx, ry = round(float(close_coord['rx']), 4), round(float(close_coord['ry']), 4)
            self.profile.setdefault('coords', {})['bet_modal_close'] = {'rx': rx, 'ry': ry}
            self.click_coord(box['x'] + box['width'] * rx, box['y'] + box['height'] * ry)
            self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
            return
        cached_close = self.resolve_coord('bet_modal_close')
        if cached_close:
            self.click_coord(*cached_close)
            self.wait_for_canvas_settled(max_seconds=3, stable_checks=2)
            return
        shot = 'bet-modal-close-probe'
        self.screenshot(shot)
        btn = find_ocr_button(self.destination / f'{shot}.png', target_phrases=['CONFIRM', 'OK', 'DONE', 'CLOSE', 'APPLY'], iframe_box=box)
        if btn:
            self.click_coord(btn['x'], btn['y'])
        elif self.ai_client:
            ai_close = self.ai_locate_control('bet_modal_close', 'modal close (X), OK, or Confirm button')
            if ai_close:
                self.click_coord(*ai_close)
            else:
                self.page.keyboard.press('Escape')
        else:
            self.page.keyboard.press('Escape')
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

    def _run_modal_bet_suite(self):
        """BET-001..007 for games using a BET button -> modal scroll/block picker (e.g. Rival Gaming)."""
        return bet_suite._run_modal_bet_suite(self)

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
        if not self.ai_client or (self.ai_client.usage or {}).get('budget_exhausted'):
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
        return bet_suite.test_bet_adjustments(self)

    def _start_autoplay_if_modal(self, auto_xy, start_idx):
        """Click autoplay; if a count-selection modal appears, pick a small preset (5/10/25) & start."""
        self.click_coord(*auto_xy)
        self.next_frame(30)
        if self.wait_for(lambda: len(self.spin_requests_since(start_idx)) >= 1, seconds=4):
            return 'direct_toggle', None
        # Check if a preset modal opened
        _, _, box = self.detect_game_frame()
        box = box or self.game_box
        shot = 'autospin-dialog'
        self.screenshot(shot)
        chosen_preset = None
        if box:
            for preset in ('5', '10', '25'):
                btn = find_ocr_button(self.destination / f'{shot}.png', target_phrases=[preset], iframe_box=box)
                if btn:
                    self.click_coord(btn['x'], btn['y'])
                    self.next_frame(15)
                    chosen_preset = int(preset)
                    break
            start_btn = find_ocr_button(self.destination / f'{shot}.png', target_phrases=['START', 'PLAY', 'OK', 'AUTO'], iframe_box=box)
            if start_btn:
                self.click_coord(start_btn['x'], start_btn['y'])
                self.next_frame(20)
            elif self.ai_client and not self.spin_requests_since(start_idx):
                try:
                    vis = self.ai_client.vision_json(
                        self.destination / f'{shot}.png',
                        f'Game iframe is {box}. This is an Autoplay modal. Return {"rx": float|null, "ry": float|null, "preset": int|null} '
                        'to start Autoplay with the smallest spin count (5 or 10).',
                    )
                    if isinstance(vis, dict) and vis.get('rx') is not None and vis.get('ry') is not None:
                        self.click_coord(box['x'] + box['width'] * float(vis['rx']), box['y'] + box['height'] * float(vis['ry']))
                        chosen_preset = vis.get('preset') or chosen_preset
                except Exception:
                    pass
        return 'modal_preset', chosen_preset

    def run_autospin_suite(self):
        """AUTO-001..AUTO-006: bounded 3-spin start/stop, per-spin math, mocked insufficient balance, bonus & bet lock."""
        return autoplay_suite.test_autoplay_lifecycle(self)

    def run_settings_and_menu_suite(self):
        """SET-001..SET-005: inspect Menu/Settings (Sound mute, Turbo mode, History tab, Help/Rules & RTP)."""
        return ui_visual_suite.test_settings_and_menu(self)

    def run_slam_stop_test(self):
        """UX-001: Slam-stop reels mid-spin via rapid Spin/Space and verify single logical spin & clean math."""
        return gameplay_suite.test_slam_stop(self)

    def run_dynamic_paytable_scaling_test(self):
        """PAY-001: Verify paytable payout values scale cleanly (or remain multiplier-based) after bet increase."""
        return ui_visual_suite.test_dynamic_paytable_scaling(self)

    def run_viewport_audit(self):
        """UI-VIEWPORT: Verify game iframe fits without overflow or clipping across desktop/mobile viewports."""
        return ui_visual_suite.test_viewport_responsiveness(self)

    def run_paytable_capture(self):
        """Capture in-game Paytable and Help screens if coordinates are configured."""
        return ui_visual_suite.test_paytable_capture(self)

    def run_bonus_hunt(self, max_spins=20, reserve_rounds=5):
        """BONUS-HUNT: Spin up to max_spins rounds while reserving at least reserve_rounds for end-of-suite checks."""
        return gameplay_suite.test_bonus_hunt(self, max_spins=max_spins, reserve_rounds=reserve_rounds)

    def run_tab_background_check(self):
        """NEG-011: Verify game remains playable after brief tab backgrounding."""
        return recovery_suite.test_tab_background_recovery(self)

    def _run_ws_negative_suite(self):
        """NEG-005 / NEG-010 fault-injection for WebSocket games via Playwright page.route_web_socket."""
        return recovery_suite._run_ws_negative_suite(self)

    def run_mocked_negative_suite(self):
        """NEG-004..NEG-010: Fault-injection checks against a local mocked handler (never live provider)."""
        return recovery_suite.test_mocked_negative_faults(self)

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
        return recovery_suite.test_reload_recovery(self)

    def run_offline_reconnect_test(self):
        """NET-001: Simulate 3s offline outage via context.set_offline, restore network, and verify spin."""
        return recovery_suite.test_offline_reconnect(self)

    def run_slow_network_double_submit_test(self):
        """BOUNDARY-001: Emulate Slow-3G while double-clicking Spin and verify single accepted round."""
        return recovery_suite.test_slow_network_double_submit(self)

    def run_recovery_test(self):
        """Delegate to suites.recovery_suite.test_buy_feature_recovery."""
        return recovery_suite.test_buy_feature_recovery(self)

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
                    'For coords, rx/ry is the button center (0.0..1.0). For hud_regions, rx/ry MUST be the TOP-LEFT corner (NOT center) and ry+rh <= 1.0 inside the game iframe.',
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
                    sc_list = self.profile.setdefault('startup_clicks', [])
                    if len(sc_list) < 4:
                        sc_list.append({'rx': rx, 'ry': ry, 'label': str(act.get('label') or 'modal')})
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

    def _capture_trace_state(self):
        """Lightweight snapshot of observable state for action_trace.json reproducibility."""
        bodies = [b for r, _, b in self.spin_requests_since(0) if r.get('status') in (200, 201) and isinstance(b, dict)]
        bal = self._extract_balance_from_spin(bodies)
        bet = self._extract_bet_from_spin(bodies)
        return {
            'rounds_executed': self.rounds_executed,
            'balance': str(bal) if bal is not None else None,
            'bet': str(bet) if bet is not None else None,
            'error_count': len(self.summary.get('errors') or []),
        }

    def run_visual_hud_audit(self, label='hud-audit'):
        """Perfectionist visual oracle: check iframe/canvas bounds, HUD OCR readability, and optional AI Vision."""
        return ui_visual_suite.test_visual_hud_audit(self, label=label)

    def run_mid_spin_bet_change(self):
        """Chaotic oracle: click bet control immediately during an active spin and verify no soft-lock or bad balance."""
        return bet_suite.test_mid_spin_bet_change(self)

    def run_persona_plan(self, plan):
        """Execute a bounded persona plan while recording reproducible steps into action_trace.json."""
        budget = plan.get('budget') or {}
        max_actions = int(budget.get('max_actions', 20))
        max_vision = int(budget.get('max_vision_calls', 5))
        self.max_rounds = min(self.max_rounds, int(budget.get('max_rounds', self.max_rounds)))
        self.action_trace = ActionTraceRecorder(plan.get('persona', self.persona), max_actions=max_actions, max_vision_calls=max_vision)
        self.summary['persona'] = plan.get('persona', self.persona)
        self.summary['persona_meta'] = {
            'name': plan.get('name'),
            'focus_area': plan.get('focus_area'),
            'planner_mode': plan.get('planner_mode'),
            'budget': budget,
            'oracles': plan.get('oracles') or [],
        }
        (self.destination / 'persona_plan.json').write_text(json.dumps(plan, indent=2), encoding='utf-8')

        plan_steps = list(plan.get('steps') or [])
        if (self.persona == 'perfectionist' or self.update_baselines) and not any(s.get('action_type') == 'visual_hud_audit' for s in plan_steps):
            self.run_visual_hud_audit(label='base-game-initial')

        for step in plan_steps:
            if not self.action_trace.can_run_step():
                break
            atype = step.get('action_type')
            params = step.get('params') or {}
            state_before = self._capture_trace_state()
            t0 = time.monotonic()
            coords_used = None
            outcome = 'pass'
            detail = step.get('reason') or ''
            try:
                if atype == 'normal_spin':
                    coords_used = self.resolve_coord('spin')
                    res = self.run_spin_test(params.get('scenario') or f'{self.persona}-spin-{len(self.action_trace.entries)+1}', click_count=1)
                    outcome = 'pass' if res else 'inconclusive'
                elif atype == 'rapid_double_click':
                    coords_used = self.resolve_coord('spin')
                    res = self.run_spin_test(params.get('scenario') or f'{self.persona}-double-click', click_count=2)
                    outcome = 'pass' if (res and self._count_logical_spins(res) == 1) else ('fail' if res else 'inconclusive')
                elif atype == 'bet_adjustment':
                    coords_used = self.resolve_coord('bet_plus') or self.resolve_coord('bet_button')
                    self.run_bet_adjustment_suite()
                elif atype == 'mid_spin_bet_change':
                    coords_used = self.resolve_coord('bet_plus') or self.resolve_coord('bet_button')
                    outcome = self.run_mid_spin_bet_change()
                elif atype == 'autoplay':
                    coords_used = self.resolve_coord('autoplay')
                    self.run_autospin_suite()
                elif atype == 'settings_menu':
                    coords_used = self.resolve_coord('menu') or self.resolve_coord('paytable')
                    self.run_settings_and_menu_suite()
                elif atype == 'slam_stop':
                    coords_used = self.resolve_coord('spin')
                    self.run_slam_stop_test()
                elif atype == 'dynamic_paytable':
                    coords_used = self.resolve_coord('paytable')
                    self.run_dynamic_paytable_scaling_test()
                elif atype == 'paytable_inspect':
                    coords_used = self.resolve_coord('paytable')
                    self.run_paytable_capture()
                elif atype == 'viewport_audit':
                    self.run_viewport_audit()
                elif atype == 'visual_hud_audit':
                    outcome = self.run_visual_hud_audit(label=params.get('label') or f'step-{len(self.action_trace.entries)+1}')
                elif atype == 'bonus_hunt':
                    self.run_bonus_hunt(max_spins=int(params.get('max_spins', 15)), reserve_rounds=int(params.get('reserve_rounds', 4)))
                elif atype == 'tab_background':
                    self.run_tab_background_check()
                elif atype == 'offline_reconnect':
                    self.run_offline_reconnect_test()
                elif atype == 'slow_network_double_submit':
                    self.run_slow_network_double_submit_test()
                elif atype == 'reload_recovery':
                    self.run_reload_recovery_test()
                elif atype == 'mocked_negative':
                    self.run_mocked_negative_suite()
                elif atype == 'buy_feature_recovery':
                    if (self.profile.get('capabilities') or {}).get('buy_feature'):
                        self.run_recovery_test()
                    else:
                        outcome = 'skipped'
                elif atype == 'perf_heap_check':
                    self.collect_perf_snapshot(params.get('label') or f'{self.persona}-perf')
                else:
                    outcome = 'skipped'
                    detail = f'Unsupported action_type: {atype}'
            except Exception as err:
                outcome = 'error'
                detail = str(err)
            delay_ms = int((time.monotonic() - t0) * 1000)
            state_after = self._capture_trace_state()
            self.action_trace.record_step(
                action_type=atype,
                target_coords={'x': round(coords_used[0], 1), 'y': round(coords_used[1], 1)} if isinstance(coords_used, (tuple, list)) and len(coords_used) == 2 else None,
                delay_ms=delay_ms,
                state_before=state_before,
                state_after=state_after,
                outcome=outcome,
                detail=detail,
            )

    def finish(self):
        self.capture.flush()
        self.write_discovery_report()
        analysis = analyze_run_directory(self.destination, self.profile, summary_override=self.summary)
        self.summary['normalized_rounds'] = analysis['normalized_rounds']
        self.summary['financial_assertions'] = analysis['financial_assertions']
        self.summary['operation_counts'] = analysis['operation_counts']

        rows = [json.loads(line) for line in self.capture.output.read_text(encoding='utf-8').splitlines() if line.strip()]
        if self.profile.get('reconcile') in ('passive-ways', 'ways'):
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
        self.summary['video_duration_wall_s'] = round(max(1.0, time.monotonic() - self.video_start_monotonic), 2)
        self.summary['performance'] = summarize_performance(self.perf_samples, self.spin_settle_times_ms)
        if self.action_trace is not None:
            trace_path = self.action_trace.save(self.destination / 'action_trace.json')
            self.summary['action_trace'] = trace_path.name
            self.summary['action_trace_budget'] = self.action_trace.to_dict()['budget']
        (self.destination / 'summary.json').write_text(json.dumps(self.summary, indent=2), encoding='utf-8')
        report_path = write_human_reports(self.destination, self.summary, analysis)
        self.summary['report_md'] = str(report_path)


def _find_ffmpeg_binary():
    """Locate ffmpeg on PATH or inside Playwright's local browser cache."""
    found = shutil.which('ffmpeg')
    if found:
        return found
    local_app = os.environ.get('LOCALAPPDATA')
    if local_app:
        pw_cache = Path(local_app) / 'ms-playwright'
        if pw_cache.exists():
            for cand in pw_cache.glob('ffmpeg-*/ffmpeg*.exe'):
                return str(cand)
    return None


def _iso_offset_seconds(ts_iso, start_iso):
    """Compute seconds elapsed between start_iso and ts_iso."""
    if not ts_iso or not start_iso:
        return None
    try:
        t0 = datetime.fromisoformat(str(start_iso).replace('Z', '+00:00'))
        t1 = datetime.fromisoformat(str(ts_iso).replace('Z', '+00:00'))
        return round(max(0.0, (t1 - t0).total_seconds()), 2)
    except Exception:
        return None


def _probe_video_duration_s(ffmpeg, video_path):
    """Return actual encoded duration in seconds of a VFR WebM video via ffmpeg stderr."""
    try:
        proc = subprocess.run([ffmpeg, '-i', str(video_path)], capture_output=True, text=True, timeout=10)
        m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', proc.stderr or '')
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


def _sanitize_drawtext(text, max_len=110):
    cleaned = re.sub(r'[^A-Za-z0-9 _.,:/()=+\-#<>!?]', ' ', str(text or ''))
    cleaned = ' '.join(cleaned.split())[:max_len]
    return cleaned.replace('\\', '').replace(':', '\\:').replace("'", '')


def _finalize_run_video(destination, summary, video_dir, mode='on-fail', har_path=None):
    """Keep/trim 30s failure clips (VFR-scaled, with burned-in failure caption) and failure HAR; delete when all pass."""
    vdir = Path(video_dir)
    hpath = Path(har_path) if har_path else None
    videos = sorted(vdir.glob('*.webm')) if vdir.exists() else []

    fail_scenarios = [s for s in (summary.get('scenarios') or []) if str(s.get('status', '')).upper() == 'FAIL']
    fail_tests = [t for t in (summary.get('tests') or []) if str(t.get('status', '')).lower() == 'fail']
    fail_fin = [(k, v) for k, v in sorted((summary.get('financial_assertions') or {}).items()) if str((v or {}).get('status', '')).upper() == 'FAIL']
    has_failure = bool(fail_scenarios or fail_tests or fail_fin) or summary.get('status') == 'error'

    # Handle HAR export retention (keep only on failure unless mode == 'always')
    if hpath and hpath.exists():
        if mode != 'off' and (has_failure or mode == 'always'):
            kept_har = destination / 'failure_network.har'
            shutil.move(str(hpath), str(kept_har))
            summary['har_file'] = kept_har.name
        else:
            hpath.unlink(missing_ok=True)

    if not videos:
        shutil.rmtree(vdir, ignore_errors=True)
        if summary.get('har_file'):
            (destination / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        return

    raw_video = max(videos, key=lambda p: p.stat().st_size)
    if mode == 'off' or (mode == 'on-fail' and not has_failure):
        shutil.rmtree(vdir, ignore_errors=True)
        return

    ffmpeg = _find_ffmpeg_binary()
    clips = []
    targets = []
    for sc in fail_scenarios:
        if sc.get('video_offset_s') is not None:
            targets.append((sc.get('id'), float(sc['video_offset_s']), sc, str(sc.get('detail') or '')))
    for t in fail_tests:
        if t.get('video_offset_s') is not None:
            targets.append((t.get('scenario') or 'spin-fail', float(t['video_offset_s']), None, str(t.get('reason') or 'spin fail')))

    if fail_fin:
        start_iso = summary.get('video_start_iso')
        if not start_iso:
            samples = (summary.get('performance') or {}).get('samples') or []
            start_iso = samples[0].get('timestamp') if samples else None
        tests_by_sc = {t.get('scenario'): t for t in (summary.get('tests') or []) if t.get('scenario')}
        traffic_by_sc = {}
        t_path = destination / 'traffic.jsonl'
        if t_path.exists():
            for line in t_path.read_text(encoding='utf-8').splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if row.get('scenario') and row.get('timestamp'):
                        traffic_by_sc.setdefault(row['scenario'], row['timestamp'])
                except Exception:
                    pass
        analysis_data = {}
        ana_path = destination / 'normalized_analysis.json'
        if ana_path.exists():
            try:
                analysis_data = json.loads(ana_path.read_text(encoding='utf-8'))
            except Exception:
                analysis_data = {}
        norm_rounds = analysis_data.get('normalized_rounds') or summary.get('normalized_rounds') or []
        norm_recs = analysis_data.get('reconciliations') or []

        def _offset_for_scenario(sc_name):
            if not sc_name:
                return None
            t_entry = tests_by_sc.get(sc_name)
            if t_entry and t_entry.get('video_offset_s') is not None:
                return float(t_entry['video_offset_s'])
            return _iso_offset_seconds(traffic_by_sc.get(sc_name), start_iso)

        for fid, fval in fail_fin[:3]:
            fin_offset = None
            fdetail = str((fval or {}).get('detail') or '')
            if fid in ('FIN-004', 'FIN-005', 'FIN-001'):
                for cand in ('normal-spin-2', 'normal-spin-1', 'perfectionist-spin-2', 'diligent-spin-2'):
                    fin_offset = _offset_for_scenario(cand)
                    if fin_offset is not None:
                        break
            elif fid == 'FIN-012':
                fin_offset = _offset_for_scenario('rapid-double-click')
            else:
                failed_sc = None
                for idx_nr, rnd in enumerate(norm_rounds):
                    rec = (rnd.get('reconciliation') if isinstance(rnd, dict) else None) or (norm_recs[idx_nr] if idx_nr < len(norm_recs) else {})
                    if str((rec or {}).get('status', '')).upper() == 'FAIL':
                        failed_sc = rnd.get('scenario') or rnd.get('scenario_id')
                        break
                if failed_sc:
                    fin_offset = _offset_for_scenario(failed_sc)
            if fin_offset is not None:
                targets.append((fid, fin_offset, None, fdetail))

    if ffmpeg and targets:
        actual_vid_dur = _probe_video_duration_s(ffmpeg, raw_video)
        wall_dur = float(summary.get('video_duration_wall_s') or 0.0)
        vfr_scale = (actual_vid_dur / wall_dur) if (actual_vid_dur and wall_dur > 5.0 and actual_vid_dur < wall_dur * 0.95) else 1.0

        # Group/deduplicate targets whose clip windows overlap closely (<= 5s) so we never emit duplicate 30s videos
        grouped_targets = []
        seen_ids = set()
        for idx, (tid, offset, sc_ref, detail_txt) in enumerate(targets[:12], 1):
            safe_id = re.sub(r'[^a-zA-Z0-9_-]+', '-', str(tid or f'fail-{idx}')).strip('-')
            if safe_id in seen_ids:
                continue
            seen_ids.add(safe_id)
            mapped_offset = float(offset) * vfr_scale
            start_s = max(0.0, mapped_offset - 18.0)
            match_grp = next((g for g in grouped_targets if abs(g['start_s'] - start_s) <= 5.0), None)
            if match_grp is not None:
                match_grp['ids'].append(str(tid))
                if sc_ref is not None:
                    match_grp['sc_refs'].append(sc_ref)
                if detail_txt and str(detail_txt) not in match_grp['details']:
                    match_grp['details'].append(str(detail_txt))
            else:
                grouped_targets.append({
                    'safe_id': safe_id,
                    'ids': [str(tid)],
                    'offset': offset,
                    'start_s': start_s,
                    'sc_refs': [sc_ref] if sc_ref is not None else [],
                    'details': [str(detail_txt)] if detail_txt else [],
                })

        for grp in grouped_targets[:6]:
            start_s = grp['start_s']
            dur_s = 30.0
            clip_name = f"fail_{grp['safe_id']}.webm"
            clip_path = destination / clip_name
            merged_id = ' + '.join(grp['ids'])
            first_detail = grp['details'][0] if grp['details'] else ''
            caption = _sanitize_drawtext(f'FAIL {merged_id}: {first_detail}' if first_detail else f'FAIL {merged_id}')
            vf_filter = (
                f"drawbox=x=0:y=0:w=iw:h=36:color=black@0.72:t=fill,"
                f"drawtext=text='{caption}':fontcolor=yellow:fontsize=18:x=12:y=10"
            )
            proc = subprocess.run(
                [ffmpeg, '-y', '-i', str(raw_video), '-ss', f'{start_s:.2f}', '-t', f'{dur_s:.2f}',
                 '-vf', vf_filter, '-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '4', '-b:v', '1M', '-an', str(clip_path)],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0 or not clip_path.exists() or clip_path.stat().st_size < 10_000:
                proc = subprocess.run(
                    [ffmpeg, '-y', '-i', str(raw_video), '-ss', f'{start_s:.2f}', '-t', f'{dur_s:.2f}',
                     '-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '4', '-b:v', '1M', '-an', str(clip_path)],
                    capture_output=True,
                    text=True,
                )
            if proc.returncode != 0 or not clip_path.exists() or clip_path.stat().st_size < 10_000:
                proc = subprocess.run(
                    [ffmpeg, '-y', '-sseof', '-30', '-i', str(raw_video),
                     '-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '4', '-b:v', '1M', '-an', str(clip_path)],
                    capture_output=True,
                    text=True,
                )
            if proc.returncode == 0 and clip_path.exists() and clip_path.stat().st_size >= 10_000:
                clips.append({
                    'id': merged_id,
                    'file': clip_name,
                    'offset_s': grp['offset'],
                    'mapped_start_s': round(start_s, 2),
                    'caption': f'FAIL {merged_id}: {first_detail[:100]}' if first_detail else f'FAIL {merged_id}',
                })
                for sref in grp['sc_refs']:
                    sref['video_clip'] = clip_name
            elif clip_path.exists():
                clip_path.unlink(missing_ok=True)
    elif ffmpeg:
        clip_name = 'fail_tail_30s.webm'
        clip_path = destination / clip_name
        proc = subprocess.run(
            [ffmpeg, '-y', '-sseof', '-30', '-i', str(raw_video),
             '-c:v', 'libvpx', '-deadline', 'realtime', '-cpu-used', '4', '-b:v', '1M', '-an', str(clip_path)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and clip_path.exists() and clip_path.stat().st_size > 0:
            clips.append({'id': 'run-tail', 'file': clip_name, 'offset_s': 'last-30s'})

    if clips:
        summary['video_clips'] = clips
        summary.pop('video_file', None)
        shutil.rmtree(vdir, ignore_errors=True)
    else:
        kept = destination / 'failure_recording.webm'
        shutil.move(str(raw_video), str(kept))
        summary['video_file'] = kept.name
        shutil.rmtree(vdir, ignore_errors=True)

    (destination / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    try:
        from generate_report import build_report
        build_report(run_dir=destination)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', help='Game ID from profiles/games_config.json.')
    parser.add_argument('--game-config', help='Optional path to a custom games_config.json file.')
    parser.add_argument('--list-games', action='store_true', help='List all game IDs registered in games_config.json and exit.')
    parser.add_argument('--profile', help='Path to a game profile JSON (overrides --game).')
    parser.add_argument('--url', help='Demo page URL (overrides profile/config URL, or auto-creates a generic profile).')
    parser.add_argument('--discover', action='store_true', help='Capture iframe host, bounding box, screenshots, and all API endpoints.')
    parser.add_argument('--calibrate', action='store_true', help='Interactive click-to-capture button coordinates into profiles/<game>.json.')
    parser.add_argument('--calibrate-keys', help='Comma-separated control keys to calibrate (e.g., spin,buy_feature,buy_confirm).')
    parser.add_argument('--suite', choices=['smoke', 'core', 'bet', 'autospin', 'viewports', 'negative', 'full', 'all'], default='smoke',
                        help='Automated test suite to execute ("all" runs every feature including bonus hunt & recovery).')
    parser.add_argument('--persona', choices=['standard', 'perfectionist', 'diligent', 'chaotic', 'all'], default='standard',
                        help='QA persona to run (default: standard preserves existing suite behavior; "all" runs perfectionist, diligent, chaotic).')
    parser.add_argument('--threads', '--workers', dest='threads', type=int, default=1,
                        help='Number of concurrent worker threads when --persona all is used (e.g. --threads 3).')
    parser.add_argument('--record-video', choices=['on-fail', 'always', 'off'], default='on-fail',
                        help='Screen recording policy: on-fail (default, trims/keeps only failed runs and deletes passed videos), always, or off.')
    parser.add_argument('--spins', type=int, default=1, help='Number of normal spins before double-click test.')
    parser.add_argument('--max-rounds', type=int, default=20, help='Conservative upper bound on live rounds per run.')
    parser.add_argument('--hunt-bonus', action='store_true', help='Spin until a free-spin/bonus feature triggers (bounded by --bonus-max-spins).')
    parser.add_argument('--bonus-max-spins', type=int, default=20, help='Maximum spins for --hunt-bonus.')
    parser.add_argument('--recovery', action='store_true', help='Also buy a feature and test 2s disconnect recovery.')
    parser.add_argument('--headless', action='store_true', help='Run Chromium headless (headed is recommended for WebGL/canvas).')
    parser.add_argument('--API-key', dest='api_key', type=str.upper, choices=['NO', 'YES'], default='NO',
                        help='Enable AI Vision/Protocol involvement (YES prompts or reads OPENAI_API_KEY/ANTHROPIC_API_KEY).')
    parser.add_argument('--ai-provider', choices=['auto', 'openai', 'anthropic'], default='auto',
                        help='AI provider to use when --API-key YES.')
    parser.add_argument('--ai-model', help='Optional explicit AI model ID (e.g. claude-haiku-5-5, gpt-6.1-terra).')
    parser.add_argument('--offline-analyze', help='Re-analyze an existing run directory without launching a browser.')
    parser.add_argument('--replay', help='Path to an action_trace.json file to deterministically replay.')
    parser.add_argument('--update-baselines', action='store_true', help='Save/refresh visual regression baselines for this game.')
    args = parser.parse_args()

    if args.list_games:
        games = (load_games_config(args.game_config).get('games') or {})
        for gid, info in sorted(games.items()):
            print(f"{gid:16} | {info.get('provider', '-'):12} | {info.get('url')}")
        return

    ai_client = resolve_ai_client(args.api_key, provider_hint=args.ai_provider, model=args.ai_model)
    inferred_game = args.game
    if not inferred_game and args.replay:
        # Infer game_id from evidence/network/auto-runs/<game>/<run>/action_trace.json
        rp = Path(args.replay).resolve()
        if len(rp.parents) >= 2 and rp.parents[2].name == 'auto-runs':
            inferred_game = rp.parents[1].name
    profile = load_profile(args.profile, args.url, game_id=inferred_game, config_path=args.game_config)

    if args.offline_analyze:
        analysis = analyze_run_directory(args.offline_analyze, profile)
        hermes = learn_from_run(args.offline_analyze, game_id=profile.get('name'), profile_path=args.profile, ai_client=ai_client)
        print(json.dumps({'analysis': analysis, 'hermes': hermes}, indent=2))
        return

    game_slug = slugify(profile.get('name', 'game'))
    personas_to_run = list_persona_ids() if args.persona == 'all' else [args.persona]
    persona_run_dirs = {}

    def _execute_one_persona(active_persona):
        local_profile = copy.deepcopy(profile)
        persona_soul = load_persona_soul(active_persona) if active_persona != 'standard' else ''
        persona_ai = (
            AIProviderClient(
                ai_client.provider,
                ai_client.api_key,
                model=ai_client.model,
                max_calls=ai_client.max_calls,
                system_prompt=persona_soul or None,
            )
            if ai_client is not None else None
        )
        run_stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        suffix = f'-{active_persona}' if active_persona != 'standard' else ''
        destination = ROOT / 'evidence/network/auto-runs' / game_slug / f'{run_stamp}{suffix}'
        destination.mkdir(parents=True, exist_ok=False)

        effective_max_rounds = max(args.max_rounds, 40) if args.suite == 'all' else args.max_rounds
        with sync_playwright() as playwright:
            launch_args = ['--force-device-scale-factor=1', '--window-size=1920,1080']
            custom_exe = os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
            browser = None
            if custom_exe:
                browser = playwright.chromium.launch(headless=args.headless, executable_path=custom_exe, args=launch_args)
            else:
                try:
                    browser = playwright.chromium.launch(headless=args.headless, args=launch_args)
                except Exception as launch_err:
                    print(f'[WARN] Default Chromium launch failed ({type(launch_err).__name__}); scanning alternate Chromium builds...')
                    search_roots = []
                    if os.environ.get('PLAYWRIGHT_BROWSERS_PATH'):
                        search_roots.append(Path(os.environ['PLAYWRIGHT_BROWSERS_PATH']))
                    local_app = os.environ.get('LOCALAPPDATA')
                    if local_app:
                        search_roots.append(Path(local_app) / 'ms-playwright')
                    candidates = []
                    for sroot in search_roots:
                        if sroot.exists():
                            candidates.extend(sorted(sroot.glob('chromium-*/chrome-win64/chrome.exe'), reverse=True))
                    for cand in candidates:
                        try:
                            browser = playwright.chromium.launch(headless=args.headless, executable_path=str(cand), args=launch_args)
                            print(f'[INFO] Using Playwright Chromium build: {cand}')
                            break
                        except Exception:
                            browser = None
                    if browser is None:
                        print('[WARN] Alternate Chromium builds unavailable; falling back to system Chrome...')
                        browser = playwright.chromium.launch(headless=args.headless, channel='chrome', args=launch_args)
            video_dir = destination / '_video_tmp'
            har_tmp = destination / '_har_tmp.har'
            ctx_kwargs = {'viewport': {'width': 1920, 'height': 1080}, 'device_scale_factor': 1}
            if args.record_video != 'off':
                video_dir.mkdir(parents=True, exist_ok=True)
                ctx_kwargs['record_video_dir'] = str(video_dir)
                ctx_kwargs['record_video_size'] = {'width': 1280, 'height': 720}
                ctx_kwargs['record_har_path'] = str(har_tmp)
            try:
                context = browser.new_context(**ctx_kwargs)
                try:
                    page = context.new_page()
                except Exception as page_err:
                    print(f'[WARN] context.new_page() failed ({type(page_err).__name__}); retrying once...')
                    try:
                        context.close()
                    except Exception:
                        pass
                    context = browser.new_context(**ctx_kwargs)
                    page = context.new_page()
                runner = AutoDemoRunner(page, destination, local_profile, discover=(args.discover or args.calibrate), max_rounds=effective_max_rounds, ai_client=persona_ai, persona=active_persona, update_baselines=args.update_baselines)
                try:
                    runner.start_demo()
                    explicit_keys = [k.strip() for k in args.calibrate_keys.split(',') if k.strip()] if args.calibrate_keys else None
                    if args.calibrate or explicit_keys:
                        runner.calibrate_profile(keys=explicit_keys)
                    elif not args.discover:
                        needed = required_coords_for_run(local_profile, args.suite, recovery=(args.recovery or args.suite == 'all'))
                        missing = [k for k in needed if k not in (local_profile.get('coords') or {})]
                        if missing:
                            if persona_ai:
                                print(f'[{active_persona}] Missing coordinates {missing}; AI taking over profile onboarding...')
                                if not runner.ai_onboard_profile():
                                    print(f'[{active_persona}] AI onboarding incomplete for {missing}; continuing with OCR/AI runtime fallback (pass --calibrate for manual capture).')
                            else:
                                print(f'[{active_persona}] Missing coordinates {missing}; continuing without blocking manual calibration (pass --calibrate to capture manually).')
                        runner.collect_perf_snapshot('run-start')
                        if args.replay:
                            plan = build_plan_from_action_trace(args.replay)
                            runner.run_persona_plan(plan)
                        elif active_persona != 'standard':
                            plan = build_persona_plan(active_persona, profile=local_profile, flow_rules=runner.flow_rules_context, ai_client=persona_ai)
                            runner.run_persona_plan(plan)
                        else:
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
                                runner.run_settings_and_menu_suite()
                                runner.run_dynamic_paytable_scaling_test()
                                runner.run_viewport_audit()
                            if args.suite in ('core', 'full', 'all'):
                                runner.run_slam_stop_test()
                            if args.hunt_bonus or args.suite == 'all':
                                runner.run_bonus_hunt(max_spins=args.bonus_max_spins, reserve_rounds=5)
                            if args.suite in ('negative', 'full', 'all'):
                                runner.run_tab_background_check()
                                runner.run_offline_reconnect_test()
                                runner.run_slow_network_double_submit_test()
                                runner.run_reload_recovery_test()
                                runner.run_mocked_negative_suite()
                            if args.recovery or (args.suite == 'all' and (local_profile.get('capabilities') or {}).get('buy_feature')):
                                runner.run_recovery_test()
                    runner.summary['status'] = 'completed'
                except Exception as error:
                    runner.summary['status'] = 'error'
                    runner.summary['error'] = str(error)
                    raise
                finally:
                    runner.finish()
                    context.close()
                    _finalize_run_video(destination, runner.summary, video_dir, mode=args.record_video, har_path=har_tmp)
            finally:
                browser.close()

        hermes = learn_from_run(destination, game_id=local_profile.get('name'), profile_path=args.profile, ai_client=persona_ai, persona=active_persona if active_persona != 'standard' else None)
        print(f'[{active_persona}] Evidence saved to {destination}')
        print(f'[{active_persona}] Human-readable report: {destination / "report.md"}')
        print(f'[{active_persona}] Hermes Learn & Improve: {hermes["hermes_report"]} (learned={len(hermes["learned_fields"])})')
        return destination

    workers = max(1, int(args.threads))
    if workers > 1 and len(personas_to_run) > 1:
        print(f'Running {len(personas_to_run)} personas concurrently with {min(workers, len(personas_to_run))} threads...')
        with ThreadPoolExecutor(max_workers=min(workers, len(personas_to_run))) as pool:
            futs = {pool.submit(_execute_one_persona, p): p for p in personas_to_run}
            for fut in as_completed(futs):
                p = futs[fut]
                persona_run_dirs[p] = fut.result()
    else:
        for active_persona in personas_to_run:
            persona_run_dirs[active_persona] = _execute_one_persona(active_persona)

    if len(persona_run_dirs) > 1:
        synth = synthesize_cross_persona(persona_run_dirs, game_id=profile.get('name'), ai_client=ai_client)
        game_auto_dir = ROOT / 'evidence/network/auto-runs' / game_slug
        summary_out = game_auto_dir / 'persona_summary.json'
        summary_out.write_text(json.dumps(synth, indent=2), encoding='utf-8')
        reports_dir = ROOT / 'evidence/reports'
        reports_dir.mkdir(parents=True, exist_ok=True)
        comp_html = render_persona_comparison_html(synth, game_dir=game_auto_dir, report_dir=reports_dir)
        report_out = reports_dir / 'persona_run_report.html'
        report_out.write_text(comp_html, encoding='utf-8')
        (reports_dir / f'persona_run_report_{game_slug}.html').write_text(comp_html, encoding='utf-8')
        print(f'Multi-Persona Summary saved to {summary_out}')
        print(f'Multi-Persona Comparison Report saved to {report_out}')


if __name__ == '__main__':
    main()
