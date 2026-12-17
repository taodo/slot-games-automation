"""Evaluate latest QA run results and dispatch Slack/Teams/Webhook alerts on regressions or memory leaks."""

import argparse
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.parse
import urllib.request

from env_loader import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HISTORY = ROOT / 'memory/run_history.jsonl'


def _normalize_games_filter(games):
    if not games:
        return None
    if isinstance(games, str):
        items = [g.strip() for g in games.split(',') if g.strip()]
    else:
        items = [str(g).strip() for g in games if str(g).strip()]
    return set(items) if items else None


def _load_latest_and_prev(history_path=None, games=None):
    hpath = Path(history_path) if history_path else DEFAULT_HISTORY
    if not hpath.exists():
        return {}, {}
    active_games = _normalize_games_filter(games)
    if active_games is None and hpath.resolve() == DEFAULT_HISTORY.resolve():
        cfg_path = ROOT / 'profiles/games_config.json'
        if cfg_path.exists():
            try:
                active_games = set((json.loads(cfg_path.read_text(encoding='utf-8')).get('games') or {}).keys())
            except Exception:
                active_games = None
    latest_by_game = {}
    prev_by_game = {}
    for line in hpath.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        g = str(rec.get('game') or '')
        if not g or (active_games is not None and g not in active_games):
            continue
        if g in latest_by_game:
            prev_by_game[g] = latest_by_game[g]
        latest_by_game[g] = rec
    return latest_by_game, prev_by_game


def _load_persona_summary_table(latest_by_game, auto_runs_dir=None):
    """Build an aligned monospace Multi-Persona table from persona_summary.json (only when matching latest run)."""
    ar_dir = Path(auto_runs_dir) if auto_runs_dir else (ROOT / 'evidence/network/auto-runs')
    rows = []
    if not ar_dir.exists():
        return ''
    for game in sorted(latest_by_game.keys()):
        rec = latest_by_game.get(game) or {}
        latest_run_name = str(rec.get('run_name') or '')
        ps_path = ar_dir / game / 'persona_summary.json'
        if not ps_path.exists():
            continue
        try:
            ps = json.loads(ps_path.read_text(encoding='utf-8'))
        except Exception:
            continue
        personas = ps.get('personas') or {}
        if not personas:
            continue
        ps_run_names = {str((pdata or {}).get('run_name') or '') for pdata in personas.values() if isinstance(pdata, dict)}
        if latest_run_name and ps_run_names and latest_run_name not in ps_run_names:
            p, f, b = int(rec.get('pass') or 0), int(rec.get('fail') or 0), int(rec.get('blocked') or 0)
            cols = {pname: (f'{p}/{f}/{b}' if f'-{pname}' in latest_run_name else '-') for pname in ('perfectionist', 'diligent', 'chaotic')}
            rows.append(f"{game[:18]:<18} {cols['perfectionist']:<11} {cols['diligent']:<11} {cols['chaotic']:<11} (previous multi-persona stale)")
            continue
        cols = {}
        for pname in ('perfectionist', 'diligent', 'chaotic'):
            pdata = personas.get(pname)
            if isinstance(pdata, dict):
                cols[pname] = f"{int(pdata.get('pass_count') or 0)}/{int(pdata.get('fail_count') or 0)}/{int(pdata.get('blocked_count') or 0)}"
            else:
                cols[pname] = '-'
        hl = ps.get('cross_persona_highlights') or []
        hl_txt = '; '.join(
            str(x)
            .replace('Exclusive to perfectionist:', 'perf:')
            .replace('Exclusive to diligent:', 'dili:')
            .replace('Exclusive to chaotic:', 'chao:')
            for x in hl[:2]
        )
        if len(hl_txt) > 38:
            hl_txt = hl_txt[:35] + '...'
        rows.append(
            f"{game[:18]:<18} {cols['perfectionist']:<11} {cols['diligent']:<11} {cols['chaotic']:<11} {hl_txt or '-'}"
        )
    if not rows:
        return ''
    header = f"{'Game':<18} {'Perfection':<11} {'Diligent':<11} {'Chaotic':<11} {'Exclusive Findings'}"
    sep = '-' * 82
    return '```\n' + '\n'.join([header, sep, *rows]) + '\n```'


