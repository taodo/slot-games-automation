"""Single-command full QA test suite: unit/math/OCR tests + live all-features run + Hermes + reports."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from ai_provider import resolve_ai_client
from env_loader import load_dotenv
from hermes_harness import learn_from_run


def resolve_target_games(game=None, all_games=False, game_provider=None, config_path=None):
    """Resolve list of game IDs from --all-games, --game-provider, or --game."""
    cfg_file = Path(config_path) if config_path else (ROOT / 'profiles/games_config.json')
    cfg = json.loads(cfg_file.read_text(encoding='utf-8')) if cfg_file.exists() else {}
    games = cfg.get('games') or {}
    if not all_games and not game_provider:
        if game:
            return [game]
        default_id = cfg.get('default_game') or next(iter(games), None)
        if not default_id:
            raise ValueError(f'No default_game or games registered in {cfg_file}')
        return [default_id]
    if all_games:
        if not games:
            raise ValueError(f'No games registered in {cfg_file}')
        return list(games.keys())
    wanted = {p.strip().lower() for p in str(game_provider).split(',') if p.strip()}
    matched = [gid for gid, meta in games.items() if str((meta or {}).get('provider', '')).strip().lower() in wanted]
    if not matched:
        available = sorted({str((meta or {}).get('provider', '')).strip() for meta in games.values() if (meta or {}).get('provider')})
        raise ValueError(f'No games found for provider "{game_provider}". Available providers: {available}')
    return matched


def run_step(label, cmd, env=None):
    print(f'\n=== {label} ===')
    proc = subprocess.run(cmd, cwd=ROOT, env=env)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', default=None, help='Game ID from profiles/games_config.json (defaults to default_game in games_config.json).')
    parser.add_argument('--all-games', action='store_true', help='Run all games registered in profiles/games_config.json.')
    parser.add_argument('--game-provider', help='Run all games in games_config.json matching provider(s) from games_config.json.')
    parser.add_argument('--game-config', help='Optional path to a custom games_config.json file.')
    parser.add_argument('--bonus-max-spins', type=int, default=20, help='Max spins for bonus hunt.')
    parser.add_argument('--runs', '--run', dest='runs', type=int, default=1, help='Number of consecutive live runs per game (e.g. --runs=10).')
    parser.add_argument('--threads', '--workers', dest='threads', type=int, default=1, help='Number of concurrent game worker processes (e.g. --threads 3).')
    parser.add_argument('--persona', choices=['standard', 'perfectionist', 'diligent', 'chaotic', 'all'], default='standard',
                        help='QA persona to execute (default: standard; "all" runs perfectionist, diligent, chaotic sequentially per game).')
    parser.add_argument('--headless', action='store_true', help='Run Chromium headless.')
    parser.add_argument('--skip-live', action='store_true', help='Run offline unit, math, OCR, Hermes, and report steps only.')
    parser.add_argument('--API-key', dest='api_key', type=str.upper, choices=['NO', 'YES'], default='NO',
                        help='Enable AI involvement (YES prompts or reads OPENAI_API_KEY/ANTHROPIC_API_KEY).')
    parser.add_argument('--ai-provider', choices=['auto', 'openai', 'anthropic'], default='auto',
                        help='AI provider when --API-key YES.')
    parser.add_argument('--ai-model', help='Optional explicit AI model ID.')
    args = parser.parse_args()

    try:
        target_games = resolve_target_games(
            game=args.game,
            all_games=args.all_games,
            game_provider=args.game_provider,
            config_path=args.game_config,
        )
    except ValueError as err:
        print(f'ERROR: {err}')
        raise SystemExit(2)

    print(f'Target games ({len(target_games)}): {", ".join(target_games)}')

    ai_client = resolve_ai_client(args.api_key, provider_hint=args.ai_provider, model=args.ai_model)
    child_env = dict(os.environ)
    if ai_client:
        env_var = 'ANTHROPIC_API_KEY' if ai_client.provider == 'anthropic' else 'OPENAI_API_KEY'
        child_env[env_var] = ai_client.api_key

    run_step('1. Unit, Math, Financial & OCR Regression Tests', [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], env=child_env)

    if not args.skip_live:
        total_runs = max(1, args.runs)
        threads = max(1, args.threads)
        batch_mode = len(target_games) > 1 or total_runs > 1
        failures = 0
        jobs = []
        total_jobs = len(target_games) * total_runs
        job_idx = 0
        for game_id in target_games:
            for run_idx in range(1, total_runs + 1):
                job_idx += 1
                live_cmd = [
                    sys.executable,
                    'scripts/run_auto_demo.py',
                    '--game', game_id,
                    '--suite', 'all',
                    '--persona', args.persona,
                    '--bonus-max-spins', str(args.bonus_max_spins),
                    '--API-key', args.api_key,
                    '--ai-provider', ai_client.provider if ai_client else args.ai_provider,
                ]
                if args.game_config:
                    live_cmd.extend(['--game-config', args.game_config])
                if args.ai_model:
                    live_cmd.extend(['--ai-model', args.ai_model])
                if args.persona == 'all' and threads > 1:
                    live_cmd.extend(['--threads', str(threads)])
                if args.headless:
                    live_cmd.append('--headless')
                label = f'2. Live All-Features QA Suite ({game_id})' if not batch_mode else f'2.{job_idx}/{total_jobs} Live All-Features QA Suite ({game_id}, run {run_idx}/{total_runs})'
                jobs.append((game_id, run_idx, label, live_cmd))

        per_game_timeout_s = 2700
        parallelize_games = threads > 1 and len(jobs) > 1 and args.persona != 'all'
        if parallelize_games:
            print(f'\n=== Running {len(jobs)} job(s) with {min(threads, len(jobs))} concurrent worker(s) ===')
            with ThreadPoolExecutor(max_workers=min(threads, len(jobs))) as pool:
                future_map = {
                    pool.submit(subprocess.run, cmd, cwd=ROOT, env=child_env, timeout=per_game_timeout_s): (gid, ridx, lbl)
                    for gid, ridx, lbl, cmd in jobs
                }
                for fut in as_completed(future_map):
                    gid, ridx, lbl = future_map[fut]
                    try:
                        proc = fut.result()
                        if proc.returncode != 0:
                            failures += 1
                            print(f'WARNING: {gid} run {ridx}/{total_runs} exited with code {proc.returncode}')
                        else:
                            print(f'DONE: {lbl}')
                    except subprocess.TimeoutExpired:
                        failures += 1
                        print(f'WARNING: {gid} run {ridx}/{total_runs} timed out after {per_game_timeout_s}s; continuing...')
        else:
            for gid, ridx, label, live_cmd in jobs:
                if not batch_mode:
                    run_step(label, live_cmd, env=child_env)
                else:
                    print(f'\n=== {label} (persona_threads={threads if args.persona == "all" else 1}) ===')
                    try:
                        proc = subprocess.run(live_cmd, cwd=ROOT, env=child_env, timeout=per_game_timeout_s)
                        if proc.returncode != 0:
                            failures += 1
                            print(f'WARNING: {gid} run {ridx}/{total_runs} exited with code {proc.returncode}; continuing...')
                    except subprocess.TimeoutExpired:
                        failures += 1
                        print(f'WARNING: {gid} run {ridx}/{total_runs} timed out after {per_game_timeout_s}s; continuing...')

        if batch_mode:
            print(f'\nBatch summary: {total_jobs - failures}/{total_jobs} runs completed without error across {len(target_games)} game(s).')
    else:
        for game_id in target_games:
            game_runs_dir = ROOT / 'evidence/network/auto-runs' / game_id
            if game_runs_dir.exists():
                runs = sorted(p for p in game_runs_dir.iterdir() if p.is_dir())
                if runs:
                    latest_run = runs[-1]
                    print(f'\n=== 2. Offline Hermes Learn & Improve ({game_id} / {latest_run.name}) ===')
                    res = learn_from_run(latest_run, game_id=game_id, ai_client=ai_client)
                    print(f"Hermes learned {len(res['learned_fields'])} fields -> {res['hermes_report']}")

    games_arg = ','.join(target_games)
    run_step('3. Showcase Report Generation', [sys.executable, 'scripts/generate_report.py', '--games', games_arg], env=child_env)
    if os.environ.get('QA_ALERT_WEBHOOK_URL') or (os.environ.get('SLACK_BOT_TOKEN') and os.environ.get('SLACK_CHANNEL_ID')):
        print('\n=== 4. Slack / Webhook QA Summary ===')
        subprocess.run([sys.executable, 'scripts/notify_qa_alerts.py', '--always', '--games', games_arg], cwd=ROOT, env=child_env)
    print('\nAll suite steps completed.')


if __name__ == '__main__':
    main()
