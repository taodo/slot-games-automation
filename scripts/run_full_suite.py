"""Single-command full QA test suite: unit/math/OCR tests + live all-features run + Hermes + reports."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from ai_provider import resolve_ai_client
from hermes_harness import learn_from_run


def run_step(label, cmd, env=None):
    print(f'\n=== {label} ===')
    proc = subprocess.run(cmd, cwd=ROOT, env=env)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', default='fur-balls', help='Game ID from profiles/games_config.json (default: fur-balls).')
    parser.add_argument('--bonus-max-spins', type=int, default=50, help='Max spins for bonus hunt.')
    parser.add_argument('--runs', '--run', dest='runs', type=int, default=1, help='Number of consecutive live runs (e.g. --runs=10).')
    parser.add_argument('--headless', action='store_true', help='Run Chromium headless.')
    parser.add_argument('--skip-live', action='store_true', help='Run offline unit, math, OCR, Hermes, and report steps only.')
    parser.add_argument('--API-key', dest='api_key', type=str.upper, choices=['NO', 'YES'], default='NO',
                        help='Enable AI involvement (YES prompts or reads OPENAI_API_KEY/ANTHROPIC_API_KEY).')
    parser.add_argument('--ai-provider', choices=['auto', 'openai', 'anthropic'], default='auto',
                        help='AI provider when --API-key YES.')
    parser.add_argument('--ai-model', help='Optional explicit AI model ID.')
    args = parser.parse_args()

    ai_client = resolve_ai_client(args.api_key, provider_hint=args.ai_provider, model=args.ai_model)
    child_env = dict(os.environ)
    if ai_client:
        env_var = 'ANTHROPIC_API_KEY' if ai_client.provider == 'anthropic' else 'OPENAI_API_KEY'
        child_env[env_var] = ai_client.api_key

    run_step('1. Unit, Math, Financial & OCR Regression Tests', [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], env=child_env)

    if not args.skip_live:
        total_runs = max(1, args.runs)
        failures = 0
        for run_idx in range(1, total_runs + 1):
            live_cmd = [
                sys.executable,
                'scripts/run_auto_demo.py',
                '--game', args.game,
                '--suite', 'all',
                '--bonus-max-spins', str(args.bonus_max_spins),
                '--API-key', args.api_key,
                '--ai-provider', ai_client.provider if ai_client else args.ai_provider,
            ]
            if args.ai_model:
                live_cmd.extend(['--ai-model', args.ai_model])
            if args.headless:
                live_cmd.append('--headless')
            label = f'2. Live All-Features QA Suite ({args.game})' if total_runs == 1 else f'2.{run_idx}/{total_runs} Live All-Features QA Suite ({args.game})'
            if total_runs == 1:
                run_step(label, live_cmd, env=child_env)
            else:
                print(f'\n=== {label} ===')
                proc = subprocess.run(live_cmd, cwd=ROOT, env=child_env)
                if proc.returncode != 0:
                    failures += 1
                    print(f'WARNING: Run {run_idx}/{total_runs} exited with code {proc.returncode}; continuing...')
        if total_runs > 1:
            print(f'\nMulti-run summary: {total_runs - failures}/{total_runs} completed without error.')
    else:
        game_runs_dir = ROOT / 'evidence/network/auto-runs' / args.game
        if game_runs_dir.exists():
            runs = sorted(p for p in game_runs_dir.iterdir() if p.is_dir())
            if runs:
                latest_run = runs[-1]
                print(f'\n=== 2. Offline Hermes Learn & Improve ({latest_run.name}) ===')
                res = learn_from_run(latest_run, game_id=args.game, ai_client=ai_client)
                print(f"Hermes learned {len(res['learned_fields'])} fields -> {res['hermes_report']}")

    run_step('3. Showcase Report Generation', [sys.executable, 'scripts/generate_report.py'], env=child_env)
    print('\nAll suite steps completed.')


if __name__ == '__main__':
    main()
