"""Deterministic unit and evidence regression tests for the multi-game QA framework."""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from run_auto_demo import analyze_run_directory, load_profile
from slot_validation import (
    classify_operation,
    compare_payout,
    evaluate_payline_payout,
    evaluate_ways_payout,
    normalize_rounds,
    reconcile_round,
    run_financial_assertions,
)


SAMPLE_5X3_RULES = {
    'rows': 3,
    'cols': 5,
    'wild_symbol': 99,
    'wild_excludes': [88],
    'scatter_symbol': 88,
    'scatter_paytable': {3: 5, 4: 20, 5: 100},
    'paylines': [
        [1, 1, 1, 1, 1],  # Line 1: middle row
        [0, 0, 0, 0, 0],  # Line 2: top row
        [2, 2, 2, 2, 2],  # Line 3: bottom row
        [0, 1, 2, 1, 0],  # Line 4: V-shape
        [2, 1, 0, 1, 2],  # Line 5: inverted V
    ],
    'paytable': {
        1: {3: 5, 4: 15, 5: 50},
        2: {3: 10, 4: 30, 5: 100},
        99: {3: 25, 4: 100, 5: 500},
    },
    'precision': 2,
}


class TestDeterministicPayoutEvaluator(unittest.TestCase):
    def test_losing_matrix(self):
        matrix = [
            [1, 2, 3, 4, 5],
            [2, 3, 4, 5, 1],
            [3, 4, 5, 1, 2],
        ]
        res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        self.assertEqual(res['expected_winning_lines'], [])
        self.assertEqual(res['expected_total_payout'], '0.00')

    def test_single_winning_line_minimum_qualifying(self):
        matrix = [
            [3, 4, 5, 6, 7],
            [1, 1, 1, 4, 5],  # Line 1: 3x symbol 1 -> 0.10 * 5 = 0.50
            [4, 5, 6, 7, 3],
        ]
        res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        self.assertEqual(len(res['expected_winning_lines']), 1)
        self.assertEqual(res['expected_winning_lines'][0]['count'], 3)
        self.assertEqual(res['expected_total_payout'], '0.50')

    def test_multiple_winning_lines_and_full_length(self):
        matrix = [
            [2, 2, 2, 2, 2],  # Line 2: 5x symbol 2 -> 0.10 * 100 = 10.00
            [1, 1, 1, 1, 1],  # Line 1: 5x symbol 1 -> 0.10 * 50 = 5.00
            [3, 4, 5, 6, 7],
        ]
        res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        self.assertEqual(len(res['expected_winning_lines']), 2)
        self.assertEqual(res['expected_total_payout'], '15.00')

    def test_valid_wild_substitution(self):
        matrix = [
            [3, 4, 5, 6, 7],
            [1, 99, 1, 1, 4],  # Line 1: 1, WILD, 1, 1 -> 4x symbol 1 = 0.10 * 15 = 1.50
            [4, 5, 6, 7, 3],
        ]
        res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        self.assertEqual(res['expected_winning_lines'][0]['symbol'], 1)
        self.assertEqual(res['expected_winning_lines'][0]['count'], 4)
        self.assertEqual(res['expected_total_payout'], '1.50')

    def test_invalid_wild_substitution_for_excluded_scatter(self):
        matrix = [
            [3, 4, 5, 6, 7],
            [99, 88, 88, 4, 5],  # WILD on col 0 cannot substitute for Scatter 88
            [4, 5, 6, 7, 3],
        ]
        res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        self.assertEqual(res['expected_winning_lines'], [])
        self.assertEqual(res['expected_total_payout'], '0.00')

    def test_scatter_and_multiplier_and_bet_levels_and_rounding(self):
        rules = {**SAMPLE_5X3_RULES, 'line_multiplier': '1.5', 'total_multiplier': '2'}
        matrix = [
            [88, 4, 5, 6, 7],
            [1, 1, 1, 4, 88],  # Line 1: 3x sym 1 (bet_per_line=0.03 * 5 * 1.5 = 0.225)
            [4, 88, 6, 7, 3],  # 3 scatters anywhere -> total_bet=(0.03*5)=0.15 * 5 = 0.75
        ]
        # (0.225 + 0.75) * 2 = 1.95
        res = evaluate_payline_payout(matrix, Decimal('0.03'), rules)
        self.assertEqual(res['scatter_count'], 3)
        self.assertEqual(res['expected_total_payout'], '1.95')

    def test_intentionally_incorrect_payout_is_detected(self):
        matrix = [
            [3, 4, 5, 6, 7],
            [1, 1, 1, 4, 5],  # expected 0.50
            [4, 5, 6, 7, 3],
        ]
        eval_res = evaluate_payline_payout(matrix, Decimal('0.10'), SAMPLE_5X3_RULES)
        comp = compare_payout(eval_res, actual_payout='0.75')
        self.assertFalse(comp['matched'])
        self.assertEqual(comp['discrepancy'], '0.25')

    def test_ways_evaluator_sakura_neko(self):
        cells = [{'symbol': 99} for _ in range(36)]
        # Put symbol 2 (Cat) on reels 0, 1, 2 (1 way each -> 0.60)
        cells[0]['symbol'] = 2
        cells[6]['symbol'] = 2
        cells[12]['symbol'] = 2
        res = evaluate_ways_payout(cells, {2: (60, 80, 100, 200)}, wild_index=1, multiplier=2)
        self.assertEqual(res['expected_total_payout'], '1.20')