def evaluate_alerts(history_path=None, heap_threshold_mb=50.0, games=None):
    """Scan latest run per game in run_history.jsonl and return alert objects for failures or heap spikes."""
    latest_by_game, prev_by_game = _load_latest_and_prev(history_path, games=games)

    alerts = []
    for game, rec in sorted(latest_by_game.items()):
        failed_ids = list(rec.get('failed_ids') or [])
        prev_failed = set((prev_by_game.get(game) or {}).get('failed_ids') or [])
        new_fails = [fid for fid in failed_ids if fid not in prev_failed]
        heap_delta = rec.get('heap_delta_mb')
        heap_alert = heap_delta is not None and float(heap_delta) > float(heap_threshold_mb)
        if failed_ids or heap_alert:
            alerts.append({
                'game': game,
                'provider': rec.get('provider') or 'unknown',
                'run_name': rec.get('run_name') or '',
                'fail_count': int(rec.get('fail') or len(failed_ids)),
                'failed_ids': failed_ids,
                'new_failed_ids': new_fails,
                'heap_delta_mb': heap_delta,
                'heap_alert': heap_alert,
                'pass_rate': rec.get('pass_rate'),
            })
    return alerts


def build_webhook_payload(alerts, report_url=None):
    """Format alerts into a Slack/Teams-compatible JSON webhook payload."""
    ts = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    lines = [f'*Slot QA Alert Summary* ({ts}) — {len(alerts)} game(s) require attention:']
    for a in alerts:
        parts = [f"- *{a['game']}* (`{a['provider']}`)"]
        if a['failed_ids']:
            new_tag = f" [NEW: {', '.join(a['new_failed_ids'])}]" if a['new_failed_ids'] else ''
            parts.append(f"FAIL ({a['fail_count']}): {', '.join(a['failed_ids'][:6])}{new_tag}")
        if a['heap_alert']:
            parts.append(f"MEMORY LEAK: +{a['heap_delta_mb']} MB")
        lines.append(' | '.join(parts))
    if report_url:
        lines.append(f'Report: {report_url}')
    return {'text': '\n'.join(lines), 'alerts': alerts}


def _truncate_clean(text, max_len=160):
    """Truncate text at a sentence or word boundary without cutting mid-word."""
    txt = ' '.join(str(text or '').split())
    if len(txt) <= max_len:
        return txt
    # Prefer ending at the first complete sentence if it's reasonably informative (>= 45 chars)
    head = txt[:max_len]
    for sep in ('. ', '; '):
        pos = head.rfind(sep)
        if pos >= 45:
            return head[:pos + 1].strip()
    cut = head.rsplit(' ', 1)[0].rstrip(' ,;:-')
    return (cut or head.rstrip()) + '...'


def _load_hermes_rca_notes(game_names, knowledge_path=None):
    """Read latest Hermes AI RCA classifications for the reported games from hermes_knowledge.json."""
    kpath = Path(knowledge_path) if knowledge_path else (ROOT / 'memory/hermes_knowledge.json')
    if not kpath.exists():
        return []
    try:
        kb = json.loads(kpath.read_text(encoding='utf-8'))
    except Exception:
        return []
    games_map = kb.get('games') or {}
    notes = []
    for g in sorted(game_names):
        gkb = games_map.get(g) or {}
        rca = gkb.get('last_rca')
        if isinstance(rca, dict) and rca.get('classification') not in (None, 'none'):
            raw_cls = str(rca['classification']).strip().upper()
            cls = 'Test_Config' if raw_cls == 'AUTOMATION_GAP' else raw_cls
            rc = _truncate_clean(rca.get('root_cause') or '', max_len=165)
            notes.append(f'`{g}` [{cls}]: {rc}' if rc else f'`{g}` [{cls}]')
    return notes[:8]


