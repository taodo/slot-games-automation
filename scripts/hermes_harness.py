"""Hermes Learn & Improve harness: post-run deterministic + optional AI-assisted self-improvement."""

from contextlib import contextmanager
import copy
import json
import os
import re
import sqlite3
import subprocess
import sys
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
RUN_HISTORY_PATH = MEMORY_DIR / 'run_history.jsonl'
FLOW_RULES_PATH = ROOT / 'SLOT_GAME_FLOW_RULES.md'
QUARANTINE_SECTION = '## 7. Pending Review Rules (Quarantine)'
OVERRIDES_FENCE_RE = re.compile(r'```json\s+hermes-overrides\s*\r?\n([\s\S]*?)\r?\n```', re.IGNORECASE)
FAIL_ID_RE = re.compile(r'\b(?:FIN|REC|NET|NEG|AUTO|BET|UX|UI|BOUNDARY|CHAOS)-[A-Z0-9-]+\b')

ALLOWED_RUNTIME_OVERRIDES = {
    'timing': {
        'settle_frames': (int, 120, 360),
        'post_reload_settle_s': (int, 6, 25),
        'post_offline_settle_s': (int, 5, 25),
        'post_bg_settle_s': (int, 3, 15),
        'post_reload_iframe_wait_s': (int, 8, 25),
    },
    'flow': {
        'post_reload_modal_retries': (int, 1, 6),
        'post_offline_modal_retries': (int, 1, 5),
        'post_bg_extra_wait_ms': (int, 0, 4000),
        'post_offline_extra_wait_ms': (int, 0, 5000),
        'refocus_iframe_after_bg': (bool, None, None),
    },
}


def _sanitize_runtime_overrides(raw):
    """Filter and clamp runtime overrides to safe allowlisted timing/flow keys."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for section, schema in ALLOWED_RUNTIME_OVERRIDES.items():
        sec_in = raw.get(section)
        if not isinstance(sec_in, dict):
            continue
        sec_out = {}
        for key, (typ, lo, hi) in schema.items():
            if key not in sec_in or sec_in[key] is None:
                continue
            val = sec_in[key]
            if typ is bool:
                if isinstance(val, bool):
                    sec_out[key] = val
                elif isinstance(val, str) and val.strip().lower() in ('true', 'false'):
                    sec_out[key] = val.strip().lower() == 'true'
            elif typ is int:
                try:
                    ival = int(round(float(val)))
                except (TypeError, ValueError):
                    continue
                sec_out[key] = max(lo, min(hi, ival))
        if sec_out:
            cleaned[section] = sec_out
    return cleaned


def _provider_slug(provider):
    return re.sub(r'[^a-z0-9-]+', '-', str(provider or '').strip().lower()).strip('-')


def load_provider_playbook_overrides(provider, playbooks_dir=None):
    """Parse structured `json hermes-overrides` runtime defaults from profiles/playbooks/<provider>.md."""
    if not provider:
        return {}
    pb_dir = Path(playbooks_dir) if playbooks_dir else PLAYBOOKS_DIR
    pb_file = pb_dir / f'{_provider_slug(provider)}.md'
    if not pb_file.exists():
        return {}
    text = pb_file.read_text(encoding='utf-8')
    match = OVERRIDES_FENCE_RE.search(text)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}
    return _sanitize_runtime_overrides(parsed)


def update_provider_playbook(provider, overrides=None, pitfall_note=None, playbooks_dir=None):
    """Safely merge runtime overrides and/or a deduplicated pitfall note into profiles/playbooks/<provider>.md."""
    if not provider:
        return False
    slug = _provider_slug(provider)
    if not slug:
        return False
    pb_dir = Path(playbooks_dir) if playbooks_dir else PLAYBOOKS_DIR
    pb_dir.mkdir(parents=True, exist_ok=True)
    pb_file = pb_dir / f'{slug}.md'
    clean_ov = _sanitize_runtime_overrides(overrides)
    clean_note = ' '.join(str(pitfall_note or '').split()).strip(' -*')
    if not clean_ov and len(clean_note) < 12:
        return False

    changed = False
    with _cross_process_lock(pb_file.with_suffix('.lock')):
        text = pb_file.read_text(encoding='utf-8') if pb_file.exists() else f'# Provider Playbook: {slug}\n'
        existing_ov = {}
        match = OVERRIDES_FENCE_RE.search(text)
        if match:
            try:
                existing_ov = _sanitize_runtime_overrides(json.loads(match.group(1)))
            except json.JSONDecodeError:
                existing_ov = {}

        if clean_note and len(clean_note) >= 12:
            tok_new = _rule_tokens(clean_note)
            is_dup = False
            for line in text.splitlines():
                if clean_note.lower() in line.lower():
                    is_dup = True
                    break
                tok_line = _rule_tokens(line)
                if tok_new and tok_line:
                    jaccard = len(tok_new & tok_line) / len(tok_new | tok_line)
                    overlap = len(tok_new & tok_line) / min(len(tok_new), len(tok_line))
                    if jaccard >= 0.40 or overlap >= 0.60:
                        is_dup = True
                        break
            if not is_dup:
                note_line = f'- **Hermes Learned:** {clean_note}'
                if match:
                    text = text[:match.start()].rstrip() + '\n' + note_line + '\n\n' + text[match.start():]
                else:
                    text = text.rstrip() + '\n' + note_line + '\n'
                changed = True

        if clean_ov:
            merged_ov = {sec: dict(vals) for sec, vals in existing_ov.items()}
            ov_changed = False
            for sec, vals in clean_ov.items():
                dst = merged_ov.setdefault(sec, {})
                for k, v in vals.items():
                    if dst.get(k) != v:
                        dst[k] = v
                        ov_changed = True
            if ov_changed:
                fence_block = f'```json hermes-overrides\n{json.dumps(merged_ov, indent=2)}\n```'
                match = OVERRIDES_FENCE_RE.search(text)
                if match:
                    text = text[:match.start()] + fence_block + text[match.end():]
                else:
                    text = text.rstrip() + '\n\n' + fence_block + '\n'
                changed = True

        if changed:
            pb_file.write_text(text.rstrip() + '\n', encoding='utf-8')
    return changed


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
            slug = _provider_slug(provider)
            pb_file = pb_dir / f'{slug}.md'
            if pb_file.exists():
                raw_pb = OVERRIDES_FENCE_RE.sub('', pb_file.read_text(encoding='utf-8'))
                pb_lines = [ln.strip() for ln in raw_pb.splitlines() if ln.strip() and not ln.strip().startswith('---')]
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


def append_learned_flow_rule(rule_text, game_id=None, rules_path=None, persona=None, pending=False, target_fail_id=None):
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
    if pending and target_fail_id:
        prefix += f'[target:{str(target_fail_id).strip().upper()}] '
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


def auto_promote_verified_rules(game_id, passed_ids, rules_path=None, provider=None, playbooks_dir=None):
    """Auto-promote quarantined [PENDING] rules for game_id whose target failure ID now PASSes."""
    passed_set = {str(x).strip().upper() for x in (passed_ids or []) if x}
    if not game_id or not passed_set:
        return []
    path = Path(rules_path) if rules_path else FLOW_RULES_PATH
    if not path.exists():
        return []
    text = path.read_text(encoding='utf-8')
    if QUARANTINE_SECTION not in text:
        return []
    _, after_q = text.split(QUARANTINE_SECTION, 1)
    to_promote_subs = []
    for raw_ln in after_q.splitlines():
        ln = raw_ln.strip()
        if not (ln.startswith('- **[') and '[PENDING]' in ln and f'[{game_id}' in ln):
            continue
        m_target = re.search(r'\[target:([A-Z0-9-]+)\]', ln, re.IGNORECASE)
        candidate_ids = [m_target.group(1).upper()] if m_target else [m.upper() for m in FAIL_ID_RE.findall(ln)]
        if candidate_ids and any(cid in passed_set for cid in candidate_ids):
            # Use a unique substring from the rule body to promote only this verified line
            body = re.sub(r'^-\s*\*\*\[[^\]]+\]\*\*\s*\[PENDING\]\s*(?:\[target:[^\]]+\]\s*)?', '', ln).strip()
            if body:
                to_promote_subs.append(body[:60])

    promoted_all = []
    for sub in to_promote_subs:
        promoted = promote_pending_rules(game_id=game_id, rules_path=path, rule_substring=sub)
        for line in promoted:
            promoted_all.append(line)
            if provider:
                clean_body = re.sub(r'^-\s*\*\*\[[^\]]+\]\*\*\s*(?:\[target:[^\]]+\]\s*)?', '', line).strip()
                update_provider_playbook(provider, pitfall_note=clean_body, playbooks_dir=playbooks_dir)
    return promoted_all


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


def _load_persona_soul_safe(persona_id):
    """Best-effort loader for a persona's SOUL.md without risking circular imports."""
    pid = str(persona_id or '').strip().lower()
    if not pid or pid == 'standard':
        return ''
    try:
        from persona_planner import load_persona_soul
        return load_persona_soul(pid)
    except Exception:
        fallback = ROOT / 'personas/souls' / f'{pid}.md'
        if fallback.exists():
            try:
                return fallback.read_text(encoding='utf-8').strip()
            except Exception:
                return ''
        return ''


