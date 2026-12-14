"""Hermes Learn & Improve harness: post-run deterministic + optional AI-assisted self-improvement."""

from contextlib import contextmanager
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / 'profiles'
PLAYBOOKS_DIR = PROFILES_DIR / 'playbooks'
MEMORY_DIR = ROOT / 'memory'
KNOWLEDGE_PATH = MEMORY_DIR / 'hermes_knowledge.json'
EPISODIC_DB_PATH = MEMORY_DIR / 'hermes_episodic.db'
FLOW_RULES_PATH = ROOT / 'SLOT_GAME_FLOW_RULES.md'
QUARANTINE_SECTION = '## 7. Pending Review Rules (Quarantine)'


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


def load_flow_rules_context(rules_path=None, max_chars=2400, provider=None, playbooks_dir=None):
    """Load core slot flow rules (excluding Quarantine) plus progressive provider playbook for AI prompts."""
    chunks = []
    pb_dir = Path(playbooks_dir) if playbooks_dir else PLAYBOOKS_DIR
    if pb_dir.exists():
        available = sorted(p.stem for p in pb_dir.glob('*.md'))
        if available:
            chunks.append(f'Available Provider Playbooks: {", ".join(available)}')
        if provider:
            slug = re.sub(r'[^a-z0-9-]+', '-', str(provider).strip().lower()).strip('-')
            pb_file = pb_dir / f'{slug}.md'
            if pb_file.exists():
                pb_lines = [ln.strip() for ln in pb_file.read_text(encoding='utf-8').splitlines() if ln.strip() and not ln.strip().startswith('---')]
                chunks.extend(pb_lines)

    path = Path(rules_path) if rules_path else FLOW_RULES_PATH
    if path.exists():
        for raw_ln in path.read_text(encoding='utf-8').splitlines():
            ln = raw_ln.strip()
            if ln.startswith(QUARANTINE_SECTION):
                break
            if ln and not ln.startswith('---'):
                chunks.append(ln)

    text = '\n'.join(chunks)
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


def append_learned_flow_rule(rule_text, game_id=None, rules_path=None, persona=None, pending=False):
    """Append a non-duplicate learned flow rule to Auto-Learned Rules (or Quarantine when pending=True)."""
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

    section = QUARANTINE_SECTION if pending else '## 6. Auto-Learned Rules (Hermes)'
    tag = f'{game_id or "slot"} | {persona}' if persona else (game_id or 'slot')
    prefix = '[PENDING] ' if pending else ''
    entry = f'- **[{tag}]** {prefix}{cleaned}'
    with _cross_process_lock(path.with_suffix('.lock')):
        existing = path.read_text(encoding='utf-8') if path.exists() else '# Slot Game QA Flow Rules\n'
        if section in existing:
            if not pending and QUARANTINE_SECTION in existing:
                before_q, after_q = existing.split(QUARANTINE_SECTION, 1)
                updated = before_q.rstrip() + '\n' + entry + '\n\n' + QUARANTINE_SECTION + after_q
            else:
                updated = existing.rstrip() + '\n' + entry + '\n'
        else:
            updated = existing.rstrip() + f'\n\n---\n\n{section}\n{entry}\n'
        path.write_text(updated, encoding='utf-8')
    return True


def promote_pending_rules(game_id=None, rules_path=None, rule_substring=None):
    """Promote verified rules from Quarantine (Section 7) into Auto-Learned Rules (Section 6)."""
    path = Path(rules_path) if rules_path else FLOW_RULES_PATH
    if not path.exists():
        return []
    promoted = []
    with _cross_process_lock(path.with_suffix('.lock')):
        text = path.read_text(encoding='utf-8')
        if QUARANTINE_SECTION not in text:
            return []
        before_q, after_q = text.split(QUARANTINE_SECTION, 1)
        kept_pending = []
        for raw_ln in after_q.splitlines():
            ln = raw_ln.strip()
            if ln.startswith('- **[') and '[PENDING]' in ln:
                match_game = (not game_id) or (f'[{game_id}' in ln)
                match_sub = (not rule_substring) or (rule_substring.lower() in ln.lower())
                if match_game and match_sub:
                    clean_ln = ln.replace('[PENDING] ', '', 1).replace('[PENDING]', '', 1)
                    promoted.append(clean_ln)
                    continue
            kept_pending.append(raw_ln)
        if not promoted:
            return []
        if '## 6. Auto-Learned Rules (Hermes)' not in before_q:
            before_q = before_q.rstrip() + '\n\n---\n\n## 6. Auto-Learned Rules (Hermes)\n'
        updated = before_q.rstrip() + '\n' + '\n'.join(promoted) + '\n'
        rest_q = '\n'.join(kept_pending).strip()
        if rest_q:
            updated += '\n' + QUARANTINE_SECTION + '\n' + rest_q + '\n'
        path.write_text(updated, encoding='utf-8')
    return promoted


