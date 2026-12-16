import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from env_loader import load_dotenv
from generate_report import (
    _extract_dashboard_context,
    append_run_history,
    compute_flakiness_and_trends,
    render_showcase_html,
)
from notify_qa_alerts import (
    build_portable_showcase_html,
    build_summary_payload,
    build_webhook_payload,
    collect_failure_attachments,
    evaluate_alerts,
)
from persona_planner import ActionTraceRecorder, build_plan_from_action_trace
from run_auto_demo import AutoDemoRunner, apply_provider_template
from visual_regression import compare_with_baseline


class TestQAPlatformV2(unittest.TestCase):
    def test_provider_template_inheritance_preserves_game_overrides(self):
        minimal = {
            'name': 'new-rival-slot',
            'url': 'https://www.gambl.com/games/rival-powered/new-rival-slot',
            'provider': 'rival-powered',
            'endpoints': {'spin': '/custom/Spin.php'},
            'protocol': {},
        }
        merged = apply_provider_template(minimal)
        self.assertEqual(merged['endpoints']['spin'], '/custom/Spin.php')
        self.assertEqual(merged['endpoints']['load'], '/server/SessionService.php')
        self.assertEqual(merged['protocol']['field_map']['balance_after'], 'balance')
        self.assertIn('www.casinocontroller.com', merged['extra_api_hosts'])

    def test_deterministic_replay_plan_from_action_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp) / 'action_trace.json'
            rec = ActionTraceRecorder('chaotic', max_actions=10, max_vision_calls=3)
            rec.record_step('normal_spin', delay_ms=120, outcome='pass')
            rec.record_step('mid_spin_bet_change', delay_ms=50, outcome='fail')
            rec.record_step('nonexistent_action', delay_ms=10, outcome='pass')
            rec.save(tpath)

            plan = build_plan_from_action_trace(tpath)
            self.assertEqual(plan['planner_mode'], 'replay')
            self.assertEqual(plan['persona'], 'chaotic')
            self.assertEqual([s['action_type'] for s in plan['steps']], ['normal_spin', 'mid_spin_bet_change'])

    def test_visual_regression_masks_reels_and_catches_hud_regression(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            b_root = tmp_p / 'baselines'

            def _make_shot(path, reel_color, hud_color):
                img = Image.new('RGB', (400, 300), (20, 30, 50))
                draw = ImageDraw.Draw(img)
                draw.rectangle([0, 250, 400, 300], fill=hud_color)
                draw.rectangle([80, 70, 320, 220], fill=reel_color)
                img.save(path)

            shot1 = tmp_p / 's1.png'
            shot2 = tmp_p / 's2.png'
            shot3 = tmp_p / 's3.png'
            _make_shot(shot1, reel_color=(200, 10, 10), hud_color=(10, 10, 10))
            _make_shot(shot2, reel_color=(10, 220, 40), hud_color=(10, 10, 10))
            _make_shot(shot3, reel_color=(200, 10, 10), hud_color=(250, 250, 250))

            r1 = compare_with_baseline('demo-slot', 'hud', shot1, baselines_root=b_root)
            self.assertEqual(r1['status'], 'BASELINE_SAVED')

            r2 = compare_with_baseline('demo-slot', 'hud', shot2, baselines_root=b_root)
            self.assertEqual(r2['status'], 'PASS')
            self.assertGreaterEqual(r2['similarity'], 0.99)

            diff_p = tmp_p / 'visual-diff-hud.png'
            r3 = compare_with_baseline('demo-slot', 'hud', shot3, baselines_root=b_root, diff_out_path=diff_p, similarity_threshold=0.95)
            self.assertEqual(r3['status'], 'FAIL')
            self.assertTrue(diff_p.exists())

    def test_visual_regression_masks_clock_region(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            b_root = tmp_p / 'baselines'
            img1 = Image.new('RGB', (400, 300), (25, 35, 55))
            ImageDraw.Draw(img1).rectangle([0, 0, 40, 30], fill=(255, 255, 255))
            img2 = Image.new('RGB', (400, 300), (25, 35, 55))
            ImageDraw.Draw(img2).rectangle([0, 0, 40, 30], fill=(0, 0, 0))
            s1, s2 = tmp_p / 'c1.png', tmp_p / 'c2.png'
            img1.save(s1)
            img2.save(s2)
            compare_with_baseline('clock-slot', 'hud', s1, baselines_root=b_root)
            res = compare_with_baseline('clock-slot', 'hud', s2, baselines_root=b_root)
            self.assertEqual(res['status'], 'PASS')
            self.assertGreaterEqual(res['similarity'], 0.99)

    def test_run_history_flakiness_trends_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            hpath = Path(tmp) / 'run_history.jsonl'
            s1 = {'game': 'demo-slot', 'status': 'completed', 'scenarios': [{'id': 'BET-001', 'mode': 'LIVE', 'status': 'PASS', 'detail': 'ok'}], 'tests': [], 'performance': {'avg_settle_ms': 900, 'heap_delta_mb': 5.0}}
            s2 = {'game': 'demo-slot', 'status': 'completed', 'scenarios': [{'id': 'BET-001', 'mode': 'LIVE', 'status': 'FAIL', 'detail': 'bad'}], 'tests': [], 'performance': {'avg_settle_ms': 1100, 'heap_delta_mb': 65.5}}

            e1 = [{'game_slug': 'demo-slot', 'run_dir': Path(tmp) / 'run-1', 'ctx': _extract_dashboard_context(s1, {})}]
            e2 = [{'game_slug': 'demo-slot', 'run_dir': Path(tmp) / 'run-2', 'ctx': _extract_dashboard_context(s2, {})}]
            self.assertEqual(append_run_history(e1, history_path=hpath), 1)
            self.assertEqual(append_run_history(e1, history_path=hpath), 0)
            self.assertEqual(append_run_history(e2, history_path=hpath), 1)

            trends = compute_flakiness_and_trends(history_path=hpath)
            self.assertEqual(trends['demo-slot']['runs_count'], 2)
            self.assertIn('BET-001', trends['demo-slot']['flaky_checks'])
            self.assertTrue(any(d['id'] == 'BET-001' and 'Bet / Autoplay' in d['cause'] for d in trends['demo-slot']['flaky_details']))

            html = render_showcase_html(e2, '2026-12-09T10:00:00Z', unit_passed=True, trends=trends)
            self.assertIn('Historical Trends &amp; Flakiness Watch', html)
            self.assertIn('FLAKY', html)
            self.assertIn('class="flaky-btn"', html)
            self.assertIn('toggleFlakyDetails', html)
            self.assertIn('<svg', html)

            alerts = evaluate_alerts(history_path=hpath, heap_threshold_mb=50.0)
            self.assertEqual(len(alerts), 1)
            self.assertTrue(alerts[0]['heap_alert'])
            self.assertEqual(alerts[0]['new_failed_ids'], ['BET-001'])
            payload = build_webhook_payload(alerts, report_url='https://ci.example/showcase_report.html')
            self.assertIn('MEMORY LEAK', payload['text'])
            self.assertIn('BET-001', payload['text'])

            summary_payload = build_summary_payload(history_path=hpath, heap_threshold_mb=50.0)
            self.assertIn('Slot QA Summary', summary_payload['text'])
            self.assertIn('demo-slot', summary_payload['text'])

    def test_dotenv_loader_reads_slack_and_api_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / '.env'
            env_file.write_text(
                '# comment\n'
                'QA_ALERT_WEBHOOK_URL="https://hooks.slack.com/services/T/B/X"\n'
                'SLACK_CHANNEL_ID=C123456\n',
                encoding='utf-8',
            )
            os.environ.pop('QA_ALERT_WEBHOOK_URL', None)
            os.environ.pop('SLACK_CHANNEL_ID', None)
            loaded = load_dotenv(env_file)
            self.assertEqual(loaded['QA_ALERT_WEBHOOK_URL'], 'https://hooks.slack.com/services/T/B/X')
            self.assertEqual(os.environ.get('SLACK_CHANNEL_ID'), 'C123456')
            os.environ.pop('QA_ALERT_WEBHOOK_URL', None)
            os.environ.pop('SLACK_CHANNEL_ID', None)

    def test_collect_failure_attachments_finds_shots_and_showcase(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            ar_dir = tmp_p / 'auto-runs' / 'demo-slot' / 'run-1'
            ar_dir.mkdir(parents=True)
            (ar_dir / 'fail-shot.png').write_bytes(b'PNGDATA')
            (ar_dir / 'summary.json').write_text(json.dumps({
                'scenarios': [{'id': 'BET-001', 'status': 'FAIL', 'evidence': 'fail-shot.png'}],
                'tests': [],
            }), encoding='utf-8')
            rep_dir = tmp_p / 'reports'
            rep_dir.mkdir(parents=True)
            (rep_dir / 'showcase_report.html').write_text('<html></html>', encoding='utf-8')

            atts = collect_failure_attachments(auto_runs_dir=tmp_p / 'auto-runs', reports_dir=rep_dir)
            thread_names = [p.name for p, _ in atts['thread_files']]
            main_names = [p.name for p, _ in atts['main_files']]
            self.assertIn('fail-shot.png', thread_names)
            self.assertIn('showcase_report.html', main_names)

    def test_portable_showcase_html_inlines_images_and_fixes_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            shot_dir = tmp_p / 'evidence/network/auto-runs/demo/run1'
            shot_dir.mkdir(parents=True)
            (shot_dir / 'fail.png').write_bytes(b'FAKEPNG')
            (shot_dir / 'report.html').write_text('<html><body>Per-game report</body></html>', encoding='utf-8')
            (shot_dir / 'traffic.jsonl').write_text('{"kind":"http"}\n', encoding='utf-8')
            rep_dir = tmp_p / 'evidence/reports'
            rep_dir.mkdir(parents=True)
            html_in = rep_dir / 'showcase_report.html'
            html_in.write_text(
                '<html><body>'
                '<a href="../network/auto-runs/demo/run1/report.html">Open Report</a>'
                '<a href="../network/auto-runs/demo/run1/traffic.jsonl">traffic.jsonl</a>'
                '<a href="../network/auto-runs/demo/run1/fail.png" onclick="openLightbox(\'../network/auto-runs/demo/run1/fail.png\');return false;">'
                '<img src="../network/auto-runs/demo/run1/fail.png"></a>'
                '</body></html>',
                encoding='utf-8',
            )
            portable = build_portable_showcase_html(html_in, reports_dir=rep_dir)
            self.assertIn('data:image/png;base64,RkFLRVBORw==', portable)
            self.assertIn('window.__EMBEDDED_FILES__', portable)
            self.assertIn('openEmbeddedFile', portable)
            self.assertIn('Per-game report', portable)
            self.assertNotIn('href="../network/auto-runs/demo/run1/report.html"', portable)

    def test_clear_startup_modals_and_ws_negative_suite(self):
        class _FakeContext:
            def set_offline(self, _flag):
                pass

        class _FakeMouse:
            def __init__(self):
                self.clicks = []

            def click(self, x, y, click_count=1):
                self.clicks.append((round(x, 1), round(y, 1)))

        class _FakePage:
            def __init__(self):
                self.mouse = _FakeMouse()
                self.context = _FakeContext()
                self.frames = []
                self.ws_routes = 0

            def on(self, *_a, **_kw):
                pass

            def route_web_socket(self, _pat, _handler):
                self.ws_routes += 1

            def unroute_all(self, **_kw):
                pass

            def wait_for_timeout(self, _ms):
                pass

            def evaluate(self, *_a, **_kw):
                return None

            def screenshot(self, path=None, **_kw):
                if path:
                    Path(path).write_bytes(b'PNG')

        with tempfile.TemporaryDirectory() as tmp:
            page = _FakePage()
            profile = {
                'name': 'ws-slot',
                'url': 'https://example.invalid/ws-slot',
                'protocol': {'transport': 'websocket'},
                'startup_clicks': [{'rx': 0.4, 'ry': 0.6, 'label': 'sound_yes'}, {'rx': 0.5, 'ry': 0.9, 'label': 'skip'}],
                'coords': {'spin': {'rx': 0.5, 'ry': 0.9}},
            }
            runner = AutoDemoRunner(page, Path(tmp), profile, ai_client=None)
            runner.game_box = {'x': 0, 'y': 0, 'width': 1000, 'height': 1000}
            runner.detect_game_frame = lambda: (None, 'example.invalid', runner.game_box)
            runner.wait_for_canvas_settled = lambda **_kw: True
            runner.recover_from_blocking_screen = lambda _lbl: False
            runner.screenshot = lambda name: f'{name}.png'

            cnt = runner.clear_startup_modals('startup')
            self.assertEqual(cnt, 2)
            self.assertEqual(page.mouse.clicks[:2], [(400.0, 600.0), (500.0, 900.0)])

            runner.run_mocked_negative_suite()
            self.assertEqual(page.ws_routes, 2)
            sc_ids = {s['id']: s['status'] for s in runner.summary['scenarios']}
            self.assertEqual(sc_ids.get('NEG-005'), 'PASS', runner.summary['scenarios'])
            self.assertEqual(sc_ids.get('NEG-010'), 'PASS', runner.summary['scenarios'])

    def test_ai_provider_hard_call_budget_circuit_breaker(self):
        from ai_provider import AIProviderClient
        client = AIProviderClient('anthropic', 'sk-test', max_calls=2)
        client._record_usage({'usage': {'input_tokens': 100, 'output_tokens': 20}})
        client._record_usage({'usage': {'input_tokens': 150, 'output_tokens': 30}})
        self.assertEqual(client.usage['calls'], 2)
        self.assertFalse(client.usage['budget_exhausted'])
        with self.assertRaises(RuntimeError) as ctx:
            client._post('https://example.invalid', {}, {'messages': []})
        self.assertIn('budget exhausted', str(ctx.exception))
        self.assertTrue(client.usage['budget_exhausted'])

    def test_slack_summary_filters_strictly_by_games(self):
        from notify_qa_alerts import build_summary_payload, evaluate_alerts
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / 'run_history.jsonl'
            rows = [
                {'game': 'fur-balls', 'provider': 'pariplay', 'pass': 38, 'fail': 1, 'blocked': 2, 'failed_ids': ['FIN-004']},
                {'game': 'karak-forge', 'provider': 'gaming1', 'pass': 41, 'fail': 2, 'blocked': 15, 'failed_ids': ['AUTO-003']},
                {'game': 'crazy-faces', 'provider': 'espresso-games', 'pass': 31, 'fail': 0, 'blocked': 6, 'failed_ids': []},
            ]
            hist.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')

            p1 = build_summary_payload(hist, games=['fur-balls'])
            self.assertIn('1 game(s)', p1['text'])
            self.assertIn('fur-balls', p1['text'])
            self.assertNotIn('karak-forge', p1['text'])
            self.assertNotIn('crazy-faces', p1['text'])
            self.assertEqual(len(evaluate_alerts(hist, games=['fur-balls'])), 1)

            p2 = build_summary_payload(hist, games='fur-balls,crazy-faces')
            self.assertIn('2 game(s)', p2['text'])
            self.assertIn('fur-balls', p2['text'])
            self.assertIn('crazy-faces', p2['text'])
            self.assertNotIn('karak-forge', p2['text'])


if __name__ == '__main__':
    unittest.main()