def build_game_behavior_snapshot(
    game_id,
    provider=None,
    knowledge_path=None,
    episodic_db_path=None,
    history_path=None,
    max_episodes=4,
    max_history=15,
):
    """Build a Honcho-lite dynamic Game Behavior Model from KB, FTS5 episodic DB, and run history."""
    gid = str(game_id or '').strip()
    prov = str(provider or '').strip()
    result = {
        'game': gid or 'unknown',
        'provider': prov,
        'runs_analyzed': 0,
        'latest_pass_rate': None,
        'flaky_checks': [],
        'failure_hotspots': {},
        'universal_bugs': [],
        'exclusive_by_persona': {},
        'recent_episodes': [],
        'last_patch_verification': None,
        'snapshot_md': '',
    }
    if not gid:
        return result

    # 1. Persistent Hermes Knowledge Base
    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    if k_path.exists():
        try:
            kb = json.loads(k_path.read_text(encoding='utf-8'))
            gkb = (kb.get('games') or {}).get(gid) or {}
            result['runs_analyzed'] = int(gkb.get('runs_analyzed') or 0)
            fc = gkb.get('failure_counts') or {}
            top_fc = dict(sorted(((str(k), int(v)) for k, v in fc.items() if int(v or 0) > 0), key=lambda x: (-x[1], x[0]))[:8])
            result['failure_hotspots'] = top_fc
            result['last_patch_verification'] = gkb.get('last_patch_verification')
            psyn = gkb.get('persona_synthesis') or {}
            if isinstance(psyn.get('universal_bugs'), list):
                result['universal_bugs'] = [
                    u.get('id') if isinstance(u, dict) else str(u)
                    for u in psyn['universal_bugs'] if u
                ]
            if isinstance(psyn.get('exclusive_by_persona'), dict):
                result['exclusive_by_persona'] = {
                    str(k): [str(x) for x in v]
                    for k, v in psyn['exclusive_by_persona'].items() if isinstance(v, list) and v
                }
        except Exception:
            pass

    # 2. Run History Flakiness & Pass-Rate Trend
    h_path = Path(history_path) if history_path else RUN_HISTORY_PATH
    if h_path.exists():
        try:
            g_rows = []
            for line in h_path.read_text(encoding='utf-8').splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get('game') == gid:
                    g_rows.append(row)
            recent_h = g_rows[-max(1, int(max_history)):]
            if recent_h:
                if not result['provider'] and recent_h[-1].get('provider'):
                    result['provider'] = str(recent_h[-1]['provider'])
                if recent_h[-1].get('pass_rate') is not None:
                    result['latest_pass_rate'] = recent_h[-1]['pass_rate']
                passed_ever = set()
                failed_ever = set()
                for row in recent_h:
                    passed_ever.update(str(x) for x in (row.get('passed_ids') or []) if x)
                    failed_ever.update(str(x) for x in (row.get('failed_ids') or []) if x)
                result['flaky_checks'] = sorted(passed_ever & failed_ever)
        except Exception:
            pass

    # 3. Recent Episodic Memory Rows (SQLite FTS5)
    d_path = Path(episodic_db_path) if episodic_db_path else EPISODIC_DB_PATH
    if d_path.exists():
        conn = None
        try:
            conn = sqlite3.connect(str(d_path), timeout=5.0)
            _ensure_episodic_db(conn)
            rows = conn.execute(
                'SELECT game_id, provider, persona, failed_ids, learned_fields, timestamp '
                'FROM episodic_runs WHERE game_id = ? ORDER BY timestamp DESC LIMIT ?',
                (gid, max(1, int(max_episodes))),
            ).fetchall()
            if not rows and result['provider']:
                rows = conn.execute(
                    'SELECT game_id, provider, persona, failed_ids, learned_fields, timestamp '
                    'FROM episodic_runs WHERE provider = ? ORDER BY timestamp DESC LIMIT ?',
                    (result['provider'], max(1, int(max_episodes))),
                ).fetchall()
            for r in rows:
                if not result['provider'] and r[1]:
                    result['provider'] = str(r[1])
                result['recent_episodes'].append({
                    'game_id': r[0],
                    'provider': r[1],
                    'persona': r[2],
                    'failed_ids': r[3].split() if r[3] else [],
                    'learned_fields': [x.strip() for x in r[4].split('|') if x.strip()][:3] if r[4] else [],
                    'timestamp': r[5],
                })
        except Exception:
            pass
        finally:
            if conn is not None:
                conn.close()

    # 4. Format concise Slot #2 Game Behavior Snapshot markdown
    has_signal = any([
        result['runs_analyzed'] > 0,
        result['flaky_checks'],
        result['failure_hotspots'],
        result['universal_bugs'],
        result['exclusive_by_persona'],
        result['recent_episodes'],
    ])
    if has_signal:
        prov_lbl = f" ({result['provider']})" if result['provider'] else ''
        md_lines = [f'## Game Behavior Model: {gid}{prov_lbl}']
        rate_str = f" | Latest pass rate: {result['latest_pass_rate']}%" if result['latest_pass_rate'] is not None else ''
        md_lines.append(f"- History: {result['runs_analyzed']} analyzed run(s){rate_str}")
        if result['flaky_checks']:
            md_lines.append(f"- Flaky Checks (flipped PASS<->FAIL): {', '.join(result['flaky_checks'][:10])}")
        if result['failure_hotspots']:
            hot_str = ', '.join(f'{k}({v}x)' for k, v in result['failure_hotspots'].items())
            md_lines.append(f'- Top Failure Hotspots: {hot_str}')
        if result['universal_bugs'] or result['exclusive_by_persona']:
            parts = []
            if result['universal_bugs']:
                parts.append(f"universal={result['universal_bugs'][:6]}")
            if result['exclusive_by_persona']:
                parts.append(f"persona_exclusive={result['exclusive_by_persona']}")
            md_lines.append(f"- Cross-Persona Signals: {' | '.join(parts)}")
        lpv = result['last_patch_verification']
        if isinstance(lpv, dict) and lpv.get('status'):
            md_lines.append(f"- Last Safety Gate: {str(lpv['status']).upper()} — {str(lpv.get('reason') or '')[:120]}")
        if result['recent_episodes']:
            ep_bits = [
                f"{ep['persona']}@{str(ep['timestamp'])[:10]}:fail={ep['failed_ids'][:4]}"
                for ep in result['recent_episodes'][:3]
            ]
            md_lines.append(f"- Recent Episodes: {'; '.join(ep_bits)}")
        result['snapshot_md'] = '\n'.join(md_lines)[:1200]

    return result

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