def _ensure_episodic_db(conn):
    conn.execute(
        'CREATE VIRTUAL TABLE IF NOT EXISTS episodic_runs USING fts5('
        'run_dir UNINDEXED, game_id, provider, persona, failed_ids, learned_fields, diagnostics, timestamp UNINDEXED'
        ')'
    )


def index_episodic_run(run_dir, game_id, provider='', persona='standard', failed_ids=None, learned_fields=None, diagnostics=None, db_path=None):
    """Index a QA run outcome and learned fixes into SQLite FTS5 for long-term episodic search."""
    dpath = Path(db_path) if db_path else EPISODIC_DB_PATH
    dpath.parent.mkdir(parents=True, exist_ok=True)
    rdir_str = str(run_dir)
    ts = datetime.now(timezone.utc).isoformat()
    f_str = ' '.join(sorted(set(str(x) for x in (failed_ids or []) if x)))
    l_str = ' | '.join(str(x) for x in (learned_fields or []) if x)
    d_str = ' | '.join(str(x) for x in (diagnostics or []) if x)
    with _cross_process_lock(dpath.with_suffix('.lock')):
        conn = sqlite3.connect(str(dpath), timeout=10.0)
        try:
            _ensure_episodic_db(conn)
            conn.execute('DELETE FROM episodic_runs WHERE run_dir = ?', (rdir_str,))
            conn.execute(
                'INSERT INTO episodic_runs(run_dir, game_id, provider, persona, failed_ids, learned_fields, diagnostics, timestamp) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (rdir_str, str(game_id or ''), str(provider or ''), str(persona or 'standard'), f_str, l_str, d_str, ts),
            )
            conn.commit()
        finally:
            conn.close()


def search_episodic_memory(query_text, game_id=None, provider=None, limit=5, exclude_run_dir=None, db_path=None):
    """Search past QA episodes via FTS5 for matching failure IDs, providers, or diagnostics."""
    dpath = Path(db_path) if db_path else EPISODIC_DB_PATH
    if not dpath.exists():
        return []
    tokens = re.findall(r'[A-Za-z0-9_]+', str(query_text or ''))
    if not tokens:
        return []
    fts_query = ' OR '.join(dict.fromkeys(tokens[:12]))
    conn = sqlite3.connect(str(dpath), timeout=10.0)
    try:
        _ensure_episodic_db(conn)
        sql = (
            'SELECT run_dir, game_id, provider, persona, failed_ids, learned_fields, diagnostics, timestamp '
            'FROM episodic_runs WHERE episodic_runs MATCH ?'
        )
        params = [fts_query]
        if game_id:
            sql += ' AND game_id = ?'
            params.append(str(game_id))
        if provider:
            sql += ' AND provider = ?'
            params.append(str(provider))
        if exclude_run_dir:
            sql += ' AND run_dir != ?'
            params.append(str(exclude_run_dir))
        sql += ' ORDER BY rank LIMIT ?'
        params.append(max(1, int(limit)))
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                'run_dir': r[0],
                'game_id': r[1],
                'provider': r[2],
                'persona': r[3],
                'failed_ids': r[4].split() if r[4] else [],
                'learned_fields': [x.strip() for x in r[5].split('|') if x.strip()] if r[5] else [],
                'diagnostics': [x.strip() for x in r[6].split('|') if x.strip()] if r[6] else [],
                'timestamp': r[7],
            }
            for r in rows
        ]
    except Exception:
        return []
    finally:
        conn.close()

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


