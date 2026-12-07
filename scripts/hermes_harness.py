"""Hermes Learn & Improve harness: post-run deterministic + optional AI-assisted self-improvement."""

from contextlib import contextmanager
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / 'profiles'
MEMORY_DIR = ROOT / 'memory'
KNOWLEDGE_PATH = MEMORY_DIR / 'hermes_knowledge.json'
FLOW_RULES_PATH = ROOT / 'SLOT_GAME_FLOW_RULES.md'


@contextmanager
def _cross_process_lock(lock_path, timeout_s=15.0):
    """Lightweight exclusive-create file lock safe across concurrent OS processes."""
    lp = Path(lock_path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    fd = None
    while True:
        try:
            fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                try:
                    lp.unlink(missing_ok=True)
                except OSError:
                    pass
                break
            time.sleep(0.05)
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                lp.unlink(missing_ok=True)
            except OSError:
                pass


def load_flow_rules_context(rules_path=None, max_chars=2400):
    """Load concise slot flow rules from SLOT_GAME_FLOW_RULES.md for AI prompts."""
    path = Path(rules_path) if rules_path else FLOW_RULES_PATH
    if not path.exists():
        return ''
    lines = [ln.strip() for ln in path.read_text(encoding='utf-8').splitlines() if ln.strip() and not ln.strip().startswith('---')]
    text = '\n'.join(lines)
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit('\n', 1)[0]


_FLOW_STOPWORDS = {
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'before', 'by', 'can', 'for', 'from',
    'game', 'games', 'if', 'in', 'instead', 'into', 'is', 'it', 'of', 'on', 'or',
    'rather', 'slot', 'than', 'that', 'the', 'then', 'to', 'when', 'with',
}


def _rule_tokens(text):
    tokens = set(re.findall(r'[a-z0-9_]+', text.lower()))
    return {t for t in tokens if len(t) > 1 and t not in _FLOW_STOPWORDS}


def append_learned_flow_rule(rule_text, game_id=None, rules_path=None):
    """Append a non-duplicate learned flow rule under '## 6. Auto-Learned Rules (Hermes)'."""
    cleaned = ' '.join(str(rule_text or '').split()).strip(' -*')
    if len(cleaned) < 12:
        return False
    path = Path(rules_path) if rules_path else FLOW_RULES_PATH
    existing = path.read_text(encoding='utf-8') if path.exists() else '# Slot Game QA Flow Rules\n'
    norm_new = re.sub(r'[^a-z0-9]+', ' ', cleaned.lower()).strip()
    tok_new = _rule_tokens(cleaned)
    for line in existing.splitlines():
        norm_line = re.sub(r'[^a-z0-9]+', ' ', line.lower()).strip()
        if norm_new and (norm_new in norm_line or (len(norm_line) > 20 and norm_line in norm_new)):
            return False
        tok_line = _rule_tokens(line)
        if tok_new and tok_line:
            jaccard = len(tok_new & tok_line) / len(tok_new | tok_line)
            overlap = len(tok_new & tok_line) / min(len(tok_new), len(tok_line))
            if jaccard >= 0.35 or overlap >= 0.55:
                return False

    section = '## 6. Auto-Learned Rules (Hermes)'
    entry = f'- **[{game_id or "slot"}]** {cleaned}'
    if section in existing:
        updated = existing.rstrip() + '\n' + entry + '\n'
    else:
        updated = existing.rstrip() + f'\n\n---\n\n{section}\n{entry}\n'
    path.write_text(updated, encoding='utf-8')
    return True

SPIN_KEYWORDS = ('placebet', 'spin', 'play', 'bet', 'round', 'slotsservice')
LOAD_KEYWORDS = ('loadgame', 'authorize', 'config', 'init', 'sessionservice')


def _flatten_json_paths(obj, prefix=''):
    paths = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f'{prefix}.{k}' if prefix else k
            if isinstance(v, dict):
                paths.extend(_flatten_json_paths(v, p))
            else:
                paths.append(p)
    return paths


def _infer_protocol_from_artifacts(discovery, traffic_rows):
    """Deterministically infer extra_api_hosts, candidate endpoints, and field_map paths."""
    iframe_host = (discovery.get('detected_iframe') or {}).get('host')
    page_host = urlsplit(discovery.get('url') or '').hostname
    ignore_hosts = {page_host, 'slotsplay.app', 'ajax.googleapis.com', None}

    api_hosts = set()
    spin_candidates = []
    load_candidates = []

    for item in discovery.get('http_endpoints') or []:
        ep = item.get('endpoint', '')
        parts = ep.split(' ', 1)
        if len(parts) != 2:
            continue
        method, url = parts
        parsed = urlsplit(url)
        host = parsed.hostname
        path = parsed.path
        if host and host not in ignore_hosts and host != iframe_host and method == 'POST':
            api_hosts.add(host)
        if method == 'POST' and host not in ignore_hosts:
            low = path.lower()
            if any(kw in low for kw in LOAD_KEYWORDS):
                load_candidates.append(path)
            elif any(kw in low for kw in SPIN_KEYWORDS):
                spin_candidates.append((item.get('count', 1), path))

    spin_candidates.sort(reverse=True)
    inferred_endpoints = {}
    if spin_candidates:
        inferred_endpoints['spin'] = spin_candidates[0][1]
    if load_candidates:
        inferred_endpoints['load'] = load_candidates[0]

    # Scan POST JSON responses for common balance/win/bet/matrix paths (ignore static GET config.json)
    all_paths = []
    for row in traffic_rows:
        if row.get('kind') == 'http' and row.get('method') == 'POST' and isinstance(row.get('response'), dict):
            all_paths.extend(_flatten_json_paths(row['response']))

    field_map = {}
    for key, patterns in (
        ('round_id', ('roundid', 'tid', 'txid')),
        ('balance_after', ('balanceafter', 'updatedbalance', 'newbalance', 'balance')),
        ('balance_before', ('balancebefore', 'oldbalance')),
        ('total_bet', ('totalbet', 'betamount', 'actioncost', 'stake')),
        ('total_win', ('totalwinamount', 'totalwin', 'winamount', 'win')),
        ('err_code', ('errcode', 'error')),
        ('free_spins_left', ('roundsleftafter', 'freespins_won', 'freespins', 'freespinsleft')),
        ('matrix', ('matrix', 'reels', 'symbols')),
    ):
        for pat in patterns:
            matched = next((p for p in all_paths if p.split('.')[-1].lower() == pat or (len(pat) > 4 and pat in p.split('.')[-1].lower())), None)
            if matched:
                field_map.setdefault(key, matched)
                break

    return {
        'iframe_host': iframe_host,
        'extra_api_hosts': sorted(api_hosts),
        'endpoints': inferred_endpoints,
        'field_map': field_map,
        'websockets': discovery.get('websockets') or [],
        'transport': 'websocket' if (discovery.get('websockets') and not inferred_endpoints.get('spin')) else 'http',
    }


def _diagnose_run(summary, analysis, inferred):
    """Identify blockers and actionable improvement suggestions."""
    diagnostics = []
    tests = summary.get('tests') or []
    scenarios = summary.get('scenarios') or []
    rounds = analysis.get('normalized_rounds') or []

    if tests and not rounds:
        if inferred.get('websockets'):
            diagnostics.append('Game uses WebSockets; extend normalize_rounds to parse websocket_frame payloads.')
        else:
            diagnostics.append('Zero spin requests captured; likely blocked by an intro/splash screen (e.g. icon-only skip) or wrong spin coordinates.')

    for sc in scenarios:
        if sc.get('id') in ('BET-001', 'BET-002') and sc.get('status') in ('FAIL', 'BLOCKED'):
            diagnostics.append(f"{sc['id']} {sc['status']}: verify bet_plus/bet_minus coordinates or increase post-win settle frames.")
        if sc.get('id') == 'BONUS-TRIGGER' and sc.get('status') == 'BLOCKED':
            diagnostics.append('BONUS-TRIGGER blocked by modal; verify autospin_close / paytable_close / OCR fallback.')

    fin = analysis.get('financial_assertions') or {}
    if (fin.get('FIN-001') or {}).get('status') == 'NOT_OBSERVED':
        diagnostics.append('HUD OCR not active (FIN-001/004/005 NOT_OBSERVED); configure hud_regions in game profile.')

    return diagnostics


def _ai_enrich_profile(ai_client, run_path, profile, summary, discovery, traffic_rows):
    """Use Vision + Text LLM to propose missing coordinates, hud_regions, protocol, and paytable."""
    ai_findings = {}
    box = summary.get('fullscreen_bounding_box') or summary.get('detected_iframe', {}).get('bounding_box')
    box_note = f'The game iframe bounding box inside the 1920x1080 image is {box}.' if box else ''
    ui_prompt = (
        'Inspect this slot game screenshot. '
        'First classify screen_type as "intro_splash", "base_game", or "modal". '
        f'{box_note} '
        'Return normalized coordinates (rx, ry in 0.0..1.0 relative to the game iframe) for any visible controls: '
        'start (or skip icon), spin, bet_plus, bet_minus, autoplay, paytable, help, buy_feature. '
        'Also return hud_regions (rx, ry, rw, rh in 0.0..1.0) for balance, win, bet boxes if visible. '
        'JSON schema: {"screen_type": str, "coords": {key: {"rx": float, "ry": float} or null}, '
        '"hud_regions": {key: {"rx": float, "ry": float, "rw": float, "rh": float}}}'
    )

    ready_img = run_path / 'base-game-ready.png'
    if ready_img.exists():
        try:
            ai_findings['vision_ui'] = ai_client.vision_json(ready_img, ui_prompt)
        except Exception as err:
            ai_findings['vision_ui_error'] = str(err)

    # If base-game-ready.png was an intro_splash/modal, also inspect a later gameplay screenshot
    v_ui = ai_findings.get('vision_ui') or {}
    if v_ui.get('screen_type') in ('intro_splash', 'modal', None):
        for cand_name in ('normal-spin-2-before.png', 'normal-spin-2-settled.png', 'viewport-desktop.png', 'ocr-fallback-normal-spin-2.png'):
            cand = run_path / cand_name
            if cand.exists():
                try:
                    gameplay_ui = ai_client.vision_json(cand, ui_prompt)
                    if gameplay_ui.get('screen_type') == 'base_game':
                        ai_findings['vision_gameplay_ui'] = gameplay_ui
                        ai_findings['vision_gameplay_source'] = cand_name
                        break
                except Exception as err:
                    ai_findings['vision_gameplay_error'] = str(err)

    paytable_img = run_path / 'rules-paytable.png'
    if paytable_img.exists() and not profile.get('math'):
        pt_prompt = (
            'Extract the slot paytable multipliers from this image into JSON: '
            '{"wild": str|null, "scatter": str|null, "symbols": [{"name": str, "payouts": {"3": num, "4": num, "5": num}}], '
            '"free_spins": {"3": int, "4": int, "5": int}|null}.'
        )
        try:
            ai_findings['math_draft'] = ai_client.vision_json(paytable_img, pt_prompt)
        except Exception as err:
            ai_findings['math_draft_error'] = str(err)

    if not (profile.get('endpoints') or {}).get('spin') and traffic_rows:
        sample_http = [
            {'kind': r.get('kind'), 'method': r.get('method'), 'url': r.get('url'), 'status': r.get('status'),
             'direction': r.get('direction'),
             'req_keys': list((r.get('request') or {}).keys()) if isinstance(r.get('request'), dict) else [],
             'resp_paths': _flatten_json_paths(r.get('response'))[:35]}
            for r in traffic_rows
            if (r.get('kind') == 'http' or (r.get('kind') == 'websocket_frame' and (r.get('request') is not None or r.get('response') is not None)))
        ][:25]
        proto_prompt = (
            'Given these observed HTTP endpoints and response JSON paths from an HTML5 slot game, '
            'identify the spin endpoint path, load endpoint path, and field_map for balance_before, balance_after, '
            'total_bet, total_win, free_spins_left, matrix. '
            f'Data: {json.dumps(sample_http)}'
        )
        try:
            ai_findings['protocol'] = ai_client.text_json(proto_prompt)
        except Exception as err:
            ai_findings['protocol_error'] = str(err)

    return ai_findings


def learn_from_run(run_dir, game_id=None, profile_path=None, ai_client=None, apply_updates=True, knowledge_path=None, rules_path=None):
    """Analyze a completed run, update profile safely, persist Hermes knowledge, and write hermes_report.md."""
    run_path = Path(run_dir)
    discovery = json.loads((run_path / 'discovery.json').read_text(encoding='utf-8')) if (run_path / 'discovery.json').exists() else {}
    summary = json.loads((run_path / 'summary.json').read_text(encoding='utf-8')) if (run_path / 'summary.json').exists() else {}
    analysis = json.loads((run_path / 'normalized_analysis.json').read_text(encoding='utf-8')) if (run_path / 'normalized_analysis.json').exists() else {}
    traffic_rows = (
        [json.loads(l) for l in (run_path / 'traffic.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
        if (run_path / 'traffic.jsonl').exists() else []
    )

    game_name = game_id or summary.get('game') or analysis.get('game') or 'unknown'
    target_profile_path = Path(profile_path) if profile_path else (PROFILES_DIR / f'{game_name}.json')
    if target_profile_path.exists():
        profile = json.loads(target_profile_path.read_text(encoding='utf-8'))
    else:
        profile = {
            'name': game_name,
            'url': summary.get('url') or discovery.get('url') or '',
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

    inferred = _infer_protocol_from_artifacts(discovery, traffic_rows)
    diagnostics = _diagnose_run(summary, analysis, inferred)
    ai_findings = _ai_enrich_profile(ai_client, run_path, profile, summary, discovery, traffic_rows) if ai_client else {}

    learned_fields = []
    if apply_updates:
        if not profile.get('iframe_host') and inferred.get('iframe_host'):
            profile['iframe_host'] = inferred['iframe_host']
            learned_fields.append(f"iframe_host={inferred['iframe_host']}")

        existing_hosts = set(profile.get('extra_api_hosts') or [])
        new_hosts = [h for h in inferred.get('extra_api_hosts', []) if h not in existing_hosts]
        if new_hosts:
            profile['extra_api_hosts'] = sorted(existing_hosts | set(new_hosts))
            learned_fields.append(f'extra_api_hosts+={new_hosts}')

        endpoints = profile.setdefault('endpoints', {})
        for k, v in (inferred.get('endpoints') or {}).items():
            if not endpoints.get(k):
                endpoints[k] = v
                learned_fields.append(f'endpoints.{k}={v}')

        if inferred.get('field_map'):
            proto = profile.setdefault('protocol', {})
            fmap = proto.setdefault('field_map', {})
            for k, v in inferred['field_map'].items():
                if not fmap.get(k):
                    fmap[k] = v
                    learned_fields.append(f'protocol.field_map.{k}={v}')

        if inferred.get('transport') == 'websocket':
            proto = profile.setdefault('protocol', {})
            if not proto.get('transport'):
                proto['transport'] = 'websocket'
                learned_fields.append('protocol.transport=websocket')

        # Merge AI Vision coordinates & HUD regions (prefer gameplay screenshot over intro_splash)
        for ui_key in ('vision_ui', 'vision_gameplay_ui'):
            v_ui = ai_findings.get(ui_key) or {}
            if isinstance(v_ui.get('coords'), dict):
                coords = profile.setdefault('coords', {})
                for k, v in v_ui['coords'].items():
                    target_key = 'start' if (k == 'skip' and coords.get('start') is None) else k
                    if coords.get(target_key) is None and isinstance(v, dict) and 'rx' in v and 'ry' in v:
                        coords[target_key] = {'rx': round(float(v['rx']), 4), 'ry': round(float(v['ry']), 4)}
                        learned_fields.append(f'ai.coords.{target_key}')
            if v_ui.get('screen_type') == 'base_game' and isinstance(v_ui.get('hud_regions'), dict) and not profile.get('hud_regions'):
                valid_hud = {
                    k: v for k, v in v_ui['hud_regions'].items()
                    if isinstance(v, dict) and all(f in v for f in ('rx', 'ry', 'rw', 'rh'))
                }
                if valid_hud:
                    profile['hud_regions'] = valid_hud
                    learned_fields.append(f'ai.hud_regions={list(valid_hud.keys())}')

        if ai_findings.get('math_draft') and not profile.get('math_draft'):
            profile['math_draft'] = ai_findings['math_draft']
            learned_fields.append('ai.math_draft')

        if ai_client and (diagnostics or any(t.get('status') == 'inconclusive' for t in summary.get('tests', []))):
            existing_rules = load_flow_rules_context(rules_path=rules_path, max_chars=2400)
            blockers = [
                f"{s.get('id')}:{s.get('status')}:{s.get('detail', '')}"
                for s in summary.get('scenarios', []) if s.get('status') in ('BLOCKED', 'FAIL')
            ][:8]
            inconc = [t.get('scenario') for t in summary.get('tests', []) if t.get('status') == 'inconclusive'][:6]
            rule_prompt = (
                f'Game: {game_name}. Diagnostics: {diagnostics}. Blockers: {blockers}. Inconclusive: {inconc}.\n'
                f'Existing Slot QA Flow Rules:\n{existing_rules}\n\n'
                'If this run revealed a genuinely NEW reusable slot UI, bonus-mode, or protocol rule NOT already covered above, '
                'return {"new_rule": "<1 concise actionable sentence>"}. '
                'Do NOT rephrase or repeat any existing rule (such as parsing websocket_frame payloads). Return {"new_rule": null} if already covered.'
            )
            try:
                rule_res = ai_client.text_json(rule_prompt)
                new_rule = rule_res.get('new_rule') if isinstance(rule_res, dict) else None
                if new_rule and append_learned_flow_rule(new_rule, game_id=game_name, rules_path=rules_path):
                    learned_fields.append(f'flow_rule: {new_rule}')
            except Exception as err:
                ai_findings['flow_rule_error'] = str(err)

        if learned_fields:
            target_profile_path.parent.mkdir(parents=True, exist_ok=True)
            target_profile_path.write_text(json.dumps(profile, indent=2), encoding='utf-8')

    # Update persistent Hermes knowledge base (locked across concurrent worker processes)
    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    k_path.parent.mkdir(parents=True, exist_ok=True)
    with _cross_process_lock(k_path.with_suffix('.lock')):
        kb = json.loads(k_path.read_text(encoding='utf-8')) if k_path.exists() else {'games': {}}
        game_kb = kb['games'].setdefault(game_name, {'runs_analyzed': 0, 'history': []})
        game_kb['runs_analyzed'] += 1
        game_kb['last_run_dir'] = str(run_path)
        game_kb['last_updated'] = datetime.now(timezone.utc).isoformat()
        game_kb['history'].append({
            'timestamp': game_kb['last_updated'],
            'run_dir': run_path.name,
            'ai_mode': ai_client.provider if ai_client else 'NONE',
            'learned_fields': learned_fields,
            'diagnostics': diagnostics,
        })
        game_kb['history'] = game_kb['history'][-20:]
        k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')

    # Write human-readable hermes_report.md inside run_dir
    ai_usage = getattr(ai_client, 'usage', None)
    lines = [
        f'# Hermes Learn & Improve Report — {game_name}',
        '',
        f'- **Run Directory:** `{run_path}`',
        f'- **AI Mode:** `{ai_client.provider if ai_client else "OFF (--API-key NO)"}`',
        f'- **AI Usage:** `{json.dumps(ai_usage)}`' if ai_usage else '- **AI Usage:** `N/A`',
        f'- **Profile Updated:** `{target_profile_path}` ({len(learned_fields)} new fields)',
        '',
        '## 1. Learned & Applied Improvements',
    ]
    lines.extend(f'- `{item}`' for item in learned_fields) if learned_fields else lines.append('- No new profile fields inferred (profile already populated or no new endpoints seen).')
    lines += ['', '## 2. Diagnostics & Next-Run Recommendations']
    lines.extend(f'- {d}' for d in diagnostics) if diagnostics else lines.append('- No blockers detected.')
    if ai_findings:
        lines += ['', '## 3. AI Vision / Protocol Notes', f'```json\n{json.dumps(ai_findings, indent=2)[:2000]}\n```']

    (run_path / 'hermes_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {
        'game': game_name,
        'ai_mode': ai_client.provider if ai_client else 'NONE',
        'learned_fields': learned_fields,
        'diagnostics': diagnostics,
        'profile_path': str(target_profile_path),
        'hermes_report': str(run_path / 'hermes_report.md'),
    }