def build_summary_payload(history_path=None, heap_threshold_mb=50.0, report_url=None, games=None, knowledge_path=None):
    """Format a clean Slack table + Key Takeaways multi-game QA summary."""
    latest_by_game, prev_by_game = _load_latest_and_prev(history_path, games=games)
    ts_local = datetime.now().strftime('%Y-%m-%d %H:%M')
    if not latest_by_game:
        return {
            'text': f'Slot QA Report ({ts_local}) — No runs recorded yet.',
            'blocks': [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': f'*Slot QA Report* ({ts_local})\nNo runs recorded yet.'}}],
            'alerts': [],
        }

    total_p = sum(int(r.get('pass') or 0) for r in latest_by_game.values())
    total_f = sum(int(r.get('fail') or 0) for r in latest_by_game.values())
    total_b = sum(int(r.get('blocked') or 0) for r in latest_by_game.values())
    denom = total_p + total_f
    overall_rate = round((total_p / denom) * 100.0, 1) if denom > 0 else (0.0 if total_b > 0 else 100.0)

    heaps = [float(r['heap_delta_mb']) for r in latest_by_game.values() if r.get('heap_delta_mb') is not None]
    max_heap = max(heaps) if heaps else None
    heap_status = (
        'N/A' if max_heap is None
        else (f'Leak Alert (+{max_heap:.2f} MB)' if max_heap > float(heap_threshold_mb) else f'Healthy (max {max_heap:+.2f} MB)')
    )

    header_emoji = '✅' if (total_f == 0 and total_p > 0) else '⚠️'
    blocks = [
        {
            'type': 'header',
            'text': {'type': 'plain_text', 'text': f'{header_emoji} Slot QA Report — {ts_local}', 'emoji': True},
        },
        {
            'type': 'section',
            'fields': [
                {'type': 'mrkdwn', 'text': f'*Games:* {len(latest_by_game)}'},
                {'type': 'mrkdwn', 'text': f'*Pass Rate:* {overall_rate}%'},
                {'type': 'mrkdwn', 'text': f'*Checks:* {total_p}P / {total_f}F / {total_b}B'},
                {'type': 'mrkdwn', 'text': f'*Memory:* {heap_status}'},
            ],
        },
    ]

    alerts = []
    new_fail_games = []
    passing_games = []
    table_rows = [
        f"{'Game':<18} {'Provider':<14} {'P/F/B':<11} {'Rate':>6} {'Spin':>6} {'Heap':>7}  Status",
        '-' * 76,
    ]
    fail_details = []
    text_lines = [f'Slot QA Summary ({ts_local}) — {len(latest_by_game)} game(s) | {total_p}P / {total_f}F / {total_b}B ({overall_rate}%)']

    for game, rec in sorted(latest_by_game.items()):
        failed_ids = list(rec.get('failed_ids') or [])
        prev_failed = set((prev_by_game.get(game) or {}).get('failed_ids') or [])
        new_fails = [fid for fid in failed_ids if fid not in prev_failed]
        heap_delta = rec.get('heap_delta_mb')
        heap_alert = heap_delta is not None and float(heap_delta) > float(heap_threshold_mb)
        p, f, b = int(rec.get('pass') or 0), int(rec.get('fail') or 0), int(rec.get('blocked') or 0)
        rate = rec.get('pass_rate', 100.0)
        avg_ms = rec.get('avg_settle_ms')
        spin_s = f"{float(avg_ms) / 1000.0:.2f}s" if avg_ms is not None else 'N/A'
        heap_s = f"{float(heap_delta):+.1f}M" if heap_delta is not None else 'N/A'
        prov = str(rec.get('provider') or 'unknown')
        status_tag = 'FAIL' if (failed_ids or heap_alert) else ('BLOCKED' if (p == 0 and b > 0) else 'PASS')
        pfb = f'{p}/{f}/{b}'
        if p == 0 and f == 0 and b > 0:
            rate = 0.0
        table_rows.append(
            f"{game[:18]:<18} {prov[:14]:<14} {pfb:<11} {str(rate)+'%':>6} {spin_s:>6} {heap_s:>7}  {status_tag}"
        )

        if failed_ids or heap_alert:
            if new_fails:
                new_fail_games.append(f'{game} ({len(new_fails)} new)')
            fail_items = ', '.join(f'`{fid}`' + (' _(new)_' if fid in new_fails else '') for fid in failed_ids[:6])
            if len(failed_ids) > 6:
                fail_items += f' _(+{len(failed_ids) - 6} more)_'
            fail_details.append(f'• *{game}*: {fail_items}' if failed_ids else f'• *{game}*: Memory leak `+{heap_delta} MB`')
            text_lines.append(f'[FAIL] {game} ({prov}): {pfb} ({rate}%) | {", ".join(failed_ids[:6])}')
            alerts.append({'game': game, 'failed_ids': failed_ids, 'new_failed_ids': new_fails, 'heap_alert': heap_alert})
        elif status_tag == 'BLOCKED':
            text_lines.append(f'[BLOCKED] {game} ({prov}): {pfb} ({rate}%)')
        else:
            passing_games.append(game)
            text_lines.append(f'[PASS] {game} ({prov}): {pfb} ({rate}%)')

    blocks.append({'type': 'section', 'text': {'type': 'mrkdwn', 'text': '```\n' + '\n'.join(table_rows) + '\n```'}})

    if fail_details:
        blocks.append({'type': 'section', 'text': {'type': 'mrkdwn', 'text': '*Failed Checks*\n' + '\n'.join(fail_details)}})

    persona_table = _load_persona_summary_table(latest_by_game)
    if persona_table:
        blocks.append({'type': 'section', 'text': {'type': 'mrkdwn', 'text': '*Multi-Persona Coverage (P/F/B)*\n' + persona_table}})

    takeaways = []
    if total_f == 0 and total_p > 0:
        takeaways.append(f'• *Release Readiness:* All {len(latest_by_game)} games passed with 0 failures.')
    elif total_p == 0 and total_b > 0:
        takeaways.append(f'• *Release Readiness:* All {len(latest_by_game)} games `BLOCKED` ({total_b} checks) — 0 checks passed.')
    else:
        takeaways.append(
            f'• *Stability:* {len(passing_games)}/{len(latest_by_game)} games clean (`{", ".join(passing_games) or "none"}`); '
            f'{len(alerts)} game(s) have failures ({total_f} total).'
        )
    if new_fail_games:
        takeaways.append(f'• *New Regressions:* {", ".join(new_fail_games)} — inspect screenshots/videos/HAR in thread.')
    if total_b > 0:
        takeaways.append(f'• *Coverage Gap:* {total_b} checks `BLOCKED` (mostly missing WS field maps or uncalibrated controls).')
    rca_notes = _load_hermes_rca_notes(latest_by_game.keys(), knowledge_path=knowledge_path)
    if rca_notes:
        indented = '\n'.join(f'    ◦ {note}' for note in rca_notes)
        takeaways.append('• *Hermes AI RCA:*\n' + indented)
    takeaways.append(f'• *Performance & Memory:* {heap_status}.')

    blocks.append({'type': 'divider'})
    blocks.append({'type': 'section', 'text': {'type': 'mrkdwn', 'text': '*Key Takeaways*\n' + '\n'.join(takeaways)}})

    footer = f'Full Report: `{report_url}` · Evidence (screenshots, videos, HAR) attached in thread' if report_url else 'Full Report: `evidence/reports/showcase_report.html` · Evidence (screenshots, videos, HAR) attached in thread'
    blocks.append({'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': footer}]})

    return {'text': '\n'.join(text_lines), 'blocks': blocks, 'alerts': alerts}