def learn_from_run(run_dir, game_id=None, profile_path=None, ai_client=None, apply_updates=True, knowledge_path=None, rules_path=None, persona=None, episodic_db_path=None, playbooks_dir=None):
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

        # --- Self-Healing & Efficiency Tuning ---
        fin_map = analysis.get('financial_assertions') or summary.get('financial_assertions') or {}
        # 1. Self-heal demo_constant_ids_allowed when demo server reuses tid but balance math is 100% clean
        fin10_detail = str((fin_map.get('FIN-010') or {}).get('detail') or '')
        fin11_detail = str((fin_map.get('FIN-011') or {}).get('detail') or '')
        if any('dup_ids=True' in d and 'failed_bal=False' in d for d in (fin10_detail, fin11_detail)):
            proto = profile.setdefault('protocol', {})
            if not proto.get('demo_constant_ids_allowed'):
                proto['demo_constant_ids_allowed'] = True
                learned_fields.append('self_heal: protocol.demo_constant_ids_allowed=True')

        # 2. Self-heal hud_regions.balance if leading digits are clipped (e.g. ui_balance=99.00 vs api_balance=1999)
        fin04 = fin_map.get('FIN-004') or {}
        if str(fin04.get('status', '')).upper() == 'FAIL':
            m_bal = re.search(r'ui_balance=([\d.]+),\s*api_balance=([\d.]+)', str(fin04.get('detail') or ''))
            bal_reg = (profile.get('hud_regions') or {}).get('balance')
            if m_bal and isinstance(bal_reg, dict):
                ui_s = m_bal.group(1).split('.')[0]
                api_s = m_bal.group(2).split('.')[0]
                if ui_s and api_s and len(ui_s) < len(api_s) and api_s.endswith(ui_s):
                    old_rx = float(bal_reg.get('rx', 0.25))
                    old_rw = float(bal_reg.get('rw', 0.14))
                    new_rx = round(max(0.0, old_rx - 0.04), 4)
                    new_rw = round(min(1.0 - new_rx, old_rw + (old_rx - new_rx)), 4)
                    if new_rx < old_rx:
                        bal_reg['rx'] = new_rx
                        bal_reg['rw'] = new_rw
                        learned_fields.append(f'self_heal: hud_regions.balance rx={new_rx}, rw={new_rw}')

        # 3. Auto-learn capabilities so unsupported suites skip immediately on future runs
        caps = profile.setdefault('capabilities', {})
        if any(s.get('id') == 'AUTO-001..008' and s.get('status') == 'SKIPPED' for s in (summary.get('scenarios') or [])):
            if 'auto_spin' not in caps:
                caps['auto_spin'] = False
                learned_fields.append('capabilities.auto_spin=False')
        if (profile.get('coords') or {}).get('buy_feature') is None and 'buy_feature' not in caps:
            caps['buy_feature'] = False
            learned_fields.append('capabilities.buy_feature=False')

        # 4. Auto-tune settle_frames based on observed spin stability
        perf = summary.get('performance') or {}
        spin_cnt = int(perf.get('spin_count') or 0)
        inconc_cnt = sum(1 for t in (summary.get('tests') or []) if str(t.get('status', '')).lower() == 'inconclusive')
        timing = profile.setdefault('timing', {})
        cur_frames = int(timing.get('settle_frames') or 300)
        if spin_cnt >= 10 and inconc_cnt == 0 and cur_frames > 180:
            next_frames = 210 if cur_frames > 210 else 180
            timing['settle_frames'] = next_frames
            learned_fields.append(f'timing.settle_frames={next_frames}')
        elif inconc_cnt >= 2 and cur_frames < 270:
            timing['settle_frames'] = 270
            learned_fields.append('timing.settle_frames=270')

        if ai_client and (diagnostics or any(t.get('status') == 'inconclusive' for t in summary.get('tests', []))):
            provider_name = profile.get('provider') or summary.get('provider') or analysis.get('provider')
            existing_rules = load_flow_rules_context(rules_path=rules_path, max_chars=2400, provider=provider_name, playbooks_dir=playbooks_dir)
            blockers = [
                f"{s.get('id')}:{s.get('status')}:{s.get('detail', '')}"
                for s in summary.get('scenarios', []) if s.get('status') in ('BLOCKED', 'FAIL')
            ][:8]
            inconc = [t.get('scenario') for t in summary.get('tests', []) if t.get('status') == 'inconclusive'][:6]
            rule_prompt = (
                f'Game: {game_name} (provider: {provider_name or "unknown"}). Diagnostics: {diagnostics}. Blockers: {blockers}. Inconclusive: {inconc}.\n'
                f'Existing Slot QA Flow Rules:\n{existing_rules}\n\n'
                'If this run revealed a genuinely NEW reusable slot UI, bonus-mode, or protocol rule NOT already covered above, '
                'return {"new_rule": "<1 concise actionable sentence>"}. '
                'Do NOT rephrase or repeat any existing rule (such as parsing websocket_frame payloads). Return {"new_rule": null} if already covered.'
            )
            try:
                rule_res = ai_client.text_json(rule_prompt)
                new_rule = rule_res.get('new_rule') if isinstance(rule_res, dict) else None
                if new_rule and append_learned_flow_rule(new_rule, game_id=game_name, rules_path=rules_path, persona=persona, pending=True):
                    learned_fields.append(f'pending_flow_rule: {new_rule}')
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
        # Accumulate recurring failure counts for Adaptive Persona Priority
        run_fail_ids = []
        for s in (summary.get('scenarios') or []):
            if str(s.get('status', '')).upper() == 'FAIL' and s.get('id'):
                run_fail_ids.append(str(s['id']))
        for fid, info in (analysis.get('financial_assertions') or summary.get('financial_assertions') or {}).items():
            if str((info or {}).get('status', '')).upper() == 'FAIL':
                run_fail_ids.append(str(fid))
        fc = game_kb.setdefault('failure_counts', {})
        for fid in set(run_fail_ids):
            fc[fid] = int(fc.get(fid, 0)) + 1

        game_kb['history'].append({
            'timestamp': game_kb['last_updated'],
            'run_dir': run_path.name,
            'persona': persona or summary.get('persona') or 'standard',
            'ai_mode': ai_client.provider if ai_client else 'NONE',
            'learned_fields': learned_fields,
            'diagnostics': diagnostics,
            'failed_ids': sorted(set(run_fail_ids)),
        })
        game_kb['history'] = game_kb['history'][-20:]
        k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')

    provider_tag = str(profile.get('provider') or summary.get('provider') or analysis.get('provider') or '')
    active_persona = persona or summary.get('persona') or 'standard'
    episodic_matches = []
    if run_fail_ids or diagnostics:
        query_str = ' '.join([*sorted(set(run_fail_ids)), *diagnostics[:3]])
        episodic_matches = search_episodic_memory(
            query_str,
            provider=provider_tag or None,
            limit=3,
            exclude_run_dir=str(run_path),
            db_path=episodic_db_path,
        )
    index_episodic_run(
        run_path,
        game_name,
        provider=provider_tag,
        persona=active_persona,
        failed_ids=run_fail_ids,
        learned_fields=learned_fields,
        diagnostics=diagnostics,
        db_path=episodic_db_path,
    )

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
    if episodic_matches:
        lines += ['', '## 3. Episodic Memory Matches (Past Similar Runs)']
        for ep in episodic_matches:
            lines.append(
                f"- `{ep['game_id']}` ({ep['persona']}, {ep['timestamp'][:10]}): failed={ep['failed_ids']} | fixes={ep['learned_fields'][:3]}"
            )
    if ai_findings:
        lines += ['', '## 4. AI Vision / Protocol Notes', f'```json\n{json.dumps(ai_findings, indent=2)[:2000]}\n```']

    (run_path / 'hermes_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {
        'game': game_name,
        'persona': active_persona,
        'ai_mode': ai_client.provider if ai_client else 'NONE',
        'learned_fields': learned_fields,
        'diagnostics': diagnostics,
        'episodic_matches': episodic_matches,
        'profile_path': str(target_profile_path),
        'hermes_report': str(run_path / 'hermes_report.md'),
    }


