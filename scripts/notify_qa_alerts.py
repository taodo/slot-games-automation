"""Evaluate latest QA run results and dispatch Slack/Teams/Webhook alerts on regressions or memory leaks."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HISTORY = ROOT / 'memory/run_history.jsonl'


def evaluate_alerts(history_path=None, heap_threshold_mb=50.0):
    """Scan latest run per game in run_history.jsonl and return alert objects for failures or heap spikes."""
    hpath = Path(history_path) if history_path else DEFAULT_HISTORY
    if not hpath.exists():
        return []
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
        if not g:
            continue
        if g in latest_by_game:
            prev_by_game[g] = latest_by_game[g]
        latest_by_game[g] = rec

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


def send_webhook(webhook_url, payload, timeout=10):
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', default=str(DEFAULT_HISTORY), help='Path to run_history.jsonl')
    parser.add_argument('--heap-threshold-mb', type=float, default=50.0, help='Alert when JS Heap delta exceeds this MB threshold')
    parser.add_argument('--webhook-url', default=os.environ.get('QA_ALERT_WEBHOOK_URL', ''), help='Slack/Teams/Generic webhook URL')
    parser.add_argument('--report-url', default='', help='Optional link to uploaded showcase_report.html')
    parser.add_argument('--dry-run', action='store_true', help='Print payload JSON without sending HTTP request')
    parser.add_argument('--fail-on-alert', action='store_true', help='Exit with code 1 when alerts are present')
    args = parser.parse_args()

    alerts = evaluate_alerts(args.history, heap_threshold_mb=args.heap_threshold_mb)
    if not alerts:
        print('QA Alert Check: 0 alerts (all monitored games healthy).')
        return 0

    payload = build_webhook_payload(alerts, report_url=args.report_url or None)
    if args.dry_run or not args.webhook_url:
        print(json.dumps(payload, indent=2))
    else:
        status = send_webhook(args.webhook_url, payload)
        print(f'QA Alert webhook dispatched (HTTP {status}) for {len(alerts)} game(s).')

    return 1 if args.fail_on_alert else 0


if __name__ == '__main__':
    sys.exit(main())