def send_webhook(webhook_url, payload, timeout=10):
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def _slim_har_for_slack(har_path, max_bytes=8 * 1024 * 1024):
    """Return har_path if <= max_bytes, else write a slimmed .har keeping API/WS entries and stripping heavy media bodies."""
    if not har_path.exists():
        return None
    if har_path.stat().st_size <= max_bytes:
        return har_path
    try:
        data = json.loads(har_path.read_text(encoding='utf-8', errors='replace'))
        entries = (data.get('log') or {}).get('entries') or []
        for entry in entries:
            resp = entry.get('response') or {}
            content = resp.get('content') or {}
            mime = str(content.get('mimeType') or '').lower()
            txt = content.get('text')
            if isinstance(txt, str) and (
                mime.startswith(('image/', 'audio/', 'video/', 'font/'))
                or 'javascript' in mime
                or 'wasm' in mime
                or 'octet-stream' in mime
                or len(txt) > 16384
            ):
                content['text'] = f'[stripped {len(txt)} chars ({mime}) for Slack]'
        slim_path = har_path.with_name(f'{har_path.stem}_slack.har')
        slim_text = json.dumps(data, ensure_ascii=False)
        if len(slim_text.encode('utf-8')) > max_bytes:
            for entry in entries:
                content = (entry.get('response') or {}).get('content') or {}
                txt = content.get('text')
                if isinstance(txt, str) and len(txt) > 1024:
                    content['text'] = txt[:1024] + '...[truncated]'
            slim_text = json.dumps(data, ensure_ascii=False)
        slim_path.write_text(slim_text, encoding='utf-8')
        if slim_path.stat().st_size <= max_bytes:
            return slim_path
    except Exception:
        return None
    return None