def _is_valid_hud_box(box):
    if not isinstance(box, dict):
        return False
    try:
        rx = float(box['rx'])
        ry = float(box['ry'])
        rw = float(box['rw'])
        rh = float(box['rh'])
    except (KeyError, TypeError, ValueError):
        return False
    return (0.0 <= rx < 1.0) and (0.0 <= ry < 1.0) and (0.02 <= rw <= 0.55) and (0.01 <= rh <= 0.25)


def _ai_recalibrate_hud_regions(ai_client, run_path, summary, analysis, profile):
    """Use AI Vision with known API balance/bet/win anchors to re-calibrate mismatched hud_regions."""
    cand_img = None
    for name in (
        'normal-spin-2-settled.png',
        'normal-spin-1-settled.png',
        'normal-spin-2-before.png',
        'base-game-ready.png',
        'viewport-desktop.png',
    ):
        p = run_path / name
        if p.exists():
            cand_img = p
            break
    if not cand_img:
        return None

    box = summary.get('fullscreen_bounding_box') or summary.get('detected_iframe', {}).get('bounding_box')
    box_note = f'The game iframe bounding box inside the screenshot is {box}.' if box else ''
    fin_map = analysis.get('financial_assertions') or summary.get('financial_assertions') or {}
    fin04_detail = str((fin_map.get('FIN-004') or {}).get('detail') or '')
    cur_hud = profile.get('hud_regions') or {}
    prompt = (
        'HUD OCR failed or mismatched the API values on this slot game screenshot. '
        f'{box_note} '
        f'Observed FIN-004 detail: {fin04_detail or "HUD mismatch/not observed"}. '
        f'Previous hud_regions: {json.dumps(cur_hud)}. '
        'Carefully locate the tight bounding boxes ONLY around the numeric values (include currency/leading digits, '
        'exclude unrelated labels above/below) for balance, bet, and win in normalized iframe coordinates (rx, ry, rw, rh in 0.0..1.0). '
        'Return JSON: {"hud_regions": {"balance": {"rx": float, "ry": float, "rw": float, "rh": float}, '
        '"bet": {...}, "win": {...}}}'
    )
    try:
        res = ai_client.vision_json(cand_img, prompt)
    except Exception:
        return None
    regions = (res or {}).get('hud_regions') if isinstance(res, dict) else None
    if not isinstance(regions, dict):
        return None
    valid = {}
    for k in ('balance', 'bet', 'win'):
        v = regions.get(k)
        if _is_valid_hud_box(v):
            valid[k] = {
                'rx': round(float(v['rx']), 4),
                'ry': round(float(v['ry']), 4),
                'rw': round(float(v['rw']), 4),
                'rh': round(float(v['rh']), 4),
            }
    return valid or None


def _apply_runtime_overrides_to_profile(profile, overrides, learned_fields, prefix='self_heal'):
    """Apply sanitized timing/flow overrides to profile and log learned_fields."""
    clean = _sanitize_runtime_overrides(overrides)
    applied = []
    for section, vals in clean.items():
        dst = profile.setdefault(section, {})
        for k, v in vals.items():
            if dst.get(k) != v:
                dst[k] = v
                entry = f'{prefix}: {section}.{k}={v}'
                learned_fields.append(entry)
                applied.append(entry)
    return applied


def _collect_run_outcomes(summary, analysis):
    """Extract sorted unique FAIL and PASS scenario/financial IDs from summary & analysis."""
    fail_ids = set()
    pass_ids = set()
    for s in (summary.get('scenarios') or []):
        sid = str(s.get('id') or '').strip()
        st = str(s.get('status') or '').upper()
        if not sid:
            continue
        if st == 'FAIL':
            fail_ids.add(sid)
        elif st == 'PASS':
            pass_ids.add(sid)
    for fid, info in (analysis.get('financial_assertions') or summary.get('financial_assertions') or {}).items():
        st = str((info or {}).get('status') or '').upper()
        if st == 'FAIL':
            fail_ids.add(str(fid))
        elif st == 'PASS':
            pass_ids.add(str(fid))
    return sorted(fail_ids), sorted(pass_ids)


def _list_run_screenshots(run_path, limit=15):
    """List relevant PNG/JPG artifacts in run_path, prioritizing failure and recovery shots."""
    if not run_path.exists():
        return []
    imgs = [p.name for p in run_path.iterdir() if p.is_file() and p.suffix.lower() in ('.png', '.jpg', '.jpeg')]

    def _priority(name):
        low = name.lower()
        if low.startswith('fail') or 'visual-diff' in low:
            return (0, name)
        if any(k in low for k in ('rec-001', 'net-001', 'ocr-fallback', 'ai-observe')):
            return (1, name)
        if any(k in low for k in ('settled', 'base-game-ready', 'before')):
            return (2, name)
        return (3, name)

    imgs.sort(key=_priority)
    return imgs[:limit]


def _tool_search_traffic(traffic_rows, keyword='', limit=8):
    """Filter traffic.jsonl rows by keyword or return failing/tail rows."""
    kw = str(keyword or '').strip().lower()
    matched = []
    for row in traffic_rows:
        if not isinstance(row, dict):
            continue
        blob = f"{row.get('scenario', '')} {row.get('url', '')} {row.get('status', '')} {row.get('failure', '')} {row.get('capture_error', '')}".lower()
        if kw:
            if kw not in blob:
                continue
        else:
            st = row.get('status')
            if not (row.get('failure') or row.get('capture_error') or (isinstance(st, int) and st >= 400)):
                continue
        matched.append({
            'scenario': row.get('scenario'),
            'kind': row.get('kind'),
            'method': row.get('method'),
            'url': str(row.get('url') or '')[:140],
            'status': row.get('status'),
            'failure': row.get('failure'),
            'capture_error': row.get('capture_error'),
            'resp_keys': list((row.get('response') or {}).keys())[:10] if isinstance(row.get('response'), dict) else [],
        })
    if not matched and traffic_rows:
        for row in traffic_rows[-min(limit, len(traffic_rows)):]:
            if isinstance(row, dict):
                matched.append({
                    'scenario': row.get('scenario'),
                    'kind': row.get('kind'),
                    'method': row.get('method'),
                    'url': str(row.get('url') or '')[:140],
                    'status': row.get('status'),
                    'failure': row.get('failure'),
                })
    return matched[-max(1, min(int(limit or 8), 12)):]