class TestProtocolAndFinancialIntegrity(unittest.TestCase):
    def setUp(self):
        self.pariplay_profile = load_profile(str(ROOT / 'profiles/fur-balls.json'), None)

    def test_strict_operation_classification_and_multi_request_settlement(self):
        profile = {
            'protocol': {
                'currency': 'USD',
                'precision': 2,
                'operations': [
                    {'operation': 'load_game', 'method': 'POST', 'path_suffix': '/client/loadgame'},
                    {'operation': 'spin_init', 'method': 'POST', 'path_suffix': '/client/PlaceBet'},
                    {'operation': 'settlement', 'method': 'POST', 'path_suffix': '/client/Settle'},
                ],
                'field_map': {
                    'round_id': 'Ticket.Id',
                    'tx_id': 'Balance.Id',
                    'balance_before': 'Balance.BalanceBefore',
                    'balance_after': 'Balance.BalanceAfter',
                    'total_bet': 'Balance.TotalBetAmount',
                    'total_win': 'Balance.TotalWinAmount',
                },
            }
        }
        rows = [
            {'kind': 'http', 'method': 'POST', 'url': 'https://api.example.com/analytics', 'status': 200, 'request': {}, 'response': {}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://api.example.com/client/loadgame', 'status': 200, 'request': {}, 'response': {'Status': {'Balance': 1000.00}}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://api.example.com/client/PlaceBet', 'status': 200, 'scenario': 'spin-1', 'request': {}, 'response': {'Ticket': {'Id': 101}, 'Balance': {'Id': 201, 'BalanceBefore': 1000.00, 'TotalBetAmount': 1.00, 'TotalWinAmount': 0.00, 'BalanceAfter': 999.00}}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://api.example.com/client/Settle', 'status': 200, 'scenario': 'spin-1', 'request': {}, 'response': {'Ticket': {'Id': 101}, 'Balance': {'Id': 201, 'TotalWinAmount': 2.50, 'BalanceAfter': 1001.50}}},
        ]
        self.assertEqual(classify_operation(rows[0], profile), 'analytics')
        _, rounds = normalize_rounds(rows, profile)
        self.assertEqual(len(rounds), 1)
        self.assertEqual(len(rounds[0]['requests']), 2)
        rec = reconcile_round(rounds[0])
        self.assertEqual(rec['status'], 'PASS')
        self.assertEqual(rec['expected_balance_after'], '1001.50')

    def test_financial_assertions_synthetic_session(self):
        rows = [
            {'kind': 'http', 'method': 'POST', 'url': 'https://rgstorgs.stage.pariplaygames.com/client/loadgame', 'status': 200, 'response': {'Status': {'Balance': 2000.00}}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://rgstorgs.stage.pariplaygames.com/client/PlaceBet', 'status': 200, 'scenario': 'normal-spin-1', 'response': {'Ticket': {'Id': 1, 'IsFreeRound': False, 'TotalBet': 0.50}, 'Balance': {'Id': 11, 'BalanceBefore': 1999.50, 'TotalBetAmount': 0.00, 'TotalWinAmount': 0.00, 'BalanceAfter': 1999.50}}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://rgstorgs.stage.pariplaygames.com/client/PlaceBet', 'status': 200, 'scenario': 'normal-spin-2', 'response': {'Ticket': {'Id': 2, 'IsFreeRound': False, 'TotalBet': 0.50}, 'Balance': {'Id': 12, 'BalanceBefore': 1999.00, 'TotalBetAmount': 0.00, 'TotalWinAmount': 1.25, 'BalanceAfter': 2000.25}}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://rgstorgs.stage.pariplaygames.com/client/PlaceBet', 'status': 200, 'scenario': 'rapid-double-click', 'response': {'Ticket': {'Id': 3, 'IsFreeRound': False, 'TotalBet': 0.50}, 'Balance': {'Id': 13, 'BalanceBefore': 1999.75, 'TotalBetAmount': 0.00, 'TotalWinAmount': 0.00, 'BalanceAfter': 1999.75}}},
        ]
        _, rounds = normalize_rounds(rows, self.pariplay_profile)
        assertions = run_financial_assertions(
            rounds,
            ui_observations={'ui_bet': '0.50', 'ui_balance_after': '1999.75', 'ui_win': '0.00'},
            expected_currency='USD',
        )
        for fid in ('FIN-001', 'FIN-002', 'FIN-003', 'FIN-004', 'FIN-005', 'FIN-006', 'FIN-007', 'FIN-008', 'FIN-009', 'FIN-010', 'FIN-011', 'FIN-012'):
            self.assertEqual(assertions[fid]['status'], 'PASS', msg=f'{fid} failed: {assertions[fid]}')

    def test_duplicate_payout_and_bad_balance_detected(self):
        rows = [
            {'kind': 'http', 'method': 'POST', 'url': 'https://rgstorgs.stage.pariplaygames.com/client/PlaceBet', 'status': 200, 'scenario': 'bad-spin', 'response': {'Ticket': {'Id': 10, 'IsFreeRound': False, 'TotalBet': 1.00}, 'Balance': {'Id': 20, 'BalanceBefore': 99.00, 'TotalBetAmount': 0.00, 'TotalWinAmount': 2.00, 'BalanceAfter': 103.00}}},
        ]
        _, rounds = normalize_rounds(rows, self.pariplay_profile)
        assertions = run_financial_assertions(rounds)
        self.assertEqual(assertions['FIN-003']['status'], 'FAIL')
        self.assertEqual(assertions['FIN-011']['status'], 'FAIL')


class TestCapturedLiveEvidenceRegression(unittest.TestCase):
    def test_fur_balls_captured_evidence_analysis(self):
        run_dir = ROOT / 'evidence/network/auto-runs/fur-balls/20261202T022322859503Z'
        if not run_dir.exists():
            self.skipTest('Captured Fur Balls baseline directory not present')
        profile = load_profile(str(ROOT / 'profiles/fur-balls.json'), None)
        analysis = analyze_run_directory(run_dir, profile)
        self.assertEqual(len(analysis['normalized_rounds']), 3)
        self.assertEqual(analysis['operation_counts'].get('load_game'), 1)
        self.assertEqual(analysis['operation_counts'].get('spin_init'), 3)
        # Because the capture predated Pariplay numeric field projection, reconciliation must report BLOCKED, not false PASS.
        self.assertEqual(analysis['financial_assertions']['FIN-002']['status'], 'BLOCKED')
        self.assertEqual(analysis['financial_assertions']['FIN-012']['status'], 'PASS')

    def test_sakura_neko_captured_evidence_reconciliation(self):
        captures = sorted((ROOT / 'evidence/network/passive-api').glob('traffic*.jsonl'))
        if not captures:
            self.skipTest('Sakura Neko passive captures not present')
        profile = load_profile(str(ROOT / 'profiles/sakura-neko.json'), None)
        rows = [json.loads(line) for line in captures[0].read_text(encoding='utf-8').splitlines() if line.strip()]
        _, rounds = normalize_rounds(rows, profile)
        self.assertGreater(len(rounds), 0)
        assertions = run_financial_assertions(rounds, expected_currency='fun')
        self.assertIn(assertions['FIN-002']['status'], ('PASS', 'NOT_OBSERVED'))
        self.assertEqual(assertions['FIN-003']['status'], 'PASS')
        self.assertEqual(assertions['FIN-009']['status'], 'PASS')
        self.assertEqual(assertions['FIN-012']['status'], 'PASS')

    def test_games_config_lookup_by_game_id(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'games_config.json'
            cfg.write_text(json.dumps({
                'default_game': 'slot-alpha',
                'games': {
                    'slot-alpha': {'name': 'Slot Alpha', 'provider': 'provider-a', 'url': 'https://example.invalid/alpha'},
                },
            }), encoding='utf-8')
            loaded = load_profile(None, None, game_id='slot-alpha', config_path=cfg)
            self.assertEqual(loaded['name'], 'slot-alpha')
            self.assertEqual(loaded['url'], 'https://example.invalid/alpha')
            default_loaded = load_profile(None, None, config_path=cfg)
            self.assertEqual(default_loaded['name'], 'slot-alpha')
            with self.assertRaises(KeyError):
                load_profile(None, None, game_id='non-existent-game', config_path=cfg)

    def test_fur_balls_ocr_hud_matches_api_in_latest_evidence(self):
        run_dir = ROOT / 'evidence/network/auto-runs/fur-balls/20261202T023904512328Z'
        if not run_dir.exists():
            self.skipTest('Fur Balls 20261202T023904512328Z run not present')
        profile = load_profile(None, None, game_id='fur-balls')
        analysis = analyze_run_directory(run_dir, profile)
        self.assertEqual(analysis['financial_assertions']['FIN-001']['status'], 'PASS')
        self.assertEqual(analysis['financial_assertions']['FIN-004']['status'], 'PASS')
        self.assertEqual(analysis['financial_assertions']['FIN-005']['status'], 'PASS')

    def test_ocr_button_finder_on_paytable_modal(self):
        from hud_ocr import find_ocr_button
        shot = ROOT / 'evidence/network/auto-runs/fur-balls/20261202T092501848035Z/rules-paytable.png'
        if not shot.exists():
            self.skipTest('Paytable screenshot not present')
        btn = find_ocr_button(shot, iframe_box={'x': 0, 'y': 51, 'width': 1905, 'height': 985})
        self.assertIsNotNone(btn)
        self.assertEqual(btn['phrase'], 'BACK TO GAME')
        self.assertTrue(800 < btn['x'] < 1050)
        self.assertTrue(840 < btn['y'] < 950)

    def test_ocr_button_finder_on_free_spins_bonus_modal(self):
        from hud_ocr import find_ocr_button
        shot = ROOT / 'evidence/network/auto-runs/fur-balls/20261202T110557822200Z/ocr-fallback-bonus-hunt-15.png'
        if not shot.exists():
            self.skipTest('Bonus modal screenshot not present')
        btn = find_ocr_button(shot, iframe_box={'x': 0, 'y': 51, 'width': 1905, 'height': 985})
        self.assertIsNotNone(btn)
        self.assertIn('START', btn['phrase'])
        self.assertTrue(850 < btn['x'] < 1050)
        self.assertTrue(700 < btn['y'] < 780)

    def test_ai_provider_resolution_and_hermes_learning(self):
        import os
        import tempfile
        from unittest.mock import patch
        from ai_provider import resolve_ai_client
        from hermes_harness import learn_from_run

        self.assertIsNone(resolve_ai_client('NO'))
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-key-openai'}, clear=False):
            client = resolve_ai_client('YES', provider_hint='openai', validate_key=False)
            self.assertEqual(client.provider, 'openai')
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'test-key-anthropic'}, clear=False):
            client = resolve_ai_client('YES', provider_hint='anthropic', validate_key=False)
            self.assertEqual(client.provider, 'anthropic')

        # Invalid key falls back cleanly to None
        with patch.dict(os.environ, {'OPENAI_API_KEY': 'bad-key'}, clear=False):
            with patch('ai_provider.AIProviderClient.validate', return_value=False):
                self.assertIsNone(resolve_ai_client('YES', provider_hint='openai', validate_key=True))

        # Per-terminal session cache reuse
        from ai_provider import _session_cache_path
        with tempfile.TemporaryDirectory() as cache_tmp:
            fake_cache = Path(cache_tmp) / 'session.json'
            fake_cache.write_text(json.dumps({'provider': 'anthropic', 'api_key': 'sk-ant-cached-123456'}), encoding='utf-8')
            with patch('ai_provider._session_cache_path', return_value=fake_cache), \
                 patch.dict(os.environ, {'OPENAI_API_KEY': '', 'ANTHROPIC_API_KEY': ''}, clear=False):
                reused = resolve_ai_client('YES', provider_hint='auto', validate_key=False)
                self.assertIsNotNone(reused)
                self.assertEqual(reused.provider, 'anthropic')

        crazy_dir = ROOT / 'evidence/network/auto-runs/crazy-faces/20261202T115025125965Z'
        if not crazy_dir.exists():
            self.skipTest('Crazy Faces run not present')

        class FakeAI:
            provider = 'openai'
            def vision_json(self, img_path, prompt):
                if 'paytable' in str(img_path).lower():
                    return {'wild': 'WILD', 'scatter': 'SCATTER', 'symbols': []}
                return {
                    'screen_type': 'intro_splash',
                    'coords': {'start': {'rx': 0.878, 'ry': 0.825}, 'spin': {'rx': 0.85, 'ry': 0.88}},
                    'hud_regions': {'balance': {'rx': 0.1, 'ry': 0.9, 'rw': 0.1, 'rh': 0.05}},
                }
            def text_json(self, prompt):
                return {'spin': '/spin'}

        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / 'crazy-faces.json'
            k_path = Path(tmp) / 'hermes_knowledge.json'
            res = learn_from_run(crazy_dir, game_id='crazy-faces', profile_path=p_path, ai_client=FakeAI(), knowledge_path=k_path)
            self.assertIn('iframe_host=demo.espressogames.com', res['learned_fields'])
            self.assertIn('ai.coords.start', res['learned_fields'])
            self.assertTrue((crazy_dir / 'hermes_report.md').exists())
            saved = json.loads(p_path.read_text(encoding='utf-8'))
            self.assertEqual(saved['coords']['start']['rx'], 0.878)

    def test_hermes_switches_to_gameplay_screenshot_and_websocket_classify(self):
        import tempfile
        from hermes_harness import learn_from_run
        crazy_ws_dir = ROOT / 'evidence/network/auto-runs/crazy-faces/20261202T152650140208Z'
        if not crazy_ws_dir.exists():
            self.skipTest('Crazy Faces WS run not present')

        class TwoStepFakeAI:
            provider = 'anthropic'
            usage = {'provider': 'anthropic', 'model': 'claude-haiku-5-5', 'calls': 2, 'input_tokens': 100, 'output_tokens': 50}
            def vision_json(self, img_path, prompt):
                if 'normal-spin-2-before' in str(img_path):
                    return {'screen_type': 'base_game', 'coords': {'spin': {'rx': 0.50, 'ry': 0.87}}, 'hud_regions': {}}
                return {'screen_type': 'intro_splash', 'coords': {'skip': {'rx': 0.886, 'ry': 0.864}}, 'hud_regions': {}}
            def text_json(self, prompt):
                return {}

        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / 'crazy-faces.json'
            k_path = Path(tmp) / 'hermes_knowledge.json'
            res = learn_from_run(crazy_ws_dir, game_id='crazy-faces', profile_path=p_path, ai_client=TwoStepFakeAI(), knowledge_path=k_path)
            self.assertIn('protocol.transport=websocket', res['learned_fields'])
            self.assertIn('ai.coords.spin', res['learned_fields'])

        ws_profile = {
            'protocol': {
                'operations': [{'operation': 'spin_init', 'transport': 'websocket', 'response_has_key': 'SpinResult'}],
                'field_map': {'balance_before': 'BalanceBefore', 'balance_after': 'BalanceAfter', 'total_bet': 'Bet', 'total_win': 'Win'},
            }
        }
        ws_row = {'kind': 'websocket_frame', 'direction': 'framereceived', 'scenario': 'spin-1', 'response': {'SpinResult': {}, 'BalanceBefore': 100, 'Bet': 1, 'Win': 2, 'BalanceAfter': 101}}
        self.assertEqual(classify_operation(ws_row, ws_profile), 'spin_init')
        _, rounds = normalize_rounds([ws_row], ws_profile)
        self.assertEqual(len(rounds), 1)
        self.assertEqual(reconcile_round(rounds[0])['status'], 'PASS')

    def test_decode_ws_payload_gaming1_and_socketio(self):
        from ai_provider import _extract_json
        from passive_network import _decode_ws_payload

        self.assertEqual(_extract_json('Here is the result:\n{"ok": true}\nThanks!'), {'ok': True})
        self.assertEqual(_decode_ws_payload('42["spin",{"bet":1}]'), ['spin', {'bet': 1}])
        req = '3:::AAAArAnNSHYAAAAAAAAAoDxHYW1lUmVxdWVzdD48SUQ+MTwvSUQ+PFN0YWdlSUQ+LTE8L1N0YWdlSUQ+PEV2ZW50VHlwZT5QUkVfSU5JVElBTElaRTwvRXZlbnRUeXBlPjxDb25uZWN0aW9uSUQ+ZGQ2MDVjZDktMjk2Ni00MmQ1LTk0ZDItMDc1MzUyNTAyZDk0PC9Db25uZWN0aW9uSUQ+PC9HYW1lUmVxdWVzdD4='
        dec_req = _decode_ws_payload(req)
        self.assertIsInstance(dec_req, dict)
        self.assertEqual(dec_req['GameRequest']['EventType'], 'PRE_INITIALIZE')

        import base64
        xml = b'<?xml version="1.0" encoding="utf-16"?><MasterGameResponse ID="1" ResponseType="StageUpdate"><Data GameData="&lt;MasterGameData&gt;&lt;PlayerCredits&gt;1000&lt;/PlayerCredits&gt;&lt;/MasterGameData&gt;" /></MasterGameResponse>'
        # Encode simple LZF literal stream without initial 0x17 byte (matching Gaming1 framing)
        lzf_stream = bytearray(xml[:24])
        rest = xml[24:]
        while rest:
            chunk, rest = rest[:32], rest[32:]
            lzf_stream.append(len(chunk) - 1)
            lzf_stream.extend(chunk)
        frame_bytes = b'\x00' * 17 + bytes(lzf_stream)
        dec_resp = _decode_ws_payload('3:::' + base64.b64encode(frame_bytes).decode('ascii'))
        self.assertIsInstance(dec_resp, dict)
        self.assertEqual(dec_resp['MasterGameResponse']['Data']['GameData']['MasterGameData']['PlayerCredits'], '1000')

    def test_flow_rules_load_append_and_hermes_auto_rule(self):
        import tempfile
        from hermes_harness import append_learned_flow_rule, learn_from_run, load_flow_rules_context

        ctx = load_flow_rules_context()
        self.assertIn('Slot Game QA Flow Rules', ctx)

        with tempfile.TemporaryDirectory() as tmp:
            rules_file = Path(tmp) / 'RULES.md'
            rules_file.write_text('# Rules\n\n## 6. Auto-Learned Rules (Hermes)\n', encoding='utf-8')
            self.assertTrue(append_learned_flow_rule('Click any glowing chest before START.', game_id='demo-slot', rules_path=rules_file))
            self.assertFalse(append_learned_flow_rule('Click any glowing chest before START.', game_id='demo-slot', rules_path=rules_file))
            # Rephrased duplicate should also be rejected by Jaccard/overlap check
            self.assertFalse(append_learned_flow_rule('Before pressing START, click a glowing chest item first.', game_id='demo-slot', rules_path=rules_file))
            self.assertIn('[demo-slot]', rules_file.read_text(encoding='utf-8'))

            # Nested websocket_frame path classification (e.g. Gaming1 MasterGameResponse)
            g1_profile = {
                'protocol': {
                    'transport': 'websocket',
                    'operations': [{'operation': 'spin_init', 'transport': 'websocket', 'response_has_key': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.RoundId'}],
                    'field_map': {
                        'round_id': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.RoundId',
                        'balance_before': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.InitialGameCredits.InnerList.SingleRetribution.Value',
                        'balance_after': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.CurrentGameCredits.InnerList.SingleRetribution.Value',
                        'total_bet': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.CurrentStake.InnerList.SingleRetribution.Value',
                        'total_win': 'MasterGameResponse.SubResponse.SlotGameResponse.Data.GameData.SlotGameData.CurrentRoundWinnings.InnerList.SingleRetribution.Value',
                    },
                }
            }
            g1_row = {
                'kind': 'websocket_frame',
                'direction': 'framereceived',
                'scenario': 'normal-spin-2',
                'response': {'MasterGameResponse': {'SubResponse': {'SlotGameResponse': {'Data': {'GameData': {'SlotGameData': {
                    'RoundId': 'r-1',
                    'InitialGameCredits': {'InnerList': {'SingleRetribution': {'Value': '5000.00'}}},
                    'CurrentStake': {'InnerList': {'SingleRetribution': {'Value': '1.00'}}},
                    'CurrentRoundWinnings': {'InnerList': {'SingleRetribution': {'Value': '0.50'}}},
                    'CurrentGameCredits': {'InnerList': {'SingleRetribution': {'Value': '4999.50'}}},
                }}}}}}},
            }
            self.assertEqual(classify_operation(g1_row, g1_profile), 'spin_init')
            _, g1_rounds = normalize_rounds([g1_row], g1_profile)
            self.assertEqual(len(g1_rounds), 1)
            self.assertEqual(reconcile_round(g1_rounds[0])['status'], 'PASS')

            crazy_ws_dir = ROOT / 'evidence/network/auto-runs/crazy-faces/20261202T152650140208Z'
            if crazy_ws_dir.exists():
                class RuleAI:
                    provider = 'anthropic'
                    usage = {'provider': 'anthropic', 'model': 'claude-haiku-5-5', 'calls': 1, 'input_tokens': 10, 'output_tokens': 10}
                    def vision_json(self, img_path, prompt):
                        return {'screen_type': 'base_game', 'coords': {}, 'hud_regions': {}}
                    def text_json(self, prompt):
                        if 'new_rule' in prompt:
                            return {'new_rule': 'Always dismiss Big Win banner before next spin.'}
                        return {}

                res = learn_from_run(
                    crazy_ws_dir,
                    game_id='demo-slot',
                    profile_path=Path(tmp) / 'demo-slot.json',
                    ai_client=RuleAI(),
                    knowledge_path=Path(tmp) / 'kb.json',
                    rules_path=rules_file,
                )
                self.assertTrue(any(f.startswith('flow_rule:') for f in res['learned_fields']))
                self.assertIn('Always dismiss Big Win banner before next spin.', rules_file.read_text(encoding='utf-8'))

    def test_bonus_hunt_budget_recovery_tests_and_perf_monitor(self):
        import tempfile
        from unittest.mock import MagicMock
        from run_auto_demo import AutoDemoRunner
        from slot_validation import summarize_performance, write_human_reports

        perf = summarize_performance(
            [
                {'label': 'run-start', 'dom_nodes': 100, 'used_js_heap_bytes': 10 * 1024 * 1024},
                {'label': 'run-end', 'dom_nodes': 125, 'used_js_heap_bytes': 12 * 1024 * 1024},
            ],
            [400.0, 600.0, 800.0],
        )
        self.assertEqual(perf['min_settle_ms'], 400.0)
        self.assertEqual(perf['avg_settle_ms'], 600.0)
        self.assertEqual(perf['max_settle_ms'], 800.0)
        self.assertEqual(perf['heap_delta_mb'], 2.0)
        self.assertEqual(perf['dom_delta'], 25)

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            summary = {'game': 'demo', 'url': 'https://example.com', 'status': 'completed', 'tests': [], 'scenarios': [], 'errors': [], 'performance': perf}
            analysis = {'capability_level': 'L1', 'opening_balance': None, 'normalized_rounds': [], 'financial_assertions': {}, 'math_validation': {'status': 'NOT_CONFIGURED', 'reason': 'test'}}
            md_path = write_human_reports(run_dir, summary, analysis)
            self.assertIn('## 6. Performance & Memory Monitor', md_path.read_text(encoding='utf-8'))
            self.assertIn('Performance &amp; Memory', (run_dir / 'report.html').read_text(encoding='utf-8'))

            # Verify bonus-hunt reserves 5 rounds and REC-001/NET-001/BOUNDARY-001 work with ai_client=None (--API-key NO)
            fake_page = MagicMock()
            fake_page.frames = []
            fake_page.evaluate.return_value = {'dom_nodes': 100, 'used_js_heap_bytes': 10485760, 'total_js_heap_bytes': 20971520}
            fake_page.context.new_cdp_session.side_effect = RuntimeError('no cdp in mock')
            profile = {'name': 'demo', 'url': 'https://example.com', 'iframe_host': 'example.com', 'coords': {'spin': {'rx': 0.5, 'ry': 0.5}}}
            runner = AutoDemoRunner(fake_page, run_dir, profile, discover=False, max_rounds=10, ai_client=None)
            runner.game_box = {'x': 0, 'y': 0, 'width': 1000, 'height': 600}
            runner.detect_game_frame = lambda: (None, 'example.com', runner.game_box)
            runner.wait_for_canvas_settled = lambda **kw: True
            runner.screenshot = lambda name: f'{name}.png'
            runner.recover_from_blocking_screen = lambda ctx: False
            runner.run_spin_test = lambda name, click_count=1: (setattr(runner, 'rounds_executed', runner.rounds_executed + 1) or [{'ok': True}])

            runner.run_bonus_hunt(max_spins=25, reserve_rounds=5)
            self.assertEqual(runner.rounds_executed, 5)
            runner.run_offline_reconnect_test()
            runner.run_slow_network_double_submit_test()
            runner.run_reload_recovery_test()
            ids = {sc['id']: sc['status'] for sc in runner.summary['scenarios']}
            self.assertEqual(ids.get('NET-001'), 'PASS')
            self.assertEqual(ids.get('BOUNDARY-001'), 'PASS')
            self.assertEqual(ids.get('REC-001'), 'PASS')

    def test_resolve_target_games_all_and_by_provider(self):
        import tempfile
        from run_full_suite import resolve_target_games

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'games_config.json'
            cfg.write_text(json.dumps({
                'default_game': 'slot-a',
                'games': {
                    'slot-a': {'provider': 'prov-x', 'url': 'https://example.invalid/a'},
                    'slot-b': {'provider': 'prov-y', 'url': 'https://example.invalid/b'},
                    'slot-c': {'provider': 'prov-z', 'url': 'https://example.invalid/c'},
                },
            }), encoding='utf-8')
            self.assertEqual(resolve_target_games(config_path=cfg), ['slot-a'])
            self.assertEqual(resolve_target_games(game='slot-b', config_path=cfg), ['slot-b'])
            self.assertEqual(resolve_target_games(all_games=True, config_path=cfg), ['slot-a', 'slot-b', 'slot-c'])
            self.assertEqual(resolve_target_games(game_provider='prov-z', config_path=cfg), ['slot-c'])
            self.assertEqual(resolve_target_games(game_provider='prov-x, prov-y', config_path=cfg), ['slot-a', 'slot-b'])
            with self.assertRaises(ValueError):
                resolve_target_games(game_provider='unknown-provider', config_path=cfg)

    def test_executive_dashboard_generation_and_missing_fields(self):
        import tempfile
        from generate_report import build_report, render_dashboard_html

        # Graceful N/A fallback on completely empty artifacts
        empty_html = render_dashboard_html({}, {})
        self.assertIn('QA &amp; Performance Dashboard', empty_html)
        self.assertIn('N/A', empty_html)
        self.assertNotIn('cdn.', empty_html.lower())

        # Full dashboard with FAIL, BLOCKED, PASS, and Performance leak warning
        summary = {
            'game': 'karak-forge',
            'url': 'https://www.gambl.com/games/gaming1/karak-forge',
            'status': 'completed',
            'scenarios': [
                {'id': 'UI-VIEWPORT-DESKTOP', 'mode': 'LIVE', 'status': 'PASS', 'detail': '1920x1080 overflow=False', 'evidence': 'viewport-desktop.png'},
                {'id': 'REC-001', 'mode': 'LIVE', 'status': 'FAIL', 'detail': 'Traceback: TimeoutError waiting for iframe'},
                {'id': 'NET-001', 'mode': 'LIVE', 'status': 'BLOCKED', 'detail': 'No spin coord available'},
            ],
            'tests': [],
            'errors': [],
            'performance': {
                'min_settle_ms': 420.0, 'avg_settle_ms': 1150.0, 'max_settle_ms': 2200.0, 'spin_count': 10,
                'start_heap_mb': 20.0, 'end_heap_mb': 72.5, 'heap_delta_mb': 52.5,
                'start_dom_nodes': 110, 'end_dom_nodes': 118, 'dom_delta': 8,
            },
        }
        analysis = {
            'capability_level': 'L2',
            'normalized_rounds': [],
            'financial_assertions': {
                'FIN-001': {'status': 'FAIL', 'detail': 'Expected 99.00, actual 98.00 discrepancy'},
                'FIN-002': {'status': 'PASS', 'detail': 'Zero duplicate payouts'},
            },
        }
        full_html = render_dashboard_html(summary, analysis)
        self.assertIn('Failed Checks (2)', full_html)
        self.assertIn('Blocked / Inconclusive Checks (1)', full_html)
        self.assertIn('Passed Checks (2)', full_html)
        self.assertIn('Details / Explanation', full_html)
        self.assertIn('Status / Threshold', full_html)
        self.assertIn('potential texture/animation memory leak', full_html)
        self.assertIn('<details class="case-details">', full_html)
        self.assertIn('View Details', full_html)

        with tempfile.TemporaryDirectory() as tmp:
            rdir = Path(tmp)
            (rdir / 'summary.json').write_text(json.dumps(summary), encoding='utf-8')
            (rdir / 'normalized_analysis.json').write_text(json.dumps(analysis), encoding='utf-8')
            ok, _ = build_report(run_dir=rdir)
            self.assertTrue(ok)
            self.assertTrue((rdir / 'report.html').exists())

    def test_multi_game_showcase_aggregation(self):
        from generate_report import _extract_dashboard_context, render_showcase_html

        g1_summary = {
            'game': 'gushers-gold',
            'provider': 'rival-powered',
            'scenarios': [{'id': 'SLOT-001', 'status': 'PASS', 'detail': 'ok'}],
            'performance': {'spin_settle_avg_ms': 1200, 'heap_delta_mb': 0.5},
        }
        g2_summary = {
            'game': 'cream-of-the-crop',
            'provider': 'rival-powered',
            'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'reload failed', 'evidence': 'rec.png'}],
            'performance': {'spin_settle_avg_ms': 1800, 'heap_delta_mb': 2.1},
        }
        entries = []
        for slug, sm in [('gushers-gold', g1_summary), ('cream-of-the-crop', g2_summary)]:
            prefix = f'../network/auto-runs/{slug}/run1/'
            entries.append({
                'game_slug': slug,
                'rel_report': f'{prefix}report.html',
                'ctx': _extract_dashboard_context(sm, {}, evidence_prefix=prefix),
            })
        html_out = render_showcase_html(entries, '2026-12-07T04:50:00Z', unit_passed=True, unit_returncode=0)
        self.assertIn('Multi-Game Slot QA &amp; Performance Showcase', html_out)
        self.assertIn('gushers-gold', html_out)
        self.assertIn('cream-of-the-crop', html_out)
        self.assertIn('../network/auto-runs/gushers-gold/run1/report.html', html_out)
        self.assertIn('../network/auto-runs/cream-of-the-crop/run1/rec.png', html_out)
        self.assertIn('btn-primary', html_out)
        self.assertIn('View Details', html_out)

    def test_rival_powered_round_normalization_and_fin_assertions(self):
        from slot_validation import normalize_rounds, run_financial_assertions

        profile = json.loads((ROOT / 'profiles/gushers-gold.json').read_text(encoding='utf-8'))
        rows = [
            {
                'kind': 'http',
                'method': 'POST',
                'url': 'https://www.casinocontroller.com/rival/engine/Session/SessionService.php',
                'status': 200,
                'scenario': 'open-demo',
                'response': {'balance': 1000.0, 'error': 0},
            },
            {
                'kind': 'http',
                'method': 'POST',
                'url': 'https://www.casinocontroller.com/rival/engine/Slots/SlotsService.php',
                'status': 200,
                'scenario': 'normal-spin-1',
                'response': {'tid': 101, 'balance': 998.0, 'actionCost': 2.0, 'win': 0.0, 'error': 0},
            },
            {
                'kind': 'http',
                'method': 'POST',
                'url': 'https://www.casinocontroller.com/rival/engine/Slots/SlotsService.php',
                'status': 200,
                'scenario': 'normal-spin-2',
                'response': {'tid': 102, 'balance': 1003.0, 'actionCost': 2.0, 'win': 7.0, 'error': 0},
            },
        ]
        opening, rounds = normalize_rounds(rows, profile)
        self.assertEqual(str(opening), '1000.0')
        self.assertEqual(len(rounds), 2)
        fin = run_financial_assertions(rounds)
        for fid in ('FIN-002', 'FIN-003', 'FIN-006', 'FIN-008', 'FIN-009', 'FIN-010', 'FIN-011'):
            self.assertEqual(fin[fid]['status'], 'PASS', f'{fid} failed: {fin[fid]}')

    def test_bet_extraction_and_balance_helpers(self):
        from decimal import Decimal
        from run_auto_demo import AutoDemoRunner

        dummy = AutoDemoRunner.__new__(AutoDemoRunner)
        dummy.profile = {'protocol': {'field_map': {}}}
        bodies = [{'tid': 1, 'balance': 997.5, 'actionCost': 2.5, 'win': 0.0}]
        self.assertEqual(dummy._extract_bet_from_spin(bodies), Decimal('2.5'))
        self.assertEqual(dummy._extract_balance_from_spin(bodies), Decimal('997.5'))
        self.assertEqual(dummy._extract_win_from_spin(bodies), Decimal('0.0'))
        self.assertEqual(dummy._count_logical_spins([{'tid': 101, 'win': 0}, {'tid': 101, 'win': 2.52}]), 1)
        self.assertEqual(dummy._count_logical_spins([{'tid': 101}, {'tid': 102}]), 2)

    def test_fail_only_video_cleanup_and_retention(self):
        import tempfile
        from run_auto_demo import _finalize_run_video

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            # Case 1: All PASS -> raw .webm & .har must be deleted automatically
            vdir1 = tpath / 'pass_run' / '_video_tmp'
            vdir1.mkdir(parents=True)
            (vdir1 / 'rec.webm').write_bytes(b'dummy-webm')
            har1 = tpath / 'pass_run' / '_har_tmp.har'
            har1.write_text('{"log": {}}', encoding='utf-8')
            pass_summary = {'status': 'completed', 'scenarios': [{'id': 'SLOT-001', 'status': 'PASS'}], 'tests': [], 'financial_assertions': {}}
            _finalize_run_video(tpath / 'pass_run', pass_summary, vdir1, mode='on-fail', har_path=har1)
            self.assertFalse(vdir1.exists())
            self.assertFalse(har1.exists())
            self.assertFalse((tpath / 'pass_run' / 'failure_recording.webm').exists())

            # Case 2: Has FAIL -> video & HAR retained when no clip trimmed
            vdir2 = tpath / 'fail_run' / '_video_tmp'
            vdir2.mkdir(parents=True)
            (vdir2 / 'rec.webm').write_bytes(b'dummy-fail-webm')
            har2 = tpath / 'fail_run' / '_har_tmp.har'
            har2.write_text('{"log": {"entries": []}}', encoding='utf-8')
            fail_summary = {'status': 'completed', 'scenarios': [], 'tests': [], 'financial_assertions': {'FIN-002': {'status': 'FAIL'}}}
            _finalize_run_video(tpath / 'fail_run', fail_summary, vdir2, mode='on-fail', har_path=har2)
            self.assertTrue((tpath / 'fail_run' / 'failure_recording.webm').exists())
            self.assertTrue((tpath / 'fail_run' / 'failure_network.har').exists())
            self.assertEqual(fail_summary.get('video_file'), 'failure_recording.webm')
            self.assertEqual(fail_summary.get('har_file'), 'failure_network.har')

    def test_rival_two_phase_same_tid_settlement_merges_cleanly(self):
        from slot_validation import normalize_rounds, run_financial_assertions

        profile = json.loads((ROOT / 'profiles/gushers-gold.json').read_text(encoding='utf-8'))
        rows = [
            {'kind': 'http', 'method': 'POST', 'url': 'https://www.casinocontroller.com/rival/engine/Session/SessionService.php', 'status': 200, 'response': {'balance': 1998.0}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://www.casinocontroller.com/rival/engine/Slots/SlotsService.php', 'status': 200, 'response': {'tid': 501, 'balance': 1997.0, 'actionCost': 1.0, 'win': 0.0}},
            {'kind': 'http', 'method': 'POST', 'url': 'https://www.casinocontroller.com/rival/engine/Slots/SlotsService.php', 'status': 200, 'response': {'tid': 501, 'balance': 1999.52, 'actionCost': 1.0, 'win': 2.52}},
        ]
        opening, rounds = normalize_rounds(rows, profile)
        self.assertEqual(len(rounds), 1)
        fin = run_financial_assertions(rounds)
        self.assertEqual(fin['FIN-003']['status'], 'PASS')
        self.assertEqual(fin['FIN-010']['status'], 'PASS')
        self.assertEqual(fin['FIN-011']['status'], 'PASS')


if __name__ == '__main__':
    unittest.main()
