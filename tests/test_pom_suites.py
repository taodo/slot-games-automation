"""Unit tests for the Page Object Model (POM) pages/ and suites/ structure."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

from pages import SlotGamePage
from suites import SUITE_CATALOG, autoplay_suite, bet_suite, gameplay_suite, recovery_suite, ui_visual_suite


class TestPOMStructure(unittest.TestCase):
    def test_suite_catalog_exports_all_callable_test_functions(self):
        expected_groups = {'gameplay', 'bet', 'autoplay', 'ui_visual', 'recovery'}
        self.assertEqual(set(SUITE_CATALOG.keys()), expected_groups)
        for group_name, meta in SUITE_CATALOG.items():
            mod = meta['module']
            self.assertTrue(meta['tests'], f'Suite group {group_name} has no tests registered')
            for fn_name in meta['tests']:
                fn = getattr(mod, fn_name, None)
                self.assertTrue(callable(fn), f'{mod.__name__}.{fn_name} must be callable')

    def test_slot_game_page_delegates_to_pom_suites(self):
        page_obj = SlotGamePage.__new__(SlotGamePage)

        with patch.object(gameplay_suite, 'test_slam_stop', return_value='slam-ok') as m_slam:
            self.assertEqual(page_obj.run_slam_stop_test(), 'slam-ok')
            m_slam.assert_called_once_with(page_obj)

        with patch.object(bet_suite, 'test_bet_adjustments', return_value='bet-ok') as m_bet:
            self.assertEqual(page_obj.run_bet_adjustment_suite(), 'bet-ok')
            m_bet.assert_called_once_with(page_obj)

        with patch.object(autoplay_suite, 'test_autoplay_lifecycle', return_value='auto-ok') as m_auto:
            self.assertEqual(page_obj.run_autospin_suite(), 'auto-ok')
            m_auto.assert_called_once_with(page_obj)

        with patch.object(ui_visual_suite, 'test_viewport_responsiveness', return_value='vp-ok') as m_vp:
            self.assertEqual(page_obj.run_viewport_audit(), 'vp-ok')
            m_vp.assert_called_once_with(page_obj)

        with patch.object(recovery_suite, 'test_reload_recovery', return_value='rec-ok') as m_rec:
            self.assertEqual(page_obj.run_reload_recovery_test(), 'rec-ok')
            m_rec.assert_called_once_with(page_obj)

    def test_autoplay_idle_watchdog_triggers_ai_recovery_on_popup(self):
        class _FakeGamePage:
            def __init__(self):
                self.recovered_tags = []
                self.spins = [{'tid': '1'}]

            def spin_requests_since(self, _idx):
                return [({'status': 200}, {}, b) for b in self.spins]

            def _count_logical_spins(self, bodies):
                return len(bodies)

            def _free_spins_left(self, _body):
                return 0

            def recover_from_blocking_screen(self, tag):
                self.recovered_tags.append(tag)
                # Simulate AI clicking CONTINUE on bonus popup -> 2 more spins arrive
                self.spins.extend([{'tid': '2'}, {'tid': '3'}])
                return True

            def next_frame(self, _frames=30):
                import time
                time.sleep(0.02)

        fake = _FakeGamePage()
        count, bonus_interrupted = autoplay_suite._wait_autoplay_spins_with_watchdog(
            fake, start_idx=0, target_spins=3, timeout_s=1.0, idle_trigger_s=0.05, max_interventions=2, tag='test-auto'
        )
        self.assertEqual(count, 3)
        self.assertTrue(bonus_interrupted)
        self.assertEqual(fake.recovered_tags, ['test-auto-idle-1'])

    def test_generic_false_positive_guards_bonus_credit_demo_ids_and_fin_decoupling(self):
        from decimal import Decimal
        from slot_validation import reconcile_round, run_financial_assertions

        # 1. Deferred bonus payout (bet=0, win=0, balance +105) must NOT trigger FIN-002/009/010/011 cascade
        rounds = [
            {
                'scenario': 'normal-spin-1', 'round_id': 'id-001', 'tx_id': 'id-001', 'currency': 'USD',
                'bet_requested': Decimal('1.00'), 'bet_deducted': Decimal('1.00'), 'win_credited': Decimal('0.00'),
                'balance_before': Decimal('2000.00'), 'balance_after': Decimal('1999.00'),
                'demo_constant_ids_allowed': True, 'requests': [{'operation': 'spin_init'}],
            },
            {
                'scenario': 'bonus-hunt-7', 'round_id': 'id-021', 'tx_id': 'id-021', 'currency': 'USD',
                'bet_requested': Decimal('0.00'), 'bet_deducted': Decimal('0.00'), 'win_credited': Decimal('0.00'),
                'balance_before': Decimal('1999.00'), 'balance_after': Decimal('2104.00'),
                'demo_constant_ids_allowed': True, 'requests': [{'operation': 'spin_init'}],
            },
            {
                'scenario': 'rapid-double-click', 'round_id': 'id-001', 'tx_id': 'id-001', 'currency': 'USD',
                'bet_requested': Decimal('1.00'), 'bet_deducted': Decimal('1.00'), 'win_credited': Decimal('0.00'),
                'balance_before': Decimal('2104.00'), 'balance_after': Decimal('2103.00'),
                'demo_constant_ids_allowed': True, 'requests': [{'operation': 'spin_init'}],
            },
            {
                'scenario': 'rapid-double-click', 'round_id': 'id-001', 'tx_id': 'id-001', 'currency': 'USD',
                'bet_requested': Decimal('0.00'), 'bet_deducted': Decimal('0.00'), 'win_credited': Decimal('0.00'),
                'balance_before': Decimal('2103.00'), 'balance_after': Decimal('2103.00'),
                'demo_constant_ids_allowed': True, 'requests': [{'operation': 'spin_init'}],
            },
        ]
        self.assertEqual(reconcile_round(rounds[1])['status'], 'BONUS_CREDIT')
        fin = run_financial_assertions(rounds)
        self.assertEqual(fin['FIN-002']['status'], 'PASS')
        self.assertEqual(fin['FIN-006']['status'], 'NOT_OBSERVED')
        self.assertEqual(fin['FIN-009']['status'], 'PASS')
        self.assertEqual(fin['FIN-010']['status'], 'PASS')
        self.assertEqual(fin['FIN-011']['status'], 'PASS')
        self.assertEqual(fin['FIN-012']['status'], 'PASS')

        # 2. Genuine over-deduction MUST fail FIN-002 + FIN-010 (and NOT falsely fail FIN-011)
        bad_deduct = [{
            'scenario': 'normal-spin-1', 'round_id': 'r-1', 'tx_id': 't-1', 'currency': 'USD',
            'bet_requested': Decimal('1.00'), 'bet_deducted': Decimal('1.00'), 'win_credited': Decimal('0.00'),
            'balance_before': Decimal('100.00'), 'balance_after': Decimal('98.00'),
            'requests': [{'operation': 'spin_init'}],
        }]
        fin_bad = run_financial_assertions(bad_deduct)
        self.assertEqual(fin_bad['FIN-002']['status'], 'FAIL')
        self.assertEqual(fin_bad['FIN-010']['status'], 'FAIL')
        self.assertEqual(fin_bad['FIN-011']['status'], 'PASS')

    def test_open_demo_restore_win_and_non_financial_echo_round_id_filtered(self):
        from slot_validation import normalize_rounds, run_financial_assertions

        rival_profile = {
            'name': 'demo-rival',
            'endpoints': {'spin': '/rival/engine/Slots/SlotsService.php'},
            'protocol': {
                'provider': 'rival-powered',
                'field_map': {
                    'round_id': 'tid', 'balance_after': 'balance', 'total_bet': 'actionCost', 'total_win': 'win',
                },
            },
        }
        rows = [
            # open-demo restores an old session win=10 with bet=0 -> must be skipped, not counted as a live spin
            {'kind': 'http', 'method': 'POST', 'url': 'https://example.com/rival/engine/Slots/SlotsService.php', 'status': 200,
             'scenario': 'open-demo', 'response': {'tid': 'id-001', 'actionCost': 0, 'win': 10, 'balance': 2000.0}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://example.com/rival/engine/Slots/SlotsService.php', 'status': 200,
             'scenario': 'normal-spin-1', 'response': {'tid': 'id-001', 'actionCost': 1.0, 'win': 0, 'balance': 1999.0}},
        ]
        opening, rounds = normalize_rounds(rows, rival_profile)
        self.assertEqual(len(rounds), 1)
        self.assertEqual(rounds[0]['scenario'], 'normal-spin-1')

        # Gaming1-style WS bet-button echo repeating existing round_id without monetary values must not fail FIN-006/010/011
        g1_profile = {
            'name': 'demo-g1',
            'protocol': {
                'transport': 'websocket',
                'operations': [{'operation': 'spin_init', 'transport': 'websocket', 'response_has_key': 'MasterGameResponse.RoundId'}],
                'field_map': {'round_id': 'MasterGameResponse.RoundId'},
            },
        }
        ws_rows = [
            {'kind': 'websocket_frame', 'direction': 'framereceived', 'url': 'wss://host/socket.io/1/websocket/abc',
             'scenario': 'normal-spin-1', 'response': {'MasterGameResponse': {'RoundId': 'r-100'}}},
            {'kind': 'websocket_frame', 'direction': 'framereceived', 'url': 'wss://host/socket.io/1/websocket/abc',
             'scenario': 'bet-max-ceiling', 'response': {'MasterGameResponse': {'RoundId': 'r-100'}}},
        ]
        _, g1_rounds = normalize_rounds(ws_rows, g1_profile)
        self.assertEqual(len(g1_rounds), 1)
        g1_fin = run_financial_assertions(g1_rounds)
        self.assertEqual(g1_fin['FIN-006']['status'], 'PASS')

    def test_video_clip_deduplication_merges_overlapping_fin_timestamps(self):
        import tempfile
        import run_auto_demo as rad

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'run'
            dest.mkdir()
            vdir = dest / '_video_tmp'
            vdir.mkdir()
            raw = vdir / 'game.webm'
            raw.write_bytes(b'x' * 60_000)

            (dest / 'traffic.jsonl').write_text(
                json.dumps({'timestamp': '2026-12-17T05:00:02+00:00', 'scenario': 'normal-spin-1'}) + '\n',
                encoding='utf-8',
            )
            (dest / 'normalized_analysis.json').write_text(json.dumps({
                'normalized_rounds': [{
                    'scenario_id': 'normal-spin-1',
                    'reconciliation': {'status': 'FAIL'},
                }],
                'financial_assertions': {
                    'FIN-003': {'status': 'FAIL', 'detail': 'bad win math'},
                    'FIN-009': {'status': 'FAIL', 'detail': 'session mismatch'},
                    'FIN-010': {'status': 'FAIL', 'detail': 'over-deduction'},
                },
            }), encoding='utf-8')
            summary = {
                'video_start_iso': '2026-12-17T05:00:00+00:00',
                'video_duration_wall_s': 60.0,
                'scenarios': [],
                'tests': [{'scenario': 'normal-spin-1', 'video_offset_s': 2.0, 'status': 'pass'}],
                'financial_assertions': {
                    'FIN-003': {'status': 'FAIL', 'detail': 'bad win math'},
                    'FIN-009': {'status': 'FAIL', 'detail': 'session mismatch'},
                    'FIN-010': {'status': 'FAIL', 'detail': 'over-deduction'},
                },
            }

            def _fake_run(cmd, **_kw):
                out_p = Path(cmd[-1])
                out_p.write_bytes(b'webm' * 5000)
                return type('R', (), {'returncode': 0})()

            with patch.object(rad, '_find_ffmpeg_binary', return_value='ffmpeg'), \
                 patch.object(rad, '_probe_video_duration_s', return_value=60.0), \
                 patch.object(rad.subprocess, 'run', side_effect=_fake_run) as m_sub:
                rad._finalize_run_video(dest, summary, vdir, mode='on-fail')

            # All 3 FIN checks point to ~2.0s -> must produce ONE merged clip, not 3 identical videos
            self.assertEqual(m_sub.call_count, 1)
            self.assertEqual(len(summary['video_clips']), 1)
            self.assertEqual(summary['video_clips'][0]['id'], 'FIN-003 + FIN-009 + FIN-010')
            self.assertIn('FIN-003 + FIN-009 + FIN-010', summary['video_clips'][0]['caption'])

    def test_hermes_persists_ai_bonus_actions_for_deterministic_ci_replay(self):
        import tempfile
        import run_auto_demo as rad
        from hermes_harness import learn_from_run

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            rdir = tpath / 'run1'
            rdir.mkdir()
            prof_p = tpath / 'demo-bonus.json'
            kb_p = tpath / 'kb.json'
            prof_p.write_text(json.dumps({'name': 'demo-bonus', 'coords': {}}), encoding='utf-8')
            (rdir / 'summary.json').write_text(json.dumps({
                'game': 'demo-bonus',
                'learned_bonus_actions': [
                    {'action_type': 'click', 'rx': 0.3, 'ry': 0.5, 'label': 'oil_rig'},
                    {'action_type': 'drag', 'rx': 0.8, 'ry': 0.3, 'to_rx': 0.8, 'to_ry': 0.7, 'label': 'lever'},
                ],
                'learned_fallback_clicks': [{'rx': 0.91, 'ry': 0.12, 'label': 'close_icon'}],
                'scenarios': [],
                'tests': [],
            }), encoding='utf-8')

            res = learn_from_run(rdir, game_id='demo-bonus', profile_path=prof_p, knowledge_path=kb_p, ai_client=None)
            updated = json.loads(prof_p.read_text(encoding='utf-8'))
            self.assertEqual(len(updated['coords']['bonus_actions']), 2)
            self.assertEqual(updated['coords']['bonus_actions'][1]['action_type'], 'drag')
            self.assertEqual(updated['coords']['fallback_clicks'][0]['label'], 'close_icon')

            # Deterministic runner (ai_client=None) must replay learned drag + click actions
            runner = rad.AutoDemoRunner.__new__(rad.AutoDemoRunner)
            runner.profile = updated
            runner.ai_client = None
            runner.game_box = {'x': 0, 'y': 0, 'width': 1000, 'height': 500}
            runner.destination = rdir
            runner.scenarios = []
            runner.summary = {'scenarios': []}
            runner.video_start_monotonic = 0.0
            moves, clicks = [], []

            class _FakeMouse:
                def move(self, x, y, **_kw): moves.append(('move', x, y))
                def down(self): moves.append(('down',))
                def up(self): moves.append(('up',))

            runner.page = type('P', (), {'mouse': _FakeMouse()})()
            runner.detect_game_frame = lambda: (None, None, runner.game_box)
            runner.click_coord = lambda x, y: clicks.append((x, y))
            runner.next_frame = lambda _n=60: None
            runner.screenshot = lambda name: (rdir / f'{name}.png').write_bytes(b'x')
            runner.wait_for_canvas_settled = lambda **_kw: True

            with patch.object(rad, 'find_ocr_button', side_effect=[None, {'x': 500, 'y': 400, 'text': 'CONTINUE', 'phrase': 'CONTINUE'}]):
                ok = runner.play_pick_bonus('ci-test')
            self.assertTrue(ok)
            self.assertEqual(clicks, [(300.0, 250.0), (500, 400)])
            self.assertIn(('move', 800.0, 150.0), moves)
            self.assertIn(('move', 800.0, 350.0), moves)


if __name__ == '__main__':
    unittest.main()
