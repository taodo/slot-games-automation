"""Canvas/Vision-aware Page Object for HTML5 Slot Games.

Provides a clean POM entry point (``SlotGamePage``) encapsulating browser/iframe control,
OCR HUD reads, AI Vision fallback, network capture, and modal recovery, while delegating
test assertions to the domain modules in ``suites/``.
"""

from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / 'scripts')
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from run_auto_demo import AutoDemoRunner


class SlotGamePage(AutoDemoRunner):
    """Page Object Model wrapper for interacting with an HTML5/Canvas slot game."""


__all__ = ['SlotGamePage', 'AutoDemoRunner']
