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
    index_episodic_run,
    learn_from_run,
    load_flow_rules_context,
    promote_pending_rules,
    search_episodic_memory,
)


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


if __name__ == '__main__':
    unittest.main()