def _tool_inspect_action_trace(run_path, summary, tail=12):
    """Return failing steps and recent steps from action_trace.json plus console/page errors."""
    trace_path = run_path / 'action_trace.json'
    steps = []
    if trace_path.exists():
        try:
            tdata = json.loads(trace_path.read_text(encoding='utf-8'))
            raw_steps = tdata.get('steps') if isinstance(tdata, dict) else (tdata if isinstance(tdata, list) else [])
            for st in raw_steps:
                if isinstance(st, dict):
                    steps.append({
                        'step': st.get('step') or st.get('index'),
                        'action': st.get('action') or st.get('action_type'),
                        'status': st.get('status'),
                        'detail': str(st.get('detail') or st.get('reason') or '')[:140],
                    })
        except Exception:
            pass
    failed_steps = [s for s in steps if str(s.get('status') or '').upper() in ('FAIL', 'BLOCKED', 'ERROR')]
    recent_steps = steps[-max(1, min(int(tail or 12), 20)):]
    errors = list(summary.get('errors') or [])[:6]
    return {
        'total_steps': len(steps),
        'failed_steps': failed_steps[:8],
        'recent_steps': recent_steps,
        'page_errors': errors,
    }


def _run_hermes_rca_agent(
    ai_client,
    run_path,
    game_name,
    provider_tag,
    active_persona,
    run_fail_ids,
    prev_failure_counts,
    diagnostics,
    summary,
    traffic_rows,
    episodic_matches,
    existing_rules,
    episodic_db_path=None,
    max_steps=4,
    persona_soul='',
    behavior_snapshot=None,
):
    """Bounded multi-step Hermes RCA agent with diagnostic tool calls (screenshots, traffic, trace, FTS5)."""
    blockers = [
        f"{s.get('id')}:{s.get('status')}:{s.get('detail', '')}"
        for s in summary.get('scenarios', []) if s.get('status') in ('BLOCKED', 'FAIL')
    ][:8]
    inconc = [t.get('scenario') for t in summary.get('tests', []) if t.get('status') == 'inconclusive'][:6]
    ep_summary = [
        {'game': e['game_id'], 'persona': e.get('persona', 'standard'), 'failed': e['failed_ids'], 'fixes': e['learned_fields'][:3]}
        for e in episodic_matches[:3]
    ]
    avail_shots = _list_run_screenshots(run_path)
    agent_trace = []
    evidence_cited = []

    persona_lens_block = ''
    if persona_soul and active_persona != 'standard':
        persona_lens_block = (
            f'Active Persona Lens ({active_persona} SOUL.md excerpt — consider whether failures reflect universal game bugs '
            f'or stress/UI/math edge cases specific to this persona):\n{str(persona_soul)[:550]}\n\n'
        )
    snap_md = (behavior_snapshot or {}).get('snapshot_md') if isinstance(behavior_snapshot, dict) else ''
    behavior_block = f'{snap_md}\n\n' if snap_md else ''

    base_context = (
        f'Game: {game_name} (provider: {provider_tag or "unknown"}, persona: {active_persona}).\n'
        f'{persona_lens_block}'
        f'{behavior_block}'
        f'Current failures: {run_fail_ids}. Historical failure counts: {prev_failure_counts}.\n'
        f'Diagnostics: {diagnostics}. Blockers: {blockers}. Inconclusive: {inconc}.\n'
        f'Available screenshots in run_dir: {avail_shots}.\n'
        f'Past similar episodes (FTS5): {json.dumps(ep_summary)}.\n'
        f'Existing Slot QA Flow Rules & Playbook:\n{existing_rules}\n\n'
    )

    tools_doc = (
        'You are the Hermes Root-Cause Analysis Agent. You may either call ONE diagnostic tool to inspect more evidence, '
        'or finish immediately with your structured verdict.\n'
        'Available tools:\n'
        '1. {"action": "tool", "tool": "inspect_failure_screenshot", "args": {"filename": "<png from list>"}} — inspect a screenshot via Vision\n'
        '2. {"action": "tool", "tool": "search_traffic", "args": {"keyword": "<endpoint/scenario/status>", "limit": 8}} — inspect HTTP/WS traffic\n'
        '3. {"action": "tool", "tool": "inspect_action_trace", "args": {"tail": 12}} — inspect executed steps & page errors\n'
        '4. {"action": "tool", "tool": "query_episodic_memory", "args": {"query": "<fail id or symptom>", "limit": 4}} — search past runs in FTS5\n\n'
        'To conclude, return JSON with action="finish" (or the verdict object directly):\n'
        '{"action": "finish", "classification": "game_bug|automation_gap|mixed|none", '
        '"bug_scope": "universal|persona_specific|automation_gap|unknown", "root_cause": str, '
        '"runtime_overrides": {"timing": {}, "flow": {}}, "target_fail_id": str|null, '
        '"new_rule": str|null, "promote_to_playbook": bool}\n'
        'Allowed runtime_overrides keys ONLY: '
        'timing.{settle_frames,post_reload_settle_s,post_offline_settle_s,post_bg_settle_s,post_reload_iframe_wait_s} '
        'and flow.{post_reload_modal_retries,post_offline_modal_retries,post_bg_extra_wait_ms,post_offline_extra_wait_ms,refocus_iframe_after_bg}.'
    )

    last_verdict = None
    for step_idx in range(1, max(1, int(max_steps)) + 1):
        usage = getattr(ai_client, 'usage', None)
        if isinstance(usage, dict) and usage.get('budget_exhausted'):
            break
        is_last = step_idx == max_steps
        scratchpad = f'\nTool observations so far:\n{json.dumps(agent_trace, indent=2)[:3000]}\n' if agent_trace else ''
        step_note = (
            '\nThis is your FINAL step. You MUST return the final verdict JSON (action="finish").'
            if is_last else f'\nStep {step_idx}/{max_steps}: call a tool only if needed, otherwise return action="finish".'
        )
        prompt = base_context + tools_doc + scratchpad + step_note
        resp = ai_client.text_json(prompt)
        if not isinstance(resp, dict):
            break

        action = str(resp.get('action') or '').strip().lower()
        tool_name = str(resp.get('tool') or '').strip()
        if (action == 'tool' or (tool_name and 'classification' not in resp)) and not is_last:
            t_args = resp.get('args') if isinstance(resp.get('args'), dict) else {}
            obs = None
            if tool_name == 'inspect_failure_screenshot':
                fname = Path(str(t_args.get('filename') or '')).name
                img_path = run_path / fname if fname else None
                if img_path and img_path.exists() and img_path.is_file() and img_path.suffix.lower() in ('.png', '.jpg', '.jpeg'):
                    try:
                        obs = ai_client.vision_json(
                            img_path,
                            'Inspect this slot QA failure screenshot. Identify any blocking modal/overlay, error dialog, '
                            'frozen reel/loading spinner, or unreadable/clipped HUD balance/bet/win. '
                            'Return JSON: {"screen_state": str, "blocking_ui": str|null, "hud_issue": str|null, "notes": str}',
                        )
                        evidence_cited.append(fname)
                    except Exception as err:
                        obs = {'error': str(err)}
                else:
                    obs = {'error': f'Screenshot not found: {fname}', 'available': avail_shots[:8]}
            elif tool_name == 'search_traffic':
                obs = _tool_search_traffic(traffic_rows, keyword=t_args.get('keyword', ''), limit=t_args.get('limit', 8))
                evidence_cited.append('traffic.jsonl')
            elif tool_name == 'inspect_action_trace':
                obs = _tool_inspect_action_trace(run_path, summary, tail=t_args.get('tail', 12))
                evidence_cited.append('action_trace.json')
            elif tool_name == 'query_episodic_memory':
                obs = search_episodic_memory(
                    t_args.get('query', ''),
                    provider=provider_tag or None,
                    limit=t_args.get('limit', 4),
                    exclude_run_dir=str(run_path),
                    db_path=episodic_db_path,
                )
                evidence_cited.append('hermes_episodic.db')
            else:
                obs = {'error': f'Unknown tool: {tool_name}'}

            agent_trace.append({
                'step': step_idx,
                'tool': tool_name,
                'args': t_args,
                'observation': obs,
            })
            continue

        # Accept either {"action": "finish", "result": {...}} or flat verdict keys
        verdict = resp.get('result') if isinstance(resp.get('result'), dict) else resp
        last_verdict = dict(verdict)
        break

    if last_verdict is None:
        last_verdict = {
            'classification': 'none',
            'root_cause': 'Agent reached step/budget cap without final verdict.',
            'runtime_overrides': {},
            'target_fail_id': None,
            'new_rule': None,
            'promote_to_playbook': False,
        }
    if agent_trace:
        last_verdict['agent_steps'] = [
            {'step': s['step'], 'tool': s['tool'], 'args': s['args']} for s in agent_trace
        ]
    if evidence_cited:
        last_verdict['evidence_cited'] = list(dict.fromkeys(evidence_cited))
    return last_verdict


