"""POM Test Suites Registry for Multi-Game Slot QA Automation.

Each module in ``suites/`` groups related test cases by domain (mirroring Java TestNG/POM
``*Testcases`` classes) and operates on a ``SlotGamePage`` instance from ``pages/``.
"""

from suites import autoplay_suite, bet_suite, gameplay_suite, recovery_suite, ui_visual_suite

SUITE_CATALOG = {
    'gameplay': {
        'module': gameplay_suite,
        'description': 'Core spin execution, double-click idempotency, slam-stop, and bonus hunting.',
        'tests': {
            'test_normal_spin': 'SLOT-001 / normal-spin-* / rapid-double-click',
            'test_slam_stop': 'UX-001 (mid-spin slam-stop guard)',
            'test_bonus_hunt': 'BONUS-TRIGGER (bounded free-spin/bonus feature hunt)',
        },
    },
    'bet': {
        'module': bet_suite,
        'description': 'Bet adjustment boundaries, balance reconciliation, persistence, and mid-spin lock.',
        'tests': {
            'test_bet_adjustments': 'BET-001..BET-007 (increase, decrease, math, min, max, persistence)',
            'test_mid_spin_bet_change': 'CHAOS-MID-SPIN-BET (bet lock while reels are active)',
        },
    },
    'autoplay': {
        'module': autoplay_suite,
        'description': 'Autoplay lifecycle, preset stop counts, balance math, low-balance halt, and bet lock.',
        'tests': {
            'test_autoplay_lifecycle': 'AUTO-001..AUTO-006',
        },
    },
    'ui_visual': {
        'module': ui_visual_suite,
        'description': 'Settings/Menu controls, dynamic paytable scaling, responsive viewports, and HUD visual audit.',
        'tests': {
            'test_settings_and_menu': 'SET-001..SET-005 (Sound, Turbo, History, Help/Rules & RTP)',
            'test_dynamic_paytable_scaling': 'PAY-001 (paytable payout scaling across bet levels)',
            'test_paytable_capture': 'RULES-PAYTABLE (paytable/help modal screenshot capture)',
            'test_viewport_responsiveness': 'UI-VIEWPORT-* (Desktop, Laptop, Mobile Portrait/Landscape)',
            'test_visual_hud_audit': 'UI-VISUAL-* (canvas overflow, baseline diff, AI visual audit)',
        },
    },
    'recovery': {
        'module': recovery_suite,
        'description': 'Tab backgrounding, network drops, Slow-3G double-submit, F5 reload, fault injection, and buy-feature.',
        'tests': {
            'test_tab_background_recovery': 'NEG-011 (2s tab backgrounding recovery)',
            'test_offline_reconnect': 'NET-001 (3s offline/reconnect recovery)',
            'test_slow_network_double_submit': 'BOUNDARY-001 (Slow-3G rapid double-submit)',
            'test_reload_recovery': 'REC-001 (mid-round F5 reload state recovery)',
            'test_mocked_negative_faults': 'NEG-005 / NEG-010 (HTTP 500 & malformed JSON/WS faults)',
            'test_buy_feature_recovery': 'BUY-FEATURE (buy bonus & disconnect recovery)',
        },
    },
}

__all__ = [
    'SUITE_CATALOG',
    'gameplay_suite',
    'bet_suite',
    'autoplay_suite',
    'ui_visual_suite',
    'recovery_suite',
]