def synthesize_cross_persona(persona_run_dirs, game_id=None, knowledge_path=None, rules_path=None):
    """Compare findings across persona runs, flag persona-exclusive bugs, and persist synthesis to Hermes KB."""
    per_persona = {}
    fail_ids_by_persona = {}
    inferred_game = game_id

    for pid, rdir in (persona_run_dirs or {}).items():
        rpath = Path(rdir)
        summary = json.loads((rpath / 'summary.json').read_text(encoding='utf-8')) if (rpath / 'summary.json').exists() else {}
        analysis = json.loads((rpath / 'normalized_analysis.json').read_text(encoding='utf-8')) if (rpath / 'normalized_analysis.json').exists() else {}
        trace = json.loads((rpath / 'action_trace.json').read_text(encoding='utf-8')) if (rpath / 'action_trace.json').exists() else {}
        inferred_game = inferred_game or summary.get('game') or analysis.get('game') or rpath.parent.name

        scenarios = summary.get('scenarios') or []
        fin = analysis.get('financial_assertions') or {}
        tests = summary.get('tests') or []
        meta = summary.get('persona_meta') or {}

        pass_count = sum(1 for s in scenarios if str(s.get('status', '')).upper() == 'PASS') + sum(1 for v in fin.values() if str((v or {}).get('status', '')).upper() == 'PASS')
        fail_items = []
        for s in scenarios:
            if str(s.get('status', '')).upper() == 'FAIL':
                fail_items.append({'id': str(s.get('id')), 'detail': str(s.get('detail') or '')})
        for fid, v in sorted(fin.items()):
            if str((v or {}).get('status', '')).upper() == 'FAIL':
                fail_items.append({'id': str(fid), 'detail': str((v or {}).get('detail') or '')})
        for t in tests:
            if str(t.get('status', '')).lower() == 'fail':
                fail_items.append({'id': str(t.get('scenario') or 'spin'), 'detail': str(t.get('reason') or 'spin fail')})

        blocked_count = (
            sum(1 for s in scenarios if str(s.get('status', '')).upper() in ('BLOCKED', 'INCONCLUSIVE'))
            + sum(1 for v in fin.values() if str((v or {}).get('status', '')).upper() in ('BLOCKED', 'INCONCLUSIVE'))
            + sum(1 for t in tests if str(t.get('status', '')).lower() == 'inconclusive')
        )

        fail_ids_by_persona[pid] = {item['id'] for item in fail_items}
        per_persona[pid] = {
            'persona': pid,
            'name': meta.get('name') or pid.title(),
            'focus_area': meta.get('focus_area') or '',
            'planner_mode': meta.get('planner_mode') or 'deterministic',
            'run_dir': str(rpath),
            'run_name': rpath.name,
            'action_trace': 'action_trace.json' if (rpath / 'action_trace.json').exists() else None,
            'actions_executed': len(trace.get('steps') or []),
            'pass_count': pass_count,
            'fail_count': len(fail_items),
            'blocked_count': blocked_count,
            'failures': fail_items,
            'unique_bugs': [],
        }

    cross_persona_highlights = []
    for pid, pdata in per_persona.items():
        other_fail_ids = set().union(*(ids for opid, ids in fail_ids_by_persona.items() if opid != pid)) if len(fail_ids_by_persona) > 1 else set()
        exclusive = [item for item in pdata['failures'] if item['id'] not in other_fail_ids]
        pdata['unique_bugs'] = exclusive
        if exclusive:
            ids_str = ', '.join(item['id'] for item in exclusive)
            cross_persona_highlights.append(f'Exclusive to {pid}: {ids_str}')

    synthesis = {
        'game': inferred_game or 'unknown',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'personas': per_persona,
        'totals': {
            'personas_run': len(per_persona),
            'pass': sum(p['pass_count'] for p in per_persona.values()),
            'fail': sum(p['fail_count'] for p in per_persona.values()),
            'blocked': sum(p['blocked_count'] for p in per_persona.values()),
            'unique_bugs_total': sum(len(p['unique_bugs']) for p in per_persona.values()),
        },
        'cross_persona_highlights': cross_persona_highlights,
    }

    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    k_path.parent.mkdir(parents=True, exist_ok=True)
    with _cross_process_lock(k_path.with_suffix('.lock')):
        kb = json.loads(k_path.read_text(encoding='utf-8')) if k_path.exists() else {'games': {}}
        game_kb = kb['games'].setdefault(inferred_game or 'unknown', {'runs_analyzed': 0, 'history': []})
        game_kb['persona_synthesis'] = {
            'generated_at': synthesis['generated_at'],
            'totals': synthesis['totals'],
            'highlights': cross_persona_highlights,
        }
        k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')

    return synthesis
