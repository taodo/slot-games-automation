"""Unit tests for Multi-Persona AI QA Agent (planner, action trace, Hermes synthesis, HTML report)."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from generate_report import render_dashboard_html, render_persona_comparison_html
from hermes_harness import append_learned_flow_rule, synthesize_cross_persona
from persona_planner import (
    ALLOWED_ACTION_TYPES,
    ActionTraceRecorder,
    build_persona_plan,
    list_persona_ids,
    load_persona_soul,
    load_personas_config,
)


class _MockAIClient:
    provider = 'anthropic'
    usage = {'calls': 1}

    def __init__(self, payload):
        self.payload = payload

    def text_json(self, prompt):
        return self.payload


class TestMultiPersonaAgent(unittest.TestCase):
    def test_deterministic_persona_plans_and_budgets(self):
        ids = list_persona_ids()
        self.assertEqual(ids, ['perfectionist', 'diligent', 'chaotic'])
        cfg = load_personas_config()
        profile = {'name': 'gushers-gold', 'coords': {'spin': {'rx': 0.9, 'ry': 0.5}}}

        for pid in ids:
            plan = build_persona_plan(pid, profile=profile, ai_client=None)
            self.assertEqual(plan['persona'], pid)
            self.assertEqual(plan['planner_mode'], 'deterministic')
            self.assertLessEqual(len(plan['steps']), plan['budget']['max_actions'])
            self.assertLessEqual(plan['budget']['max_vision_calls'], 5)
            self.assertTrue(all(s['action_type'] in ALLOWED_ACTION_TYPES for s in plan['steps']))
            self.assertEqual(plan['focus_area'], cfg[pid]['focus_area'])

    def test_ai_bounded_plan_filters_invalid_actions_and_enforces_cap(self):
        # Return 30 steps + 1 invalid action; planner must drop invalid and cap at max_actions (20)
        steps = [{'action_type': 'invalid_hack', 'params': {}, 'reason': 'bad'}]
        steps.extend({'action_type': 'normal_spin', 'params': {'scenario': f's-{i}'}, 'reason': f'r-{i}'} for i in range(30))
        ai = _MockAIClient({'steps': steps})

        plan = build_persona_plan('perfectionist', profile={'name': 'test-slot'}, flow_rules='Rule 1', ai_client=ai)
        self.assertEqual(plan['planner_mode'], 'ai')
        self.assertEqual(len(plan['steps']), plan['budget']['max_actions'])
        self.assertTrue(all(s['action_type'] == 'normal_spin' for s in plan['steps']))

    def test_action_trace_recorder_schema_and_budget_enforcement(self):
        rec = ActionTraceRecorder('chaotic', max_actions=2, max_vision_calls=1)
        self.assertTrue(rec.can_run_step())
        self.assertTrue(rec.can_use_vision())
        rec.record_vision_call()
        self.assertFalse(rec.can_use_vision())

        s1 = rec.record_step(
            action_type='rapid_double_click',
            target_coords={'x': 1200.0, 'y': 640.0},
            delay_ms=120,
            state_before={'balance': '1000.00', 'rounds_executed': 0},
            state_after={'balance': '999.00', 'rounds_executed': 1},
            outcome='pass',
        )
        s2 = rec.record_step(
            action_type='mid_spin_bet_change',
            target_coords={'x': 800.0, 'y': 900.0},
            delay_ms=250,
            state_before={'balance': '999.00', 'rounds_executed': 1},
            state_after={'balance': '999.00', 'rounds_executed': 1},
            outcome='fail',
            detail='Possible soft-lock',
        )
        # 3rd step must be rejected due to max_actions=2
        s3 = rec.record_step(action_type='normal_spin', outcome='pass')
        self.assertIsNotNone(s1)
        self.assertIsNotNone(s2)
        self.assertIsNone(s3)
        self.assertEqual(s1['step_index'], 1)
        self.assertEqual(s2['step_index'], 2)
        for key in ('step_index', 'persona', 'action_type', 'target_coords', 'delay_ms', 'state_before', 'state_after', 'outcome'):
            self.assertIn(key, s1)

        with tempfile.TemporaryDirectory() as tmp:
            out = rec.save(Path(tmp) / 'action_trace.json')
            saved = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(saved['persona'], 'chaotic')
            self.assertEqual(saved['budget']['actions_executed'], 2)
            self.assertEqual(saved['budget']['vision_calls_used'], 1)
            self.assertEqual(len(saved['steps']), 2)

    def test_cross_persona_synthesis_flow_rule_tagging_and_html_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            kb_path = tpath / 'hermes_knowledge.json'
            rules_path = tpath / 'SLOT_GAME_FLOW_RULES.md'

            # Verify persona-tagged flow rule
            ok = append_learned_flow_rule(
                'Always verify spin button re-enables after mid-spin bet clicks.',
                game_id='gushers-gold',
                rules_path=rules_path,
                persona='chaotic',
            )
            self.assertTrue(ok)
            self.assertIn('**[gushers-gold | chaotic]**', rules_path.read_text(encoding='utf-8'))

            # Create 3 persona run dirs
            dirs = {}
            fixtures = {
                'perfectionist': {
                    'summary': {
                        'game': 'gushers-gold',
                        'persona': 'perfectionist',
                        'persona_meta': {'name': 'The Perfectionist', 'focus_area': 'UI/UX & Visual Integrity', 'planner_mode': 'deterministic'},
                        'scenarios': [{'id': 'UI-VISUAL-POST-SPIN', 'status': 'FAIL', 'detail': 'HUD text clipped'}],
                    },
                    'analysis': {'financial_assertions': {'FIN-001': {'status': 'PASS', 'detail': 'ok'}}},
                },
                'diligent': {
                    'summary': {
                        'game': 'gushers-gold',
                        'persona': 'diligent',
                        'persona_meta': {'name': 'The Diligent Tester', 'focus_area': 'Gameplay & Math', 'planner_mode': 'deterministic'},
                        'scenarios': [{'id': 'BET-001', 'status': 'PASS', 'detail': 'ok'}],
                    },
                    'analysis': {'financial_assertions': {'FIN-002': {'status': 'PASS', 'detail': 'ok'}}},
                },
                'chaotic': {
                    'summary': {
                        'game': 'gushers-gold',
                        'persona': 'chaotic',
                        'persona_meta': {'name': 'The Chaotic User', 'focus_area': 'Stress & Edge Cases', 'planner_mode': 'ai'},
                        'scenarios': [{'id': 'CHAOS-MID-SPIN-BET', 'status': 'FAIL', 'detail': 'Soft-lock detected'}],
                    },
                    'analysis': {'financial_assertions': {'FIN-010': {'status': 'PASS', 'detail': 'ok'}}},
                },
            }
            for pid, data in fixtures.items():
                rdir = tpath / f'20261207T100000Z-{pid}'
                rdir.mkdir()
                (rdir / 'summary.json').write_text(json.dumps(data['summary']), encoding='utf-8')
                (rdir / 'normalized_analysis.json').write_text(json.dumps(data['analysis']), encoding='utf-8')
                (rdir / 'action_trace.json').write_text(json.dumps({'persona': pid, 'steps': [{'step_index': 1}]}), encoding='utf-8')
                dirs[pid] = rdir

            synth = synthesize_cross_persona(dirs, game_id='gushers-gold', knowledge_path=kb_path)
            self.assertEqual(synth['totals']['personas_run'], 3)
            self.assertEqual(synth['totals']['unique_bugs_total'], 2)
            self.assertEqual(synth['personas']['perfectionist']['unique_bugs'][0]['id'], 'UI-VISUAL-POST-SPIN')
            self.assertEqual(synth['personas']['chaotic']['unique_bugs'][0]['id'], 'CHAOS-MID-SPIN-BET')
            self.assertEqual(synth['personas']['diligent']['unique_bugs'], [])
            self.assertTrue(kb_path.exists())
            kb = json.loads(kb_path.read_text(encoding='utf-8'))
            self.assertIn('persona_synthesis', kb['games']['gushers-gold'])

            # Render HTML dashboard with persona_summary and verify matrix & action_trace links
            html_out = render_dashboard_html(
                fixtures['chaotic']['summary'],
                fixtures['chaotic']['analysis'],
                run_dir=dirs['chaotic'],
                persona_summary=synth,
            )
            self.assertIn('Multi-Persona Coverage &amp; Findings Matrix (3)', html_out)
            self.assertIn('The Perfectionist', html_out)
            self.assertIn('The Chaotic User', html_out)
            self.assertIn('CHAOS-MID-SPIN-BET', html_out)
            self.assertIn('UI-VISUAL-POST-SPIN', html_out)
            self.assertIn('action_trace.json', html_out)

            comp_html = render_persona_comparison_html(synth, game_dir=tpath)
            self.assertIn('Multi-Persona QA Comparison', comp_html)
            self.assertIn('Side-by-Side Check Comparison', comp_html)
            self.assertIn('Differences Only', comp_html)
            self.assertIn('CHAOS-MID-SPIN-BET', comp_html)
            self.assertIn('UI-VISUAL-POST-SPIN', comp_html)

    def test_hermes_self_healing_and_adaptive_persona_priority(self):
        from hermes_harness import learn_from_run
        from persona_planner import load_game_failure_priorities

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            rdir = tpath / 'run1'
            rdir.mkdir()
            prof_path = tpath / 'gushers-gold.json'
            kb_path = tpath / 'hermes_knowledge.json'
            prof_path.write_text(json.dumps({
                'name': 'gushers-gold',
                'coords': {'spin': {'rx': 0.9, 'ry': 0.5}, 'buy_feature': None},
                'hud_regions': {'balance': {'rx': 0.30, 'ry': 0.84, 'rw': 0.14, 'rh': 0.12}},
                'protocol': {},
            }), encoding='utf-8')
            (rdir / 'summary.json').write_text(json.dumps({
                'game': 'gushers-gold',
                'persona': 'chaotic',
                'scenarios': [
                    {'id': 'AUTO-001..008', 'status': 'SKIPPED', 'detail': 'not supported'},
                    {'id': 'BOUNDARY-001', 'status': 'FAIL', 'detail': 'Slow-3G double-submit'},
                ],
                'tests': [{'scenario': f's-{i}', 'status': 'pass'} for i in range(12)],
                'performance': {'spin_count': 12},
            }), encoding='utf-8')
            (rdir / 'normalized_analysis.json').write_text(json.dumps({
                'game': 'gushers-gold',
                'financial_assertions': {
                    'FIN-004': {'status': 'FAIL', 'detail': 'ui_balance=99.00, api_balance=1999'},
                    'FIN-010': {'status': 'FAIL', 'detail': 'dup_ids=True, failed_bal=False'},
                },
            }), encoding='utf-8')

            res = learn_from_run(rdir, game_id='gushers-gold', profile_path=prof_path, knowledge_path=kb_path, persona='chaotic')
            updated_prof = json.loads(prof_path.read_text(encoding='utf-8'))
            self.assertTrue(updated_prof['protocol'].get('demo_constant_ids_allowed'))
            self.assertLess(updated_prof['hud_regions']['balance']['rx'], 0.30)
            self.assertGreater(updated_prof['hud_regions']['balance']['rw'], 0.14)
            self.assertIs(updated_prof['capabilities'].get('auto_spin'), False)
            self.assertIs(updated_prof['capabilities'].get('buy_feature'), False)
            self.assertEqual(updated_prof['timing'].get('settle_frames'), 210)
            self.assertTrue(any('self_heal' in f for f in res['learned_fields']))

            # Adaptive Persona Priority should boost slow_network_double_submit right after anchor step
            pri_actions, fcounts = load_game_failure_priorities('gushers-gold', knowledge_path=kb_path)
            self.assertIn('slow_network_double_submit', pri_actions)
            self.assertEqual(fcounts.get('BOUNDARY-001'), 1)

            plan = build_persona_plan('chaotic', profile={'name': 'gushers-gold'}, knowledge_path=kb_path)
            self.assertIn('slow_network_double_submit', plan['adaptive_priorities'])
            self.assertEqual(plan['steps'][1]['action_type'], 'slow_network_double_submit')
            action_types = {s['action_type'] for s in plan['steps']}
            for expected_a in ('slam_stop', 'mid_spin_bet_change', 'offline_reconnect', 'reload_recovery'):
                self.assertIn(expected_a, action_types)

    def test_persona_soul_md_slot1_injection_and_role_specialization(self):
        from ai_provider import AIProviderClient

        captured = {}

        class _CapturingAIClient:
            def text_json(self, prompt, system_prompt=None):
                captured['prompt'] = prompt
                captured['system_prompt'] = system_prompt
                return {'steps': [{'action_type': 'visual_hud_audit', 'params': {}, 'reason': 'soul check'}]}

        combined_actions = set()
        for pid in ('perfectionist', 'diligent', 'chaotic'):
            soul = load_persona_soul(pid)
            self.assertIn('# SOUL:', soul)
            plan = build_persona_plan(pid, profile={'name': 'demo-slot'}, ai_client=None)
            self.assertTrue(plan['soul_loaded'])
            self.assertEqual(plan['soul_prompt'], soul)
            combined_actions.update(s['action_type'] for s in plan['steps'])

        # Specialized personas should not duplicate every action, yet union covers all core pillars
        perf_actions = {s['action_type'] for s in build_persona_plan('perfectionist')['steps']}
        dili_actions = {s['action_type'] for s in build_persona_plan('diligent')['steps']}
        chao_actions = {s['action_type'] for s in build_persona_plan('chaotic')['steps']}
        self.assertIn('visual_hud_audit', perf_actions)
        self.assertNotIn('mocked_negative', perf_actions)
        self.assertIn('bonus_hunt', dili_actions)
        self.assertNotIn('reload_recovery', dili_actions)
        self.assertIn('mid_spin_bet_change', chao_actions)
        self.assertNotIn('viewport_audit', chao_actions)
        for pillar in ('visual_hud_audit', 'viewport_audit', 'autoplay', 'bonus_hunt', 'reload_recovery', 'mocked_negative'):
            self.assertIn(pillar, combined_actions)

        # AI planner injects SOUL.md into Slot #1 system_prompt
        ai_plan = build_persona_plan('perfectionist', profile={'name': 'demo-slot'}, ai_client=_CapturingAIClient())
        self.assertEqual(ai_plan['planner_mode'], 'ai')
        self.assertIn('The Perfectionist', captured.get('system_prompt') or '')

        # AIProviderClient places system_prompt in Slot #1 for both Anthropic & OpenAI
        seen_payloads = []
        client_anth = AIProviderClient('anthropic', 'sk-test', system_prompt='# SOUL: Test')
        client_anth._post = lambda url, headers, payload, timeout=45: (seen_payloads.append(payload) or {'content': [{'type': 'text', 'text': '{"ok": true}'}]})
        client_anth.text_json('hello')
        self.assertEqual(seen_payloads[-1].get('system'), '# SOUL: Test')

        client_oai = AIProviderClient('openai', 'sk-test', system_prompt='# SOUL: OpenAI')
        client_oai._post = lambda url, headers, payload, timeout=45: (seen_payloads.append(payload) or {'choices': [{'message': {'content': '{"ok": true}'}}]})
        client_oai.text_json('hello')
        self.assertEqual(seen_payloads[-1]['messages'][0], {'role': 'system', 'content': '# SOUL: OpenAI'})

    def test_honcho_lite_behavior_snapshot_and_persona_aware_rca_loop(self):
        from hermes_harness import build_game_behavior_snapshot, index_episodic_run, learn_from_run

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            kb_path = tpath / 'hermes_knowledge.json'
            db_path = tpath / 'hermes_episodic.db'
            hist_path = tpath / 'run_history.jsonl'
            prof_path = tpath / 'demo-slot.json'
            rules_path = tpath / 'SLOT_GAME_FLOW_RULES.md'

            # 1. Seed run_history.jsonl with a flaky NET-001 check (PASS -> FAIL)
            hist_rows = [
                {'game': 'demo-slot', 'provider': 'mock-prov', 'pass_rate': 95.0, 'passed_ids': ['NET-001', 'REC-001'], 'failed_ids': []},
                {'game': 'demo-slot', 'provider': 'mock-prov', 'pass_rate': 88.0, 'passed_ids': ['REC-001'], 'failed_ids': ['NET-001']},
            ]
            hist_path.write_text('\n'.join(json.dumps(r) for r in hist_rows) + '\n', encoding='utf-8')

            # 2. Seed SQLite FTS5 episodic DB
            index_episodic_run(
                tpath / 'old-run',
                game_id='demo-slot',
                provider='mock-prov',
                persona='chaotic',
                failed_ids=['NET-001'],
                learned_fields=['self_heal.timing.post_offline_settle_s=10'],
                diagnostics=['Reconnect slow'],
                db_path=db_path,
            )

            # 3. Synthesize cross-persona run with 1 universal bug (FIN-002) and 1 exclusive chaotic bug (NEG-011)
            dirs = {}
            for pid, fails in (('diligent', ['FIN-002']), ('chaotic', ['FIN-002', 'NEG-011'])):
                rd = tpath / f'run-{pid}'
                rd.mkdir()
                (rd / 'summary.json').write_text(json.dumps({
                    'game': 'demo-slot',
                    'persona': pid,
                    'scenarios': [{'id': fid, 'status': 'FAIL', 'detail': f'{fid} failed'} for fid in fails],
                }), encoding='utf-8')
                (rd / 'normalized_analysis.json').write_text(json.dumps({'game': 'demo-slot', 'financial_assertions': {}}), encoding='utf-8')
                dirs[pid] = rd

            synth = synthesize_cross_persona(dirs, game_id='demo-slot', knowledge_path=kb_path)
            self.assertEqual(synth['totals']['universal_bugs_total'], 1)
            self.assertEqual(synth['universal_bugs'][0]['id'], 'FIN-002')
            self.assertEqual(synth['exclusive_by_persona'].get('chaotic'), ['NEG-011'])
            self.assertTrue(any('Universal (2+ personas): FIN-002' in h for h in synth['cross_persona_highlights']))

            # 4. Honcho-lite Game Behavior Snapshot aggregates KB + flaky history + episodic DB
            snap = build_game_behavior_snapshot(
                'demo-slot',
                provider='mock-prov',
                knowledge_path=kb_path,
                episodic_db_path=db_path,
                history_path=hist_path,
            )
            self.assertIn('NET-001', snap['flaky_checks'])
            self.assertIn('FIN-002', snap['universal_bugs'])
            self.assertEqual(snap['exclusive_by_persona'].get('chaotic'), ['NEG-011'])
            self.assertEqual(len(snap['recent_episodes']), 1)
            self.assertIn('## Game Behavior Model: demo-slot (mock-prov)', snap['snapshot_md'])

            # 5. build_persona_plan injects Slot #1 SOUL + Slot #2 Behavior Snapshot and boosts flaky NET-001
            seen_plan_call = {}

            class _PlanAI:
                def text_json(self, prompt, system_prompt=None):
                    seen_plan_call['prompt'] = prompt
                    seen_plan_call['system_prompt'] = system_prompt
                    return {'steps': [
                        {'action_type': 'normal_spin', 'params': {}, 'reason': 'baseline'},
                        {'action_type': 'reload_recovery', 'params': {}, 'reason': 'rec'},
                        {'action_type': 'offline_reconnect', 'params': {}, 'reason': 'flaky net'},
                    ]}

            plan = build_persona_plan(
                'chaotic',
                profile={'name': 'demo-slot', 'provider': 'mock-prov'},
                ai_client=_PlanAI(),
                knowledge_path=kb_path,
                episodic_db_path=db_path,
                history_path=hist_path,
            )
            self.assertIn('The Chaotic User', seen_plan_call.get('system_prompt') or '')
            self.assertIn('## Game Behavior Model: demo-slot', seen_plan_call.get('prompt') or '')
            self.assertIn('offline_reconnect', plan['adaptive_priorities'])
            self.assertEqual(plan['steps'][1]['action_type'], 'offline_reconnect')

            # 6. Persona-aware Hermes RCA receives Persona Lens + Game Behavior Model and writes Bug Scope to report
            prof_path.write_text(json.dumps({'name': 'demo-slot', 'provider': 'mock-prov', 'coords': {}, 'protocol': {}}), encoding='utf-8')
            rca_prompts = []

            class _RcaAI:
                provider = 'anthropic'
                usage = {'calls': 1}

                def text_json(self, prompt):
                    rca_prompts.append(prompt)
                    return {
                        'action': 'finish',
                        'classification': 'game_bug',
                        'bug_scope': 'persona_specific',
                        'root_cause': 'Tab backgrounding under Chaotic stress triggers canvas pause.',
                        'runtime_overrides': {},
                        'target_fail_id': 'NEG-011',
                        'new_rule': None,
                        'promote_to_playbook': False,
                    }

            res = learn_from_run(
                dirs['chaotic'],
                game_id='demo-slot',
                profile_path=prof_path,
                ai_client=_RcaAI(),
                knowledge_path=kb_path,
                rules_path=rules_path,
                episodic_db_path=db_path,
                persona='chaotic',
            )
            self.assertEqual(res['rca']['bug_scope'], 'persona_specific')
            self.assertTrue(any('Active Persona Lens (chaotic SOUL.md' in p for p in rca_prompts))
            self.assertTrue(any('## Game Behavior Model: demo-slot' in p for p in rca_prompts))
            hr_md = (dirs['chaotic'] / 'hermes_report.md').read_text(encoding='utf-8')
            self.assertIn('- **Persona:** `chaotic`', hr_md)
            self.assertIn('- **Bug Scope:** `persona_specific`', hr_md)

    def test_suite_dedup_autoplay_order_persona_dropdown_and_slack_rca(self):
        from notify_qa_alerts import _truncate_clean, build_summary_payload

        # 1. AI planner returning duplicate bet_adjustment and autoplay-before-bet must be deduplicated & ordered safely
        ai_dup = _MockAIClient({'steps': [
            {'action_type': 'normal_spin', 'params': {}, 'reason': 'base'},
            {'action_type': 'autoplay', 'params': {}, 'reason': 'auto first'},
            {'action_type': 'bet_adjustment', 'params': {}, 'reason': 'min'},
            {'action_type': 'bet_adjustment', 'params': {}, 'reason': 'max'},
            {'action_type': 'bet_adjustment', 'params': {}, 'reason': 'mid'},
        ]})
        plan = build_persona_plan('diligent', profile={'name': 'demo-slot'}, ai_client=ai_dup)
        atypes = [s['action_type'] for s in plan['steps']]
        self.assertEqual(atypes.count('bet_adjustment'), 1)
        self.assertLess(atypes.index('bet_adjustment'), atypes.index('autoplay'))

        # 2. Persona comparison dropdown lists all available games
        comp_html = render_persona_comparison_html(
            {'game': 'gushers-gold', 'personas': {'diligent': {'name': 'The Diligent Tester'}}},
            available_games=['gushers-gold', 'karak-forge', 'fur-balls'],
        )
        self.assertIn('id="persona-game-select"', comp_html)
        self.assertIn('value="persona_run_report_karak-forge.html"', comp_html)
        self.assertIn('value="persona_run_report_fur-balls.html"', comp_html)

        # 3. Clean truncation & per-game indented Slack RCA formatting
        self.assertEqual(
            _truncate_clean('BET-001 reports bet 0.05 after a bet-increase attempt. HUD OCR failed on modal.', max_len=65),
            'BET-001 reports bet 0.05 after a bet-increase attempt.',
        )
        self.assertEqual(
            _truncate_clean('Short sentence without period ending right at word boundary here', max_len=35),
            'Short sentence without period...',
        )
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            hist_p = tpath / 'run_history.jsonl'
            kb_p = tpath / 'hermes_knowledge.json'
            hist_p.write_text('\n'.join([
                json.dumps({'game': 'fur-balls', 'provider': 'pariplay', 'pass': 10, 'fail': 1, 'blocked': 0, 'pass_rate': 90.9, 'failed_ids': ['FIN-001']}),
                json.dumps({'game': 'karak-forge', 'provider': 'gaming1', 'pass': 12, 'fail': 1, 'blocked': 0, 'pass_rate': 92.3, 'failed_ids': ['BET-002']}),
            ]), encoding='utf-8')
            kb_p.write_text(json.dumps({'games': {
                'fur-balls': {'last_rca': {'classification': 'automation_gap', 'root_cause': 'Opening balance OCR missed HUD region. Adjust hud_regions.'}},
                'karak-forge': {'last_rca': {'classification': 'automation_gap', 'root_cause': 'Bet minus click did not register within settle window.'}},
            }}), encoding='utf-8')
            payload = build_summary_payload(history_path=hist_p, knowledge_path=kb_p)
            takeaway_txt = payload['blocks'][-2]['text']['text']
            self.assertIn('• *Hermes AI RCA:*\n    ◦ `fur-balls` [Test_Config]:', takeaway_txt)
            self.assertIn('\n    ◦ `karak-forge` [Test_Config]:', takeaway_txt)


if __name__ == '__main__':
    unittest.main()