def collect_failure_attachments(auto_runs_dir=None, reports_dir=None, max_images=6, max_videos=4, max_hars=3, games=None):
    """Collect failure screenshots, trimmed fail_*.webm clips, failure_network.har, and showcase_report.html."""
    ar_dir = Path(auto_runs_dir) if auto_runs_dir else (ROOT / 'evidence/network/auto-runs')
    rep_dir = Path(reports_dir) if reports_dir else (ROOT / 'evidence/reports')
    allowed_games = _normalize_games_filter(games)
    images = []
    videos = []
    hars = []
    seen_paths = set()

    def _add(bucket, limit, fpath, title, min_bytes=0):
        if len(bucket) >= limit or not fpath.exists():
            return
        sz = fpath.stat().st_size
        if sz < min_bytes or sz > 15 * 1024 * 1024:
            return
        key = str(fpath.resolve())
        if key in seen_paths:
            return
        seen_paths.add(key)
        bucket.append((fpath, title))

    if ar_dir.exists():
        for gdir in sorted(p for p in ar_dir.iterdir() if p.is_dir()):
            if allowed_games is not None and gdir.name not in allowed_games:
                continue
            runs = [r for r in gdir.iterdir() if r.is_dir() and (r / 'summary.json').exists()]
            if not runs:
                continue
            latest = max(runs, key=lambda p: p.stat().st_mtime)
            try:
                summary = json.loads((latest / 'summary.json').read_text(encoding='utf-8'))
            except Exception:
                continue

            has_fail = False
            for sc in summary.get('scenarios') or []:
                if sc.get('status') == 'FAIL':
                    has_fail = True
                    if sc.get('evidence'):
                        ev_p = latest / str(sc['evidence'])
                        if ev_p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                            _add(images, max_images, ev_p, f"{gdir.name} — {sc.get('id')} (screenshot)")
                    if sc.get('video_clip'):
                        _add(videos, max_videos, latest / str(sc['video_clip']), f"{gdir.name} — {sc.get('id')} (video)")
            for t in summary.get('tests') or []:
                if str(t.get('status', '')).lower() == 'fail':
                    has_fail = True
                    if t.get('screenshot'):
                        ev_p = latest / str(t['screenshot'])
                        if ev_p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                            _add(images, max_images, ev_p, f"{gdir.name} — {t.get('scenario')} (screenshot)")
                    if t.get('video_clip'):
                        _add(videos, max_videos, latest / str(t['video_clip']), f"{gdir.name} — {t.get('scenario')} (video)")

            fin_fails = [k for k, v in (summary.get('financial_assertions') or {}).items() if isinstance(v, dict) and v.get('status') == 'FAIL']
            if fin_fails:
                has_fail = True
                for vc in summary.get('video_clips') or []:
                    vname = vc.get('file') if isinstance(vc, dict) else vc
                    vid_lbl = vc.get('id') if isinstance(vc, dict) and vc.get('id') else vname
                    if vname:
                        _add(videos, max_videos, latest / str(vname), f"{gdir.name} — {vid_lbl} (video)")
                settled = sorted(latest.glob('*-settled.png'), key=lambda p: p.stat().st_mtime)
                if settled:
                    _add(images, max_images, settled[-1], f"{gdir.name} — {', '.join(fin_fails[:2])} (last settled)")

            if has_fail:
                for vc in summary.get('video_clips') or []:
                    vname = vc.get('file') if isinstance(vc, dict) else vc
                    vid_lbl = vc.get('id') if isinstance(vc, dict) and vc.get('id') else vname
                    if vname:
                        _add(videos, max_videos, latest / str(vname), f"{gdir.name} — {vid_lbl} (video)")
                for vpath in sorted(latest.glob('fail_*.webm')):
                    _add(videos, max_videos, vpath, f"{gdir.name} — {vpath.stem} (video)")
                if summary.get('video_file'):
                    _add(videos, max_videos, latest / str(summary['video_file']), f"{gdir.name} — failure recording", min_bytes=50 * 1024)
                har_name = summary.get('har_file') or 'failure_network.har'
                har_p = latest / str(har_name)
                if har_p.exists():
                    attach_har = _slim_har_for_slack(har_p)
                    if attach_har:
                        _add(hars, max_hars, attach_har, f"{gdir.name} — {har_p.name}")

    thread_files = images + videos + hars
    showcase_html = rep_dir / 'showcase_report.html'
    main_files = [(showcase_html, 'Multi-Game QA Showcase Report (Download & Open in Browser)')] if showcase_html.exists() else []
    return {'thread_files': thread_files, 'main_files': main_files}


