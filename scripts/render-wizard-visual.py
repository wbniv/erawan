#!/usr/bin/env python3
"""Capture the current wizard task menu with its real renderer, without running a job."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch
import curses

ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('progress_visuals', ROOT / 'scripts/render-progress-visuals.py')
visuals = module_from_spec(spec)
spec.loader.exec_module(visuals)
import wizard


class MenuFrame(visuals.Frame):
    def keypad(self, enabled):
        pass

    def erase(self):
        self.cells = [[(' ', visuals.FG, visuals.BG) for _ in range(self.width)]
                      for _ in range(self.height)]

    def refresh(self):
        pass

    def getch(self):
        return 10


frame = MenuFrame(62, 8)
with patch.object(curses, 'curs_set'), patch.object(curses, 'has_colors', return_value=False):
    wizard.menu_screen(frame, 'Choose a task',
                       ['Back up one source', 'Compare and consolidate directories',
                        'Find duplicate files'])
frame.save('wizard-task-menu.svg', 'Choose your workflow')
print('Captured the real wizard task menu; no job or scan started.')
