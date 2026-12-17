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


if __name__ == '__main__':
    unittest.main()
