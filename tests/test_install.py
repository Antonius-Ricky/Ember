import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import install


@unittest.skipUnless(sys.platform == "win32", "Ember.exe is Windows only")
class HostTests(unittest.TestCase):
    def test_built_program_is_named_ember_and_runs_python(self):
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder, "Ember.exe")
            problem = install.build(program)
            if problem and "not found" in problem:
                self.skipTest(problem)
            self.assertIsNone(problem)
            output = Path(folder, "out.txt")
            code = ("import sys, sqlite3; open(sys.argv[1], 'w', encoding='utf-8')"
                    ".write(sys.executable + '|' + sys.base_prefix); sys.exit(3)")
            done = subprocess.run([str(program), "-c", code, str(output)], timeout=60)
            self.assertEqual(done.returncode, 3)
            executable, prefix = output.read_text(encoding="utf-8").split("|")
            self.assertEqual(Path(executable).name, "Ember.exe")
            self.assertEqual(Path(prefix), Path(sys.base_prefix))


if __name__ == "__main__":
    unittest.main()