def verify_or_rollback_profile(pending_patch, run_fail_ids, run_pass_ids, target_profile_path):
    """Safety gate: verify a pending profile patch against current run outcomes, or roll back on regression."""
    if not isinstance(pending_patch, dict) or not isinstance(pending_patch.get('snapshot'), dict):
        return None
    target_ids = [str(x).upper() for x in (pending_patch.get('target_fail_ids') or []) if x]
    pass_set = {str(x).upper() for x in (run_pass_ids or []) if x}
    fail_set = {str(x).upper() for x in (run_fail_ids or []) if x}
    baseline_fail_count = int(pending_patch.get('baseline_fail_count') or len(target_ids))

    fixed_targets = [tid for tid in target_ids if tid in pass_set]
    regressed = (len(fail_set) > baseline_fail_count) and (not fixed_targets)
    if regressed:
        snap = pending_patch['snapshot']
        target_profile_path = Path(target_profile_path)
        target_profile_path.parent.mkdir(parents=True, exist_ok=True)
        target_profile_path.write_text(json.dumps(snap, indent=2), encoding='utf-8')
        return {
            'status': 'rolled_back',
            'reason': f'Failures regressed from {baseline_fail_count} to {len(fail_set)} with 0 target fixes',
            'restored_snapshot': snap,
            'patched_fields': pending_patch.get('patched_fields') or [],
            'fixed_targets': [],
        }
    return {
        'status': 'verified',
        'reason': (
            f'Fixed target(s): {", ".join(fixed_targets)}'
            if fixed_targets else f'No regression ({len(fail_set)} <= {baseline_fail_count} failures)'
        ),
        'patched_fields': pending_patch.get('patched_fields') or [],
        'fixed_targets': fixed_targets,
    }


