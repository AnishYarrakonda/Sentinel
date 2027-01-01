"""Runs the tests for the page that controls our Claudes (claude_control/).

They are written in JavaScript, like the program they test, so this file starts
them with Node. They use a pretend Google Sheet. Nothing reaches Google.
"""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

TESTS = Path(__file__).parent / "claude_control" / "code_test.js"
NODE = shutil.which("node")


class ClaudeControlTest(unittest.TestCase):
    def test_the_real_code_on_a_pretend_sheet(self):
        if NODE is None:
            if os.environ.get("CI"):
                self.fail("Node is missing, so the claude_control tests didn't run.")
            self.skipTest("Node isn't on this computer. GitHub runs these tests.")
        run = subprocess.run([NODE, "--test", "--test-reporter=tap", str(TESTS)],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        passed = re.search(r"^# pass (\d+)", run.stdout, re.M)
        self.assertTrue(passed and int(passed.group(1)) >= 22, run.stdout)


if __name__ == "__main__":
    unittest.main()