def build_portable_showcase_html(showcase_path, reports_dir=None, base_url=None):
    """Rewrite showcase_report.html so downloaded Slack HTML has inline base64 images and working links."""
    src_path = Path(showcase_path)
    if not src_path.exists():
        return None
    rep_dir = Path(reports_dir) if reports_dir else src_path.parent
    html_text = src_path.read_text(encoding='utf-8')
    b64_cache = {}

    def _to_data_uri(rel_path):
        if rel_path in b64_cache:
            return b64_cache[rel_path]
        target = (rep_dir / rel_path).resolve()
        if not target.exists() or not target.is_file():
            return None
        try:
            import io
            from PIL import Image
            with Image.open(target) as im:
                im = im.convert('RGB')
                im.thumbnail((720, 450))
                buf = io.BytesIO()
                im.save(buf, format='JPEG', quality=78)
                uri = 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        except Exception:
            ext = target.suffix.lower()
            mime = 'image/jpeg' if ext in ('.jpg', '.jpeg') else ('image/webp' if ext == '.webp' else 'image/png')
            uri = f'data:{mime};base64,' + base64.b64encode(target.read_bytes()).decode('ascii')
        b64_cache[rel_path] = uri
        return uri

    def _replace_img_attr(m):
        rel = m.group(2)
        uri = _to_data_uri(rel)
        return f'{m.group(1)}{uri}{m.group(3)}' if uri else m.group(0)

    # Inline src="../network/..." and openLightbox('../network/...')
    html_text = re.sub(r'(src=["\'])(\.\./network/[^"\']+)(["\'])', _replace_img_attr, html_text)
    html_text = re.sub(r'(openLightbox\(["\'])(\.\./network/[^"\']+)(["\'])', _replace_img_attr, html_text)

    if base_url:
        clean_base = base_url.rstrip('/')
        html_text = re.sub(
            r'href=["\']\.\./network/([^"\']+)["\']',
            lambda m: f'href="{clean_base}/evidence/network/{m.group(1)}"',
            html_text,
        )
    else:
        embedded_files = {}

        def _embed_text_file(rel_path, max_bytes=250 * 1024):
            if rel_path in embedded_files:
                return True
            target = (rep_dir / rel_path).resolve()
            if not target.exists() or not target.is_file():
                return False
            raw_bytes = target.read_bytes()
            if len(raw_bytes) > max_bytes:
                txt = raw_bytes[-max_bytes:].decode('utf-8', errors='replace')
                if '\n' in txt:
                    txt = txt.split('\n', 1)[1]
                txt = f'[... truncated to last {max_bytes // 1024} KB for Slack portable HTML ...]\n' + txt
            else:
                txt = raw_bytes.decode('utf-8', errors='replace')
                if rel_path.endswith('report.html'):
                    run_parent = target.parent
                    txt = re.sub(
                        r'(src=["\'])([^"\']+\.(?:png|jpg|jpeg|webp))(["\'])',
                        lambda im_m: (
                            f'{im_m.group(1)}data:image/jpeg;base64,{base64.b64encode((run_parent / im_m.group(2)).read_bytes()).decode("ascii")}{im_m.group(3)}'
                            if (not im_m.group(2).startswith(('data:', 'http')) and (run_parent / im_m.group(2)).exists() and (run_parent / im_m.group(2)).stat().st_size <= 250 * 1024)
                            else im_m.group(0)
                        ),
                        txt,
                    )
            embedded_files[rel_path] = txt
            return True

        def _replace_portable_href(m):
            rel = m.group(1)
            if rel.endswith('report.html') and _embed_text_file(rel, max_bytes=512 * 1024):
                safe_key = html_escape_attr(rel)
                return f'href="#" onclick="return openEmbeddedFile(\'{safe_key}\', \'text/html\')"'
            if rel.endswith(('.jsonl', '.json', '.har', '.md', '.txt')) and _embed_text_file(rel, max_bytes=180 * 1024):
                safe_key = html_escape_attr(rel)
                return f'href="#" onclick="return openEmbeddedFile(\'{safe_key}\', \'text/plain\')"'
            return 'href="#sec-overview"'

        def html_escape_attr(val):
            return val.replace('\\', '\\\\').replace("'", "\\'")

        html_text = re.sub(r'href=["\'](\.\./network/[^"\']+)["\']', _replace_portable_href, html_text)
        if embedded_files:
            payload_js = json.dumps(embedded_files).replace('</', '<\\/')
            helper_script = (
                f'<script>\n'
                f'window.__EMBEDDED_FILES__ = {payload_js};\n'
                f'function openEmbeddedFile(key, mime) {{\n'
                f'  var txt = (window.__EMBEDDED_FILES__ || {{}})[key];\n'
                f'  if (!txt) return false;\n'
                f'  var url = URL.createObjectURL(new Blob([txt], {{type: mime + ";charset=utf-8"}}));\n'
                f'  window.open(url, "_blank");\n'
                f'  return false;\n'
                f'}}\n'
                f'</script>\n</body>'
            )
            if '</body>' in html_text:
                html_text = html_text.replace('</body>', helper_script, 1)
            else:
                html_text += helper_script

    return html_text


