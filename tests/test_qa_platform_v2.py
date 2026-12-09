import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from generate_report import (
    _extract_dashboard_context,
    append_run_history,
    compute_flakiness_and_trends,
    render_showcase_html,
)
from notify_qa_alerts import build_webhook_payload, evaluate_alerts
from persona_planner import ActionTraceRecorder, build_plan_from_action_trace
from run_auto_demo import apply_provider_template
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
        # Explicit game override preserved
        self.assertEqual(merged['endpoints']['spin'], '/custom/Spin.php')
        # Inherited from profiles/providers/rival-powered.json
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
                # Static bottom HUD bar
                draw.rectangle([0, 250, 400, 300], fill=hud_color)
                # Dynamic center reel window
                draw.rectangle([80, 70, 320, 220], fill=reel_color)
                img.save(path)

            shot1 = tmp_p / 's1.png'
            shot2 = tmp_p / 's2.png'
            shot3 = tmp_p / 's3.png'
            _make_shot(shot1, reel_color=(200, 10, 10), hud_color=(10, 10, 10))
            _make_shot(shot2, reel_color=(10, 220, 40), hud_color=(10, 10, 10))  # only reels changed!
            _make_shot(shot3, reel_color=(200, 10, 10), hud_color=(250, 250, 250))  # HUD broken!

            r1 = compare_with_baseline('demo-slot', 'hud', shot1, baselines_root=b_root)
            self.assertEqual(r1['status'], 'BASELINE_SAVED')

            r2 = compare_with_baseline('demo-slot', 'hud', shot2, baselines_root=b_root)
            self.assertEqual(r2['status'], 'PASS')
            self.assertGreaterEqual(r2['similarity'], 0.99)

            diff_p = tmp_p / 'visual-diff-hud.png'
            r3 = compare_with_baseline('demo-slot', 'hud', shot3, baselines_root=b_root, diff_out_path=diff_p, similarity_threshold=0.95)
            self.assertEqual(r3['status'], 'FAIL')
            self.assertTrue(diff_p.exists())

    def test_run_history_flakiness_trends_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            hpath = Path(tmp) / 'run_history.jsonl'
            s1 = {'game': 'demo-slot', 'status': 'completed', 'scenarios': [{'id': 'BET-001', 'mode': 'LIVE', 'status': 'PASS', 'detail': 'ok'}], 'tests': [], 'performance': {'avg_settle_ms': 900, 'heap_delta_mb': 5.0}}
            s2 = {'game': 'demo-slot', 'status': 'completed', 'scenarios': [{'id': 'BET-001', 'mode': 'LIVE', 'status': 'FAIL', 'detail': 'bad'}], 'tests': [], 'performance': {'avg_settle_ms': 1100, 'heap_delta_mb': 65.5}}

            e1 = [{'game_slug': 'demo-slot', 'run_dir': Path(tmp) / 'run-1', 'ctx': _extract_dashboard_context(s1, {})}]
            e2 = [{'game_slug': 'demo-slot', 'run_dir': Path(tmp) / 'run-2', 'ctx': _extract_dashboard_context(s2, {})}]
            self.assertEqual(append_run_history(e1, history_path=hpath), 1)
            # Duplicate ignored
            self.assertEqual(append_run_history(e1, history_path=hpath), 0)
            self.assertEqual(append_run_history(e2, history_path=hpath), 1)

            trends = compute_flakiness_and_trends(history_path=hpath)
            self.assertEqual(trends['demo-slot']['runs_count'], 2)
            self.assertIn('BET-001', trends['demo-slot']['flaky_checks'])

            html = render_showcase_html(e2, '2026-12-09T10:00:00Z', unit_passed=True, trends=trends)
            self.assertIn('Historical Trends &amp; Flakiness Watch', html)
            self.assertIn('FLAKY', html)
            self.assertIn('<svg', html)

            alerts = evaluate_alerts(history_path=hpath, heap_threshold_mb=50.0)
            self.assertEqual(len(alerts), 1)
            self.assertTrue(alerts[0]['heap_alert'])
            self.assertEqual(alerts[0]['new_failed_ids'], ['BET-001'])
            payload = build_webhook_payload(alerts, report_url='https://ci.example/showcase_report.html')
            self.assertIn('MEMORY LEAK', payload['text'])
            self.assertIn('BET-001', payload['text'])


if __name__ == '__main__':
    unittest.main()
