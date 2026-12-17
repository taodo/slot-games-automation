"""Unit tests for the Page Object Model (POM) pages/ and suites/ structure."""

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


if __name__ == '__main__':
    unittest.main()