def upload_slack_file(bot_token, channel_id, file_path, title=None, thread_ts=None, timeout=20):
    """Upload a local file to Slack (optionally inside a thread via thread_ts)."""
    fpath = Path(file_path)
    raw = fpath.read_bytes()
    form = urllib.parse.urlencode({'filename': fpath.name, 'length': len(raw)}).encode('utf-8')
    req1 = urllib.request.Request(
        'https://slack.com/api/files.getUploadURLExternal',
        data=form,
        headers={'Authorization': f'Bearer {bot_token}', 'Content-Type': 'application/x-www-form-urlencoded'},
        method='POST',
    )
    with urllib.request.urlopen(req1, timeout=timeout) as r1:
        meta = json.loads(r1.read().decode('utf-8'))
    if not meta.get('ok'):
        raise RuntimeError(f"Slack getUploadURLExternal error: {meta.get('error', 'unknown')}")

    req2 = urllib.request.Request(meta['upload_url'], data=raw, method='POST')
    with urllib.request.urlopen(req2, timeout=timeout) as r2:
        r2.read()

    complete_obj = {
        'files': [{'id': meta['file_id'], 'title': title or fpath.name}],
        'channel_id': channel_id,
    }
    if thread_ts:
        complete_obj['thread_ts'] = thread_ts
    complete_body = json.dumps(complete_obj).encode('utf-8')
    req3 = urllib.request.Request(
        'https://slack.com/api/files.completeUploadExternal',
        data=complete_body,
        headers={'Authorization': f'Bearer {bot_token}', 'Content-Type': 'application/json; charset=utf-8'},
        method='POST',
    )
    with urllib.request.urlopen(req3, timeout=timeout) as r3:
        done = json.loads(r3.read().decode('utf-8'))
    if not done.get('ok'):
        raise RuntimeError(f"Slack completeUploadExternal error: {done.get('error', 'unknown')}")
    return done


def send_slack_bot_message(bot_token, channel_id, text, blocks=None, timeout=10):
    body_obj = {'channel': channel_id, 'text': text}
    if blocks:
        body_obj['blocks'] = blocks
    req = urllib.request.Request(
        'https://slack.com/api/chat.postMessage',
        data=json.dumps(body_obj).encode('utf-8'),
        headers={
            'Content-Type': 'application/json; charset=utf-8',
            'Authorization': f'Bearer {bot_token}',
        },
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode('utf-8'))
        if not body.get('ok'):
            raise RuntimeError(f"Slack API error: {body.get('error', 'unknown')}")
        return resp.status, body.get('ts')