def verify_patch_with_replay(run_dir, game_id, profile_path=None, knowledge_path=None, runner_fn=None, timeout_s=300):
    """Optional immediate safety gate: replay action_trace.json after a profile patch and roll back if regressed."""
    run_path = Path(run_dir)
    trace_path = run_path / 'action_trace.json'
    if not trace_path.exists():
        return {'status': 'skipped', 'reason': 'No action_trace.json present for replay verification'}
    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    if not k_path.exists():
        return {'status': 'skipped', 'reason': 'No Hermes knowledge file found'}
    kb = json.loads(k_path.read_text(encoding='utf-8'))
    pending = ((kb.get('games') or {}).get(game_id) or {}).get('pending_patch_verification')
    if not pending:
        return {'status': 'skipped', 'reason': 'No pending profile patch to verify'}

    target_profile = Path(profile_path) if profile_path else (PROFILES_DIR / f'{game_id}.json')
    if runner_fn is not None:
        replay_summary = runner_fn(game_id, trace_path)
    else:
        cmd = [
            sys.executable,
            str(ROOT / 'scripts/run_auto_demo.py'),
            '--game', str(game_id),
            '--replay', str(trace_path),
            '--API-key', 'NO',
            '--headless',
        ]
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout_s)
        game_runs = ROOT / 'evidence/network/auto-runs' / str(game_id)
        latest_runs = sorted((p for p in game_runs.iterdir() if p.is_dir() and (p / 'summary.json').exists()), key=lambda p: p.stat().st_mtime) if game_runs.exists() else []
        if proc.returncode != 0 or not latest_runs:
            return {'status': 'error', 'reason': f'Replay exited with code {proc.returncode}'}
        replay_summary = json.loads((latest_runs[-1] / 'summary.json').read_text(encoding='utf-8'))

    fail_ids, pass_ids = _collect_run_outcomes(replay_summary or {}, {})
    verdict = verify_or_rollback_profile(pending, fail_ids, pass_ids, target_profile)
    if verdict:
        with _cross_process_lock(k_path.with_suffix('.lock')):
            kb = json.loads(k_path.read_text(encoding='utf-8'))
            gkb = kb['games'].setdefault(game_id, {'runs_analyzed': 0, 'history': []})
            gkb.pop('pending_patch_verification', None)
            gkb['last_patch_verification'] = {
                'status': verdict['status'],
                'reason': verdict['reason'],
                'fixed_targets': verdict['fixed_targets'],
                'verified_at': datetime.now(timezone.utc).isoformat(),
                'via': 'replay',
            }
            k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')
    return verdict or {'status': 'skipped', 'reason': 'Nothing to verify'}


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

    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    prev_failure_counts = {}
    prev_pending_patch = None
    if k_path.exists():
        try:
            prev_kb = json.loads(k_path.read_text(encoding='utf-8'))
            prev_gkb = (prev_kb.get('games') or {}).get(game_name) or {}
            prev_failure_counts = dict(prev_gkb.get('failure_counts') or {})
            prev_pending_patch = prev_gkb.get('pending_patch_verification')
        except Exception:
            prev_failure_counts = {}
            prev_pending_patch = None

    provider_tag = str(profile.get('provider') or summary.get('provider') or analysis.get('provider') or '')
    active_persona = persona or summary.get('persona') or 'standard'
    run_fail_ids, run_pass_ids = _collect_run_outcomes(summary, analysis)

    inferred = _infer_protocol_from_artifacts(discovery, traffic_rows)
    diagnostics = _diagnose_run(summary, analysis, inferred)

    # Safety Gate (Profile Curator): verify previous Hermes patch or roll back on regression
    patch_verification = None
    if apply_updates and prev_pending_patch:
        patch_verification = verify_or_rollback_profile(
            prev_pending_patch, run_fail_ids, run_pass_ids, target_profile_path
        )
        if patch_verification and patch_verification.get('status') == 'rolled_back':
            profile = copy.deepcopy(patch_verification['restored_snapshot'])

    pre_patch_profile = copy.deepcopy(profile)

    # Query episodic memory BEFORE AI learning so AI RCA can use historical context
    episodic_matches = []
    if run_fail_ids or diagnostics:
        query_str = ' '.join([*run_fail_ids, *diagnostics[:3]])
        episodic_matches = search_episodic_memory(
            query_str,
            provider=provider_tag or None,
            limit=4,
            exclude_run_dir=str(run_path),
            db_path=episodic_db_path,
        )

    ai_findings = _ai_enrich_profile(ai_client, run_path, profile, summary, discovery, traffic_rows) if ai_client else {}

    learned_fields = []
    auto_promoted = []
    rolled_back = bool(patch_verification and patch_verification.get('status') == 'rolled_back')
    if rolled_back:
        learned_fields.append(f"safety_gate_rollback: {patch_verification['reason']}")
    if apply_updates and not rolled_back:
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

        # Merge AI-inferred protocol endpoints & field_map (previously discarded)
        ai_proto = ai_findings.get('protocol') if isinstance(ai_findings.get('protocol'), dict) else {}
        if ai_proto:
            ai_eps = ai_proto.get('endpoints') if isinstance(ai_proto.get('endpoints'), dict) else {}
            spin_ep = ai_eps.get('spin') or ai_proto.get('spin_endpoint') or ai_proto.get('spin')
            load_ep = ai_eps.get('load') or ai_proto.get('load_endpoint') or ai_proto.get('load')
            if isinstance(spin_ep, str) and spin_ep.strip() and not endpoints.get('spin'):
                endpoints['spin'] = spin_ep.strip()
                learned_fields.append(f'ai.endpoints.spin={spin_ep.strip()}')
            if isinstance(load_ep, str) and load_ep.strip() and not endpoints.get('load'):
                endpoints['load'] = load_ep.strip()
                learned_fields.append(f'ai.endpoints.load={load_ep.strip()}')
            ai_fmap = ai_proto.get('field_map') if isinstance(ai_proto.get('field_map'), dict) else {}
            if ai_fmap:
                proto = profile.setdefault('protocol', {})
                fmap = proto.setdefault('field_map', {})
                for k, v in ai_fmap.items():
                    if isinstance(v, str) and v.strip() and not fmap.get(k):
                        fmap[k] = v.strip()
                        learned_fields.append(f'ai.protocol.field_map.{k}={v.strip()}')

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
                    if _is_valid_hud_box(v)
                }
                if valid_hud:
                    profile['hud_regions'] = valid_hud
                    learned_fields.append(f'ai.hud_regions={list(valid_hud.keys())}')

        if ai_findings.get('math_draft') and not profile.get('math_draft'):
            profile['math_draft'] = ai_findings['math_draft']
            learned_fields.append('ai.math_draft')

        # Persist AI-learned interactive bonus steps (click/drag) & icon-only fallback clicks for deterministic CI (--API-key NO)
        raw_bonus_actions = summary.get('learned_bonus_actions')
        if isinstance(raw_bonus_actions, list) and raw_bonus_actions:
            clean_ba = []
            for act in raw_bonus_actions[:10]:
                if not isinstance(act, dict) or act.get('rx') is None or act.get('ry') is None:
                    continue
                entry = {
                    'action_type': 'drag' if str(act.get('action_type', 'click')).lower() == 'drag' else 'click',
                    'rx': round(max(0.0, min(1.0, float(act['rx']))), 4),
                    'ry': round(max(0.0, min(1.0, float(act['ry']))), 4),
                }
                if entry['action_type'] == 'drag' and act.get('to_rx') is not None and act.get('to_ry') is not None:
                    entry['to_rx'] = round(max(0.0, min(1.0, float(act['to_rx']))), 4)
                    entry['to_ry'] = round(max(0.0, min(1.0, float(act['to_ry']))), 4)
                if act.get('label'):
                    entry['label'] = str(act['label'])[:40]
                clean_ba.append(entry)
            if clean_ba and not (profile.get('coords') or {}).get('bonus_actions'):
                profile.setdefault('coords', {})['bonus_actions'] = clean_ba
                learned_fields.append(f'ai.coords.bonus_actions({len(clean_ba)})')

        raw_fc = summary.get('learned_fallback_clicks')
        if isinstance(raw_fc, list) and raw_fc:
            coords = profile.setdefault('coords', {})
            existing_fc = list(coords.get('fallback_clicks') or [])
            added_fc = 0
            for fc in raw_fc[:5]:
                if not isinstance(fc, dict) or fc.get('rx') is None or fc.get('ry') is None:
                    continue
                rx_v = round(max(0.0, min(1.0, float(fc['rx']))), 4)
                ry_v = round(max(0.0, min(1.0, float(fc['ry']))), 4)
                if not any(abs(e.get('rx', -1) - rx_v) < 0.02 and abs(e.get('ry', -1) - ry_v) < 0.02 for e in existing_fc):
                    existing_fc.append({'rx': rx_v, 'ry': ry_v, 'label': str(fc.get('label') or 'icon')[:40]})
                    added_fc += 1
            if added_fc:
                coords['fallback_clicks'] = existing_fc[:5]
                learned_fields.append(f'ai.coords.fallback_clicks(+{added_fc})')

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

        # 2. Self-heal hud_regions.balance if leading digits are clipped, or use AI Vision re-calibration on persistent FIN-004 failure
        fin04 = fin_map.get('FIN-004') or {}
        fin04_healed_det = False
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
                        fin04_healed_det = True
            if ai_client and not fin04_healed_det:
                recal = _ai_recalibrate_hud_regions(ai_client, run_path, summary, analysis, profile)
                if recal:
                    hud = profile.setdefault('hud_regions', {})
                    for k, box_val in recal.items():
                        if hud.get(k) != box_val:
                            hud[k] = box_val
                            learned_fields.append(f'self_heal_ai: hud_regions.{k}')
                    ai_findings['hud_recalibration'] = recal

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

        # 5. Deterministic self-healing for recurring recovery failures (REC-001, NET-001, NEG-011)
        det_overrides = {'timing': {}, 'flow': {}}
        if 'REC-001' in run_fail_ids and int(prev_failure_counts.get('REC-001', 0)) >= 1:
            cur_rs = int(timing.get('post_reload_settle_s') or 12)
            cur_mr = int((profile.get('flow') or {}).get('post_reload_modal_retries') or 3)
            if cur_rs < 18:
                det_overrides['timing']['post_reload_settle_s'] = min(18, cur_rs + 3)
            if cur_mr < 5:
                det_overrides['flow']['post_reload_modal_retries'] = min(5, cur_mr + 1)
        if 'NET-001' in run_fail_ids and int(prev_failure_counts.get('NET-001', 0)) >= 1:
            cur_ns = int(timing.get('post_offline_settle_s') or 10)
            cur_nw = int((profile.get('flow') or {}).get('post_offline_extra_wait_ms') or 0)
            if cur_ns < 16:
                det_overrides['timing']['post_offline_settle_s'] = min(16, cur_ns + 3)
            if cur_nw < 2000:
                det_overrides['flow']['post_offline_extra_wait_ms'] = min(2000, cur_nw + 1000)
        if 'NEG-011' in run_fail_ids and int(prev_failure_counts.get('NEG-011', 0)) >= 1:
            cur_bs = int(timing.get('post_bg_settle_s') or 5)
            cur_bw = int((profile.get('flow') or {}).get('post_bg_extra_wait_ms') or 0)
            if cur_bs < 10:
                det_overrides['timing']['post_bg_settle_s'] = min(10, cur_bs + 2)
            if cur_bw < 1500:
                det_overrides['flow']['post_bg_extra_wait_ms'] = min(1500, cur_bw + 750)
            det_overrides['flow']['refocus_iframe_after_bg'] = True
        _apply_runtime_overrides_to_profile(profile, det_overrides, learned_fields, prefix='self_heal')

        # 6. Auto-verify & auto-promote quarantined rules when their target fail ID now PASSes
        if run_pass_ids:
            auto_promoted = auto_promote_verified_rules(
                game_id=game_name,
                passed_ids=run_pass_ids,
                rules_path=rules_path,
                provider=provider_tag or None,
                playbooks_dir=playbooks_dir,
            )
            for pline in auto_promoted:
                learned_fields.append(f'auto_promoted_rule: {pline[:90]}')

        # 7. Bounded Hermes RCA Agent -> inspect screenshots/traffic/trace/FTS5 -> runtime_overrides + Quarantine rule + Playbook
        if ai_client and (run_fail_ids or diagnostics or any(t.get('status') == 'inconclusive' for t in summary.get('tests', []))):
            existing_rules = load_flow_rules_context(rules_path=rules_path, max_chars=2400, provider=provider_tag or None, playbooks_dir=playbooks_dir)
            persona_soul_txt = _load_persona_soul_safe(active_persona)
            behavior_snap = build_game_behavior_snapshot(
                game_name,
                provider=provider_tag or None,
                knowledge_path=k_path,
                episodic_db_path=episodic_db_path,
            )
            try:
                rca_res = _run_hermes_rca_agent(
                    ai_client=ai_client,
                    run_path=run_path,
                    game_name=game_name,
                    provider_tag=provider_tag,
                    active_persona=active_persona,
                    run_fail_ids=run_fail_ids,
                    prev_failure_counts=prev_failure_counts,
                    diagnostics=diagnostics,
                    summary=summary,
                    traffic_rows=traffic_rows,
                    episodic_matches=episodic_matches,
                    existing_rules=existing_rules,
                    episodic_db_path=episodic_db_path,
                    max_steps=4,
                    persona_soul=persona_soul_txt,
                    behavior_snapshot=behavior_snap,
                )
                if isinstance(rca_res, dict):
                    ai_findings['episodic_rca'] = rca_res
                    ov = rca_res.get('runtime_overrides')
                    if isinstance(ov, dict) and rca_res.get('classification') in ('automation_gap', 'mixed', None):
                        applied_ai_ov = _apply_runtime_overrides_to_profile(profile, ov, learned_fields, prefix='ai_rca')
                        if applied_ai_ov and rca_res.get('promote_to_playbook') and provider_tag:
                            if update_provider_playbook(provider_tag, overrides=ov, playbooks_dir=playbooks_dir):
                                learned_fields.append(f'playbook_updated: {provider_tag}')
                    new_rule = rca_res.get('new_rule')
                    target_fid = rca_res.get('target_fail_id') or (run_fail_ids[0] if run_fail_ids else None)
                    if new_rule and append_learned_flow_rule(
                        new_rule,
                        game_id=game_name,
                        rules_path=rules_path,
                        persona=persona,
                        pending=True,
                        target_fail_id=target_fid,
                    ):
                        learned_fields.append(f'pending_flow_rule: {new_rule}')
            except Exception as err:
                ai_findings['flow_rule_error'] = str(err)

        profile_changed = profile != pre_patch_profile
        if learned_fields and profile_changed:
            target_profile_path.parent.mkdir(parents=True, exist_ok=True)
            target_profile_path.write_text(json.dumps(profile, indent=2), encoding='utf-8')
    else:
        profile_changed = False

    # Update persistent Hermes knowledge base (locked across concurrent worker processes)
    k_path.parent.mkdir(parents=True, exist_ok=True)
    with _cross_process_lock(k_path.with_suffix('.lock')):
        kb = json.loads(k_path.read_text(encoding='utf-8')) if k_path.exists() else {'games': {}}
        game_kb = kb['games'].setdefault(game_name, {'runs_analyzed': 0, 'history': []})
        game_kb['runs_analyzed'] += 1
        game_kb['last_run_dir'] = str(run_path)
        game_kb['last_updated'] = datetime.now(timezone.utc).isoformat()
        fc = game_kb.setdefault('failure_counts', {})
        for fid in set(run_fail_ids):
            fc[fid] = int(fc.get(fid, 0)) + 1

        if patch_verification:
            game_kb.pop('pending_patch_verification', None)
            game_kb['last_patch_verification'] = {
                'status': patch_verification['status'],
                'reason': patch_verification['reason'],
                'fixed_targets': patch_verification.get('fixed_targets') or [],
                'verified_at': game_kb['last_updated'],
            }
        if apply_updates and profile_changed and (not patch_verification or patch_verification.get('status') != 'rolled_back'):
            game_kb['pending_patch_verification'] = {
                'snapshot': pre_patch_profile,
                'patched_fields': list(learned_fields),
                'target_fail_ids': list(run_fail_ids),
                'baseline_fail_count': len(run_fail_ids),
                'run_dir': run_path.name,
                'timestamp': game_kb['last_updated'],
            }

        rca_obj = ai_findings.get('episodic_rca') if isinstance(ai_findings.get('episodic_rca'), dict) else None
        if rca_obj and rca_obj.get('classification') not in (None, 'none'):
            game_kb['last_rca'] = {
                'classification': rca_obj.get('classification'),
                'root_cause': str(rca_obj.get('root_cause') or '')[:240],
                'target_fail_id': rca_obj.get('target_fail_id'),
                'tools_used': [s.get('tool') for s in (rca_obj.get('agent_steps') or [])],
                'updated_at': game_kb['last_updated'],
            }

        game_kb['history'].append({
            'timestamp': game_kb['last_updated'],
            'run_dir': run_path.name,
            'persona': active_persona,
            'ai_mode': ai_client.provider if ai_client else 'NONE',
            'learned_fields': learned_fields,
            'diagnostics': diagnostics,
            'failed_ids': run_fail_ids,
        })
        game_kb['history'] = game_kb['history'][-20:]
        k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')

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
        f'- **Persona:** `{active_persona}`',
        f'- **AI Mode:** `{ai_client.provider if ai_client else "OFF (--API-key NO)"}`',
        f'- **AI Usage:** `{json.dumps(ai_usage)}`' if ai_usage else '- **AI Usage:** `N/A`',
        f'- **Profile Updated:** `{target_profile_path}` ({len(learned_fields)} new fields)',
        '',
        '## 1. Learned & Applied Improvements',
    ]
    lines.extend(f'- `{item}`' for item in learned_fields) if learned_fields else lines.append('- No new profile fields inferred (profile already populated or no new endpoints seen).')
    lines += ['', '## 2. Diagnostics & Next-Run Recommendations']
    lines.extend(f'- {d}' for d in diagnostics) if diagnostics else lines.append('- No blockers detected.')
    if isinstance(ai_findings.get('episodic_rca'), dict):
        rca = ai_findings['episodic_rca']
        lines += [
            '',
            '## 3. Hermes Agent Root-Cause Analysis',
            f"- **Classification:** `{rca.get('classification', 'unknown')}`",
            *([f"- **Bug Scope:** `{rca.get('bug_scope')}`"] if rca.get('bug_scope') else []),
            f"- **Root Cause:** {rca.get('root_cause') or 'N/A'}",
        ]
        if rca.get('agent_steps'):
            tools_str = ' -> '.join(f"{s['tool']}({json.dumps(s.get('args') or {})})" for s in rca['agent_steps'])
            lines.append(f'- **Agent Tool Trace:** `{tools_str}`')
        if rca.get('evidence_cited'):
            lines.append(f"- **Evidence Inspected:** `{', '.join(rca['evidence_cited'])}`")
    if patch_verification or (apply_updates and profile_changed):
        lines += ['', '## 4. Safety Gate (Profile Curator)']
        if patch_verification:
            lines.append(f"- **Previous Patch Gate:** `{patch_verification['status'].upper()}` — {patch_verification['reason']}")
        if apply_updates and profile_changed and (not patch_verification or patch_verification.get('status') != 'rolled_back'):
            lines.append('- **New Patch Snapshot Armed:** Pre-patch snapshot saved; next run will verify or auto-rollback on regression.')
    if episodic_matches:
        lines += ['', '## 5. Episodic Memory Matches (Past Similar Runs)']
        for ep in episodic_matches:
            lines.append(
                f"- `{ep['game_id']}` ({ep['persona']}, {ep['timestamp'][:10]}): failed={ep['failed_ids']} | fixes={ep['learned_fields'][:3]}"
            )
    if ai_findings:
        lines += ['', '## 6. AI Vision / Protocol Notes', f'```json\n{json.dumps(ai_findings, indent=2)[:2000]}\n```']

    (run_path / 'hermes_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {
        'game': game_name,
        'persona': active_persona,
        'ai_mode': ai_client.provider if ai_client else 'NONE',
        'learned_fields': learned_fields,
        'auto_promoted_rules': auto_promoted,
        'patch_verification': patch_verification,
        'rca': ai_findings.get('episodic_rca'),
        'diagnostics': diagnostics,
        'episodic_matches': episodic_matches,
        'profile_path': str(target_profile_path),
        'hermes_report': str(run_path / 'hermes_report.md'),
    }


