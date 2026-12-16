"""Unit tests for Hermes V2 upgrades: progressive provider playbooks, FTS5 episodic search, and rule quarantine."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from hermes_harness import (  # noqa: E402
    append_learned_flow_rule,
    auto_promote_verified_rules,
    index_episodic_run,
    learn_from_run,
    load_flow_rules_context,
    load_provider_playbook_overrides,
    promote_pending_rules,
    search_episodic_memory,
    synthesize_cross_persona,
    update_provider_playbook,
    verify_patch_with_replay,
)
from run_auto_demo import apply_provider_template  # noqa: E402


class TestHermesV2(unittest.TestCase):
    def test_progressive_provider_playbook_loading_and_quarantine_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pb_dir = tdir / 'playbooks'
            pb_dir.mkdir()
            (pb_dir / 'alpha-prov.md').write_text('# Playbook alpha-prov\n- Alpha special WS rule\n', encoding='utf-8')
            (pb_dir / 'beta-prov.md').write_text('# Playbook beta-prov\n- Beta secret rule\n', encoding='utf-8')

            rules = tdir / 'FLOW.md'
            rules.write_text(
                '# Core Rules\n- Core spin rule\n\n## 7. Pending Review Rules (Quarantine)\n- **[g1]** [PENDING] Unverified bad rule\n',
                encoding='utf-8',
            )

            ctx = load_flow_rules_context(rules_path=rules, max_chars=2400, provider='alpha-prov', playbooks_dir=pb_dir)
            self.assertIn('Available Provider Playbooks: alpha-prov, beta-prov', ctx)
            self.assertIn('Alpha special WS rule', ctx)
            self.assertNotIn('Beta secret rule', ctx)
            self.assertIn('Core spin rule', ctx)
            self.assertNotIn('Unverified bad rule', ctx)

    def test_pending_rule_quarantine_and_promotion(self):
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / 'FLOW.md'
            rules.write_text('# Core Rules\n\n## 6. Auto-Learned Rules (Hermes)\n- **[base]** Existing rule\n', encoding='utf-8')

            added = append_learned_flow_rule(
                'Wait for bonus overlay settle before clicking spin button.',
                game_id='demo-slot',
                rules_path=rules,
                persona='chaotic',
                pending=True,
            )
            self.assertTrue(added)
            txt = rules.read_text(encoding='utf-8')
            self.assertIn('## 7. Pending Review Rules (Quarantine)', txt)
            self.assertIn('[PENDING] Wait for bonus overlay settle before clicking spin button.', txt)

            # Quarantined rule must NOT leak into prompt context
            ctx_before = load_flow_rules_context(rules_path=rules, max_chars=2400)
            self.assertNotIn('Wait for bonus overlay settle', ctx_before)

            # Promote rule -> moves to Section 6 and enters prompt context
            promoted = promote_pending_rules(game_id='demo-slot', rules_path=rules)
            self.assertEqual(len(promoted), 1)
            ctx_after = load_flow_rules_context(rules_path=rules, max_chars=2400)
            self.assertIn('Wait for bonus overlay settle', ctx_after)
            self.assertNotIn('[PENDING]', ctx_after)

    def test_episodic_fts5_indexing_and_search_across_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            db = tdir / 'episodic.db'
            index_episodic_run(
                tdir / 'run1',
                'game-a',
                provider='demo-prov',
                persona='diligent',
                failed_ids=['REC-001'],
                learned_fields=['startup_clicks:1'],
                diagnostics=['Iframe reload blocked spin'],
                db_path=db,
            )
            index_episodic_run(
                tdir / 'run2',
                'game-b',
                provider='other-prov',
                persona='perfectionist',
                failed_ids=['FIN-004'],
                learned_fields=['hud_regions.balance'],
                diagnostics=['OCR missed leading digit'],
                db_path=db,
            )

            hits = search_episodic_memory('REC-001', provider='demo-prov', db_path=db)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]['game_id'], 'game-a')
            self.assertIn('startup_clicks:1', hits[0]['learned_fields'])

            # Verify learn_from_run indexes current run and surfaces past episodic matches
            run3 = tdir / 'run3'
            run3.mkdir()
            (run3 / 'summary.json').write_text(json.dumps({
                'game': 'game-c',
                'provider': 'demo-prov',
                'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'Reload failed'}],
                'tests': [],
            }), encoding='utf-8')
            res = learn_from_run(
                run3,
                game_id='game-c',
                profile_path=tdir / 'game-c.json',
                knowledge_path=tdir / 'kb.json',
                rules_path=tdir / 'FLOW.md',
                episodic_db_path=db,
            )
            self.assertTrue(len(res['episodic_matches']) >= 1)
            self.assertIn('Episodic Memory Matches', (run3 / 'hermes_report.md').read_text(encoding='utf-8'))

    def test_ai_protocol_merge_and_hud_recalibration(self):
        class FakeAIClient:
            provider = 'anthropic'
            usage = {'calls': 2}

            def vision_json(self, img_path, prompt):
                if 'HUD OCR failed' in prompt:
                    return {
                        'hud_regions': {
                            'balance': {'rx': 0.12, 'ry': 0.91, 'rw': 0.16, 'rh': 0.06},
                            'bet': {'rx': 0.55, 'ry': 0.91, 'rw': 0.10, 'rh': 0.06},
                        }
                    }
                return {'screen_type': 'base_game', 'coords': {}, 'hud_regions': {}}

            def text_json(self, prompt):
                if 'identify the spin endpoint path' in prompt:
                    return {
                        'spin_endpoint': '/api/v2/play',
                        'load_endpoint': '/api/v2/init',
                        'field_map': {'balance_after': 'wallet.after', 'total_win': 'round.win'},
                    }
                return {'classification': 'none', 'root_cause': 'ok', 'runtime_overrides': {}, 'new_rule': None}

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            run_dir = tdir / 'run1'
            run_dir.mkdir()
            (run_dir / 'normal-spin-2-settled.png').write_bytes(b'\x89PNG\r\n\x1a\n')
            (run_dir / 'traffic.jsonl').write_text(
                json.dumps({'kind': 'http', 'method': 'POST', 'url': 'https://api.demo.test/api/v2/play', 'status': 200, 'request': {'bet': 1}, 'response': {'wallet': {'after': 999}}}) + '\n',
                encoding='utf-8',
            )
            (run_dir / 'summary.json').write_text(json.dumps({
                'game': 'hud-game',
                'provider': 'demo-prov',
                'scenarios': [],
                'tests': [],
                'financial_assertions': {
                    'FIN-004': {'status': 'FAIL', 'detail': 'ui_balance=None, api_balance=1999.00'},
                },
            }), encoding='utf-8')
            prof_path = tdir / 'hud-game.json'
            prof_path.write_text(json.dumps({
                'name': 'hud-game',
                'provider': 'demo-prov',
                'endpoints': {},
                'hud_regions': {'balance': {'rx': 0.25, 'ry': 0.90, 'rw': 0.10, 'rh': 0.05}},
            }), encoding='utf-8')

            res = learn_from_run(
                run_dir,
                game_id='hud-game',
                profile_path=prof_path,
                ai_client=FakeAIClient(),
                knowledge_path=tdir / 'kb.json',
                rules_path=tdir / 'FLOW.md',
                episodic_db_path=tdir / 'ep.db',
                playbooks_dir=tdir / 'playbooks',
            )
            updated = json.loads(prof_path.read_text(encoding='utf-8'))
            self.assertEqual(updated['endpoints']['spin'], '/api/v2/play')
            self.assertEqual(updated['endpoints']['load'], '/api/v2/init')
            self.assertEqual(updated['protocol']['field_map']['balance_after'], 'wallet.after')
            self.assertEqual(updated['hud_regions']['balance']['rx'], 0.12)
            self.assertTrue(any('self_heal_ai: hud_regions.balance' in f for f in res['learned_fields']))

    def test_episodic_ai_rca_playbook_overrides_and_auto_promotion(self):
        class FakeRcaAI:
            provider = 'openai'
            usage = {'calls': 1}
            seen_prompts = []

            def vision_json(self, img_path, prompt):
                return {}

            def text_json(self, prompt):
                self.seen_prompts.append(prompt)
                return {
                    'classification': 'automation_gap',
                    'root_cause': 'Reload modal needs extra settle time and retry.',
                    'runtime_overrides': {
                        'timing': {'post_reload_settle_s': 99, 'unknown_key': 123},
                        'flow': {'post_reload_modal_retries': 5, 'evil_flag': True},
                    },
                    'target_fail_id': 'REC-001',
                    'new_rule': 'Allow extra reload settle time and modal retries after F5 on demo-prov.',
                    'promote_to_playbook': True,
                }

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            pb_dir = tdir / 'playbooks'
            pb_dir.mkdir()
            (pb_dir / 'demo-prov.md').write_text('# Provider Playbook: demo-prov\n- Base rule\n', encoding='utf-8')
            rules = tdir / 'FLOW.md'
            rules.write_text('# Core Rules\n', encoding='utf-8')
            db = tdir / 'ep.db'
            kb = tdir / 'kb.json'
            prof = tdir / 'slot-x.json'
            prof.write_text(json.dumps({'name': 'slot-x', 'provider': 'demo-prov', 'endpoints': {'spin': '/spin'}}), encoding='utf-8')

            index_episodic_run(tdir / 'old_run', 'slot-prev', provider='demo-prov', failed_ids=['REC-001'], learned_fields=['timing.post_reload_settle_s=18'], db_path=db)

            run1 = tdir / 'run1'
            run1.mkdir()
            (run1 / 'summary.json').write_text(json.dumps({
                'game': 'slot-x',
                'provider': 'demo-prov',
                'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'Post-reload spin failed'}],
                'tests': [],
            }), encoding='utf-8')

            ai = FakeRcaAI()
            res1 = learn_from_run(
                run1, game_id='slot-x', profile_path=prof, ai_client=ai,
                knowledge_path=kb, rules_path=rules, episodic_db_path=db, playbooks_dir=pb_dir,
            )
            # Episodic memory was injected into AI RCA prompt
            self.assertTrue(any('slot-prev' in p for p in ai.seen_prompts))
            # Runtime overrides sanitized (99 clamped to 25, unknown keys stripped) and written to profile & playbook
            updated_prof = json.loads(prof.read_text(encoding='utf-8'))
            self.assertEqual(updated_prof['timing']['post_reload_settle_s'], 25)
            self.assertNotIn('unknown_key', updated_prof['timing'])
            self.assertEqual(updated_prof['flow']['post_reload_modal_retries'], 5)
            self.assertNotIn('evil_flag', updated_prof['flow'])

            pb_ov = load_provider_playbook_overrides('demo-prov', playbooks_dir=pb_dir)
            self.assertEqual(pb_ov['timing']['post_reload_settle_s'], 25)
            # Prompt context strips raw JSON fence
            ctx = load_flow_rules_context(rules_path=rules, provider='demo-prov', playbooks_dir=pb_dir)
            self.assertNotIn('hermes-overrides', ctx)
            self.assertIn('[target:REC-001]', rules.read_text(encoding='utf-8'))
            self.assertIn('playbook_updated: demo-prov', res1['learned_fields'])

            # Run 2: REC-001 now PASSes -> quarantined rule auto-promotes to Section 6 & playbook!
            run2 = tdir / 'run2'
            run2.mkdir()
            (run2 / 'summary.json').write_text(json.dumps({
                'game': 'slot-x',
                'provider': 'demo-prov',
                'scenarios': [{'id': 'REC-001', 'status': 'PASS', 'detail': 'Reloaded cleanly'}],
                'tests': [],
            }), encoding='utf-8')
            res2 = learn_from_run(
                run2, game_id='slot-x', profile_path=prof, ai_client=None,
                knowledge_path=kb, rules_path=rules, episodic_db_path=db, playbooks_dir=pb_dir,
            )
            self.assertEqual(len(res2['auto_promoted_rules']), 1)
            self.assertNotIn('[PENDING]', rules.read_text(encoding='utf-8'))
            self.assertIn('Hermes Learned:', (pb_dir / 'demo-prov.md').read_text(encoding='utf-8'))

    def test_deterministic_recurring_recovery_self_heal_and_playbook_inheritance(self):
        # Verify real provider playbooks load structured hermes-overrides and preserve explicit game overrides
        sample = {'name': 'test-g1', 'provider': 'gaming1', 'timing': {'post_reload_settle_s': 20}}
        apply_provider_template(sample)
        self.assertEqual(sample['timing']['post_reload_settle_s'], 20)  # game explicit value preserved
        self.assertEqual(sample['flow']['post_reload_modal_retries'], 4)  # inherited from gaming1.md

        # Verify deterministic recurring failure self-healing (--API-key NO) + cross-persona AI synthesis
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            kb = tdir / 'kb.json'
            kb.write_text(json.dumps({'games': {'g-rec': {'runs_analyzed': 2, 'failure_counts': {'NET-001': 2, 'NEG-011': 1}, 'history': []}}}), encoding='utf-8')
            prof = tdir / 'g-rec.json'
            prof.write_text(json.dumps({'name': 'g-rec', 'endpoints': {'spin': '/spin'}}), encoding='utf-8')
            run_dir = tdir / 'run_det'
            run_dir.mkdir()
            (run_dir / 'summary.json').write_text(json.dumps({
                'game': 'g-rec',
                'scenarios': [
                    {'id': 'NET-001', 'status': 'FAIL', 'detail': 'offline timeout'},
                    {'id': 'NEG-011', 'status': 'FAIL', 'detail': 'bg spin failed'},
                ],
                'tests': [],
            }), encoding='utf-8')
            learn_from_run(run_dir, game_id='g-rec', profile_path=prof, knowledge_path=kb, rules_path=tdir / 'F.md', episodic_db_path=tdir / 'e.db')
            updated = json.loads(prof.read_text(encoding='utf-8'))
            self.assertEqual(updated['timing']['post_offline_settle_s'], 13)
            self.assertEqual(updated['flow']['post_offline_extra_wait_ms'], 1000)
            self.assertEqual(updated['timing']['post_bg_settle_s'], 7)
            self.assertTrue(updated['flow']['refocus_iframe_after_bg'])

            class FakeSynAI:
                def text_json(self, prompt):
                    return {'summary': 'Offline recovery timed out across chaotic persona.', 'priority_action': 'Increase post_offline_settle_s.'}

            syn = synthesize_cross_persona({'chaotic': run_dir}, game_id='g-rec', knowledge_path=kb, ai_client=FakeSynAI())
            self.assertIn('ai_summary', syn)
            self.assertIn('Offline recovery', syn['ai_summary']['summary'])

    def test_phase3_bounded_rca_agent_tools_and_budget_guard(self):
        class MultiStepAgentAI:
            provider = 'anthropic'
            usage = {'calls': 0, 'budget_exhausted': False}
            vision_calls = []

            def __init__(self):
                self.step = 0

            def vision_json(self, img_path, prompt):
                self.vision_calls.append(Path(img_path).name)
                return {
                    'screen_state': 'modal_blocking',
                    'blocking_ui': 'Continue overlay after F5',
                    'hud_issue': None,
                    'notes': 'Modal blocks spin button',
                }

            def text_json(self, prompt):
                self.step += 1
                self.usage['calls'] += 1
                if self.step == 1:
                    return {'action': 'tool', 'tool': 'inspect_failure_screenshot', 'args': {'filename': 'rec-001-reloaded.png'}}
                if self.step == 2:
                    return {'action': 'tool', 'tool': 'search_traffic', 'args': {'keyword': 'PlaceBet', 'limit': 5}}
                if self.step == 3:
                    return {'action': 'tool', 'tool': 'inspect_action_trace', 'args': {'tail': 5}}
                return {
                    'action': 'finish',
                    'classification': 'automation_gap',
                    'root_cause': 'Post-reload Continue modal blocks spin; needs extra modal retry.',
                    'runtime_overrides': {'flow': {'post_reload_modal_retries': 5}},
                    'target_fail_id': 'REC-001',
                    'new_rule': 'Retry Continue overlay dismissal after F5 reload before spinning.',
                    'promote_to_playbook': False,
                }

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            run_dir = tdir / 'run_agent'
            run_dir.mkdir()
            (run_dir / 'rec-001-reloaded.png').write_bytes(b'\x89PNG\r\n\x1a\n')
            (run_dir / 'traffic.jsonl').write_text(
                json.dumps({'scenario': 'rec-001', 'kind': 'http', 'method': 'POST', 'url': 'https://api.test/PlaceBet', 'status': 500, 'failure': 'timeout'}) + '\n',
                encoding='utf-8',
            )
            (run_dir / 'action_trace.json').write_text(json.dumps({
                'steps': [{'step': 1, 'action': 'reload_recovery', 'status': 'FAIL', 'detail': 'spin blocked'}]
            }), encoding='utf-8')
            (run_dir / 'summary.json').write_text(json.dumps({
                'game': 'agent-slot',
                'provider': 'demo-prov',
                'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'Post-reload spin failed'}],
                'tests': [],
                'errors': [{'message': 'TypeError: modal'}],
            }), encoding='utf-8')
            prof = tdir / 'agent-slot.json'
            prof.write_text(json.dumps({'name': 'agent-slot', 'provider': 'demo-prov', 'endpoints': {'spin': '/PlaceBet'}}), encoding='utf-8')
            kb = tdir / 'kb.json'

            ai = MultiStepAgentAI()
            res = learn_from_run(
                run_dir, game_id='agent-slot', profile_path=prof, ai_client=ai,
                knowledge_path=kb, rules_path=tdir / 'FLOW.md', episodic_db_path=tdir / 'ep.db', playbooks_dir=tdir / 'pb',
            )
            self.assertIn('rec-001-reloaded.png', ai.vision_calls)
            self.assertEqual(res['rca']['classification'], 'automation_gap')
            self.assertEqual(len(res['rca']['agent_steps']), 3)
            self.assertIn('rec-001-reloaded.png', res['rca']['evidence_cited'])
            self.assertEqual(json.loads(prof.read_text(encoding='utf-8'))['flow']['post_reload_modal_retries'], 5)
            report_txt = (run_dir / 'hermes_report.md').read_text(encoding='utf-8')
            self.assertIn('## 3. Hermes Agent Root-Cause Analysis', report_txt)
            self.assertIn('## 4. Safety Gate (Profile Curator)', report_txt)

            # Verify Slack summary surfaces Hermes AI RCA note
            from notify_qa_alerts import build_summary_payload
            hist = tdir / 'hist.jsonl'
            hist.write_text(json.dumps({'game': 'agent-slot', 'provider': 'demo-prov', 'pass': 10, 'fail': 1, 'blocked': 0, 'failed_ids': ['REC-001']}) + '\n', encoding='utf-8')
            payload = build_summary_payload(hist, games=['agent-slot'], knowledge_path=kb)
            blocks_txt = json.dumps(payload['blocks'])
            self.assertIn('Hermes AI RCA', blocks_txt)
            self.assertIn('AUTOMATION_GAP', blocks_txt)

    def test_phase3_profile_curator_safety_gate_auto_rollback_and_replay_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            kb = tdir / 'kb.json'
            kb.write_text(json.dumps({'games': {'gate-slot': {'runs_analyzed': 1, 'failure_counts': {'REC-001': 1}, 'history': []}}}), encoding='utf-8')
            prof = tdir / 'gate-slot.json'
            prof.write_text(json.dumps({'name': 'gate-slot', 'endpoints': {'spin': '/spin'}, 'timing': {'post_reload_settle_s': 12}}), encoding='utf-8')

            # Run 1: REC-001 fails again -> Hermes patches post_reload_settle_s=15 & arms snapshot
            run1 = tdir / 'run1'
            run1.mkdir()
            (run1 / 'action_trace.json').write_text(json.dumps({'steps': []}), encoding='utf-8')
            (run1 / 'summary.json').write_text(json.dumps({
                'game': 'gate-slot',
                'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'reload fail'}],
                'tests': [],
            }), encoding='utf-8')
            learn_from_run(run1, game_id='gate-slot', profile_path=prof, knowledge_path=kb, rules_path=tdir / 'F.md', episodic_db_path=tdir / 'ep.db')
            self.assertEqual(json.loads(prof.read_text(encoding='utf-8'))['timing']['post_reload_settle_s'], 15)

            # Run 2 regresses (2 failures, REC-001 still FAIL) -> Safety Gate rolls back to 12!
            run2 = tdir / 'run2'
            run2.mkdir()
            (run2 / 'summary.json').write_text(json.dumps({
                'game': 'gate-slot',
                'scenarios': [
                    {'id': 'REC-001', 'status': 'FAIL', 'detail': 'still failing'},
                    {'id': 'NET-001', 'status': 'FAIL', 'detail': 'new regression'},
                ],
                'tests': [],
            }), encoding='utf-8')
            res2 = learn_from_run(run2, game_id='gate-slot', profile_path=prof, knowledge_path=kb, rules_path=tdir / 'F.md', episodic_db_path=tdir / 'ep.db')
            self.assertEqual(res2['patch_verification']['status'], 'rolled_back')
            self.assertEqual(json.loads(prof.read_text(encoding='utf-8'))['timing']['post_reload_settle_s'], 12)

            # Re-arm via Run 3 and verify immediate replay safety gate (PASS -> verified)
            run3 = tdir / 'run3'
            run3.mkdir()
            (run3 / 'action_trace.json').write_text(json.dumps({'steps': []}), encoding='utf-8')
            (run3 / 'summary.json').write_text(json.dumps({
                'game': 'gate-slot',
                'scenarios': [{'id': 'REC-001', 'status': 'FAIL', 'detail': 'reload fail'}],
                'tests': [],
            }), encoding='utf-8')
            learn_from_run(run3, game_id='gate-slot', profile_path=prof, knowledge_path=kb, rules_path=tdir / 'F.md', episodic_db_path=tdir / 'ep.db')
            replay_verdict = verify_patch_with_replay(
                run3,
                game_id='gate-slot',
                profile_path=prof,
                knowledge_path=kb,
                runner_fn=lambda gid, tp: {'scenarios': [{'id': 'REC-001', 'status': 'PASS'}]},
            )
            self.assertEqual(replay_verdict['status'], 'verified')
            self.assertIn('REC-001', replay_verdict['fixed_targets'])


if __name__ == '__main__':
    unittest.main()