def main():
    load_dotenv()
    default_heap = float(os.environ.get('QA_HEAP_THRESHOLD_MB', '50') or 50)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', default=str(DEFAULT_HISTORY), help='Path to run_history.jsonl')
    parser.add_argument('--heap-threshold-mb', type=float, default=default_heap, help='Alert when JS Heap delta exceeds this MB threshold')
    parser.add_argument('--webhook-url', default=os.environ.get('QA_ALERT_WEBHOOK_URL', ''), help='Slack/Teams/Generic webhook URL')
    parser.add_argument('--bot-token', default=os.environ.get('SLACK_BOT_TOKEN', ''), help='Optional Slack Bot Token (xoxb-...)')
    parser.add_argument('--channel-id', default=os.environ.get('SLACK_CHANNEL_ID', ''), help='Optional Slack Channel ID when using --bot-token')
    parser.add_argument('--report-url', default='', help='Optional link to uploaded showcase_report.html')
    parser.add_argument('--always', action='store_true', help='Send full multi-game summary even when 0 alerts exist')
    parser.add_argument('--games', default='', help='Optional comma-separated game IDs to include in report/alerts (defaults to all active games)')
    parser.add_argument('--dry-run', action='store_true', help='Print payload JSON without sending HTTP request')
    parser.add_argument('--fail-on-alert', action='store_true', help='Exit with code 1 when alerts are present')
    args = parser.parse_args()

    games_filter = _normalize_games_filter(args.games)
    alerts = evaluate_alerts(args.history, heap_threshold_mb=args.heap_threshold_mb, games=games_filter)
    if args.always:
        payload = build_summary_payload(args.history, heap_threshold_mb=args.heap_threshold_mb, report_url=args.report_url or None, games=games_filter)
    else:
        if not alerts:
            print('QA Alert Check: 0 alerts (all monitored games healthy).')
            return 0
        payload = build_webhook_payload(alerts, report_url=args.report_url or None)

    if args.dry_run or (not args.webhook_url and not (args.bot_token and args.channel_id)):
        if args.dry_run:
            atts = collect_failure_attachments(games=games_filter)
            payload['thread_attachments_preview'] = [{'file': str(p), 'title': t} for p, t in atts['thread_files']]
            payload['main_attachments_preview'] = [{'file': str(p), 'title': t} for p, t in atts['main_files']]
        print(json.dumps(payload, indent=2))
    elif args.bot_token and args.channel_id:
        status, parent_ts = send_slack_bot_message(args.bot_token, args.channel_id, payload['text'], blocks=payload.get('blocks'))
        atts = collect_failure_attachments(games=games_filter)
        uploaded_thread = 0
        for fpath, title in atts['thread_files']:
            try:
                upload_slack_file(args.bot_token, args.channel_id, fpath, title=title, thread_ts=parent_ts)
                uploaded_thread += 1
            except Exception as err:
                print(f'WARNING: Failed to upload {fpath.name} to thread: {err}')
        uploaded_main = 0
        base_url = os.environ.get('QA_REPORT_BASE_URL', '').strip() or None
        for fpath, title in atts['main_files']:
            try:
                if fpath.name == 'showcase_report.html':
                    portable_html = build_portable_showcase_html(fpath, base_url=base_url)
                    if portable_html is not None:
                        with tempfile.TemporaryDirectory() as tmp:
                            tmp_html = Path(tmp) / 'showcase_report.html'
                            tmp_html.write_text(portable_html, encoding='utf-8')
                            upload_slack_file(args.bot_token, args.channel_id, tmp_html, title=title)
                            uploaded_main += 1
                            continue
                upload_slack_file(args.bot_token, args.channel_id, fpath, title=title)
                uploaded_main += 1
            except Exception as err:
                print(f'WARNING: Failed to upload {fpath.name}: {err}')
        print(
            f'QA Alert Slack bot message dispatched (HTTP {status}, '
            f'thread_files={uploaded_thread}/{len(atts["thread_files"])}, main_files={uploaded_main}/{len(atts["main_files"])}).'
        )
    else:
        status = send_webhook(args.webhook_url, payload)
        print(f'QA Alert webhook dispatched (HTTP {status}).')

    return 1 if args.fail_on_alert else 0


if __name__ == '__main__':
    sys.exit(main())