def synthesize_cross_persona(persona_run_dirs, game_id=None, knowledge_path=None, rules_path=None, ai_client=None):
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
    fail_id_to_personas = {}
    fail_id_detail = {}
    for pid, pdata in per_persona.items():
        for item in pdata['failures']:
            cid = item['id']
            fail_id_to_personas.setdefault(cid, []).append(pid)
            fail_id_detail.setdefault(cid, item.get('detail') or '')

    universal_bugs = [
        {'id': cid, 'personas': sorted(set(pids)), 'detail': fail_id_detail.get(cid, '')}
        for cid, pids in sorted(fail_id_to_personas.items())
        if len(set(pids)) >= 2
    ]
    if universal_bugs:
        uni_str = ', '.join(f"{u['id']} ({'+'.join(u['personas'])})" for u in universal_bugs)
        cross_persona_highlights.append(f'Universal (2+ personas): {uni_str}')

    exclusive_by_persona = {}
    for pid, pdata in per_persona.items():
        other_fail_ids = set().union(*(ids for opid, ids in fail_ids_by_persona.items() if opid != pid)) if len(fail_ids_by_persona) > 1 else set()
        exclusive = [item for item in pdata['failures'] if item['id'] not in other_fail_ids]
        pdata['unique_bugs'] = exclusive
        if exclusive:
            exclusive_by_persona[pid] = [item['id'] for item in exclusive]
            ids_str = ', '.join(item['id'] for item in exclusive)
            cross_persona_highlights.append(f'Exclusive to {pid}: {ids_str}')

    synthesis = {
        'game': inferred_game or 'unknown',
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'personas': per_persona,
        'universal_bugs': universal_bugs,
        'exclusive_by_persona': exclusive_by_persona,
        'totals': {
            'personas_run': len(per_persona),
            'pass': sum(p['pass_count'] for p in per_persona.values()),
            'fail': sum(p['fail_count'] for p in per_persona.values()),
            'blocked': sum(p['blocked_count'] for p in per_persona.values()),
            'universal_bugs_total': len(universal_bugs),
            'unique_bugs_total': sum(len(p['unique_bugs']) for p in per_persona.values()),
        },
        'cross_persona_highlights': cross_persona_highlights,
    }

    if ai_client and synthesis['totals']['fail'] > 0:
        compact = {
            pid: {
                'focus_area': p['focus_area'],
                'pass': p['pass_count'],
                'fail': p['fail_count'],
                'failures': p['failures'][:6],
                'unique_bugs': p['unique_bugs'][:4],
            }
            for pid, p in per_persona.items()
        }
        syn_prompt = (
            f'Cross-persona QA synthesis for slot game "{inferred_game or "unknown"}". '
            f'Universal bugs (reproduced across 2+ personas): {universal_bugs}. '
            f'Highlights: {cross_persona_highlights}. Persona results: {json.dumps(compact)}. '
            'Distinguish universal game defects from persona-specific stress/UI/math edge cases. '
            'Return strict JSON: {"summary": "<2 concise sentences explaining universal vs persona-exclusive bugs>", '
            '"priority_action": "<1 concrete engineering or QA config fix>"}'
        )
        try:
            ai_syn = ai_client.text_json(syn_prompt)
            if isinstance(ai_syn, dict) and ai_syn.get('summary'):
                synthesis['ai_summary'] = ai_syn
        except Exception:
            pass

    k_path = Path(knowledge_path) if knowledge_path else KNOWLEDGE_PATH
    k_path.parent.mkdir(parents=True, exist_ok=True)
    with _cross_process_lock(k_path.with_suffix('.lock')):
        kb = json.loads(k_path.read_text(encoding='utf-8')) if k_path.exists() else {'games': {}}
        game_kb = kb['games'].setdefault(inferred_game or 'unknown', {'runs_analyzed': 0, 'history': []})
        game_kb['persona_synthesis'] = {
            'generated_at': synthesis['generated_at'],
            'totals': synthesis['totals'],
            'universal_bugs': universal_bugs,
            'exclusive_by_persona': exclusive_by_persona,
            'highlights': cross_persona_highlights,
            **({'ai_summary': synthesis['ai_summary']} if synthesis.get('ai_summary') else {}),
        }
        k_path.write_text(json.dumps(kb, indent=2), encoding='utf-8')

    return synthesis
