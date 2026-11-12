"""Public command names stay grouped before the first release."""

from pathlib import Path
import subprocess
import unittest


CLI = Path(__file__).resolve().parents[1] / 'bin/erawan'


class CommandLayoutTests(unittest.TestCase):
    def test_grouped_help_and_no_flat_commands(self):
        overview = subprocess.run([str(CLI), '--help'], capture_output=True,
                                  text=True, check=False)
        self.assertEqual(overview.returncode, 0, overview.stderr)
        self.assertIn('directories consolidate', overview.stdout)
        self.assertIn('directories report', overview.stdout)
        self.assertIn('directories duplicates', overview.stdout)
        self.assertIn('r2 create-bucket', overview.stdout)
        for args, usage in (
                (['backup', 'run', '--help'], 'usage: erawan backup run'),
                (['directories', 'consolidate', '--help'],
                 'usage: erawan directories consolidate'),
                (['directories', 'report', '--help'],
                 'usage: erawan directories report'),
                (['directories', 'duplicates', '--help'],
                 'usage: erawan directories duplicates'),
                (['r2', 'create-bucket', '--help'],
                 'usage: erawan r2 create-bucket')):
            with self.subTest(args=args):
                result = subprocess.run([str(CLI), *args], capture_output=True,
                                        text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(usage, result.stdout)
        old = subprocess.run([str(CLI), 'run', '--help'], capture_output=True,
                             text=True, check=False)
        self.assertEqual(old.returncode, 2)
        self.assertIn('Unknown command: run', old.stderr)
        old_group = subprocess.run([str(CLI), 'folders', 'compare'],
                                   capture_output=True, text=True, check=False)
        self.assertEqual(old_group.returncode, 2)


if __name__ == '__main__':
    unittest.main()


class InterruptTests(unittest.TestCase):
    def test_ctrl_c_in_any_command_exits_130_without_a_traceback(self):
        program = (
            'import runpy, sys\n'
            'real = runpy.run_path\n'
            'def interrupted(path, **kwargs):\n'
            '    raise KeyboardInterrupt\n'
            f'sys.argv = [{str(CLI)!r}, "backup", "status"]\n'
            'namespace = real(sys.argv[0])\n'
            'runpy.run_path = interrupted\n'
            'sys.exit(namespace["main"]())\n')
        result = subprocess.run(['python3', '-c', program], capture_output=True,
                                text=True, check=False)
        self.assertEqual(result.returncode, 130, result.stderr)
        self.assertIn('Cancelled.', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
