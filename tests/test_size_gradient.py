"""Size-map color meaning, clipping, and terminal fallback."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bin'))
from size_gradient import (DIRECT_FILES, GradientCanvas, STATUS_COLORS,
                           folder_color, truecolor_available)


class GradientTests(unittest.TestCase):
    def test_folder_hues_are_stable_and_status_hues_remain_semantic(self):
        self.assertEqual(folder_color('Photos/RAW'), folder_color('Photos/RAW'))
        self.assertEqual(folder_color('/tmp/one/Videos'), folder_color('Videos'))
        self.assertIn(folder_color('Photos/RAW'), __import__('size_gradient').FOLDER_COLORS)
        self.assertEqual(STATUS_COLORS['already in KEEP'],
                         STATUS_COLORS['covered elsewhere'])
        self.assertEqual(STATUS_COLORS['copy from this root'],
                         STATUS_COLORS['unique/unverified'])
        self.assertNotEqual(STATUS_COLORS['unresolved conflict'],
                            STATUS_COLORS['already in KEEP'])
        self.assertNotEqual(DIRECT_FILES, folder_color('Photos/RAW'))

    def test_truecolor_requires_both_terminal_and_declared_support(self):
        with patch('size_gradient.sys.stdout') as output, \
             patch.dict('size_gradient.os.environ', {'COLORTERM': 'truecolor',
                                                     'TERM': 'xterm-256color'}):
            output.isatty.return_value = False
            self.assertFalse(truecolor_available())
            output.isatty.return_value = True
            self.assertTrue(truecolor_available())

    def test_tiles_clip_to_screen_and_labels_follow_nested_fills(self):
        canvas = GradientCanvas(20, 8, enabled=True)
        canvas.tile(1, 1, 15, 6, folder_color('Videos'),
                    ((0, 'Videos'),), selected=True)
        canvas.tile(1, 3, 15, 4, folder_color('Videos'),
                    ((0, '2025'),), depth=1)
        canvas.tile(18, 2, 10, 4, DIRECT_FILES,
                    ((0, 'offscreen'),))
        canvas.tile(1, 7, 13, 1, DIRECT_FILES,
                    ((0, 'file\x1b[31m'),))
        output = canvas.commands()
        self.assertIn('Videos', output)
        self.assertIn('2025', output)
        self.assertIn('file?', output)
        self.assertNotIn('file\x1b[31m', output)
        self.assertIn('\x1b[4;2H', output)
        self.assertIn('\x1b[3;19H', output)
        self.assertNotIn('\x1b[3;21H', output)
        self.assertGreater(output.index('2025'), output.index('\x1b[7;2H'))

    def test_no_ansi_when_disabled_and_bars_respect_selection(self):
        canvas = GradientCanvas(20, 8, enabled=False)
        canvas.tile(0, 0, 10, 4, DIRECT_FILES, ((0, 'file'),))
        self.assertEqual(canvas.commands(), '')
        canvas = GradientCanvas(20, 8, enabled=True)
        canvas.bar(2, 2, 8, 4, DIRECT_FILES, selected=True)
        self.assertEqual(canvas.commands(), '')
        canvas.bar(2, 2, 8, 4, DIRECT_FILES)
        output = canvas.commands()
        self.assertEqual(output.count('█'), 4)
        self.assertEqual(output.count('░'), 4)


if __name__ == '__main__':
    unittest.main()
