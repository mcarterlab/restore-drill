"""The demo is the first thing a stranger runs, so it is also a test.

Every scenario in it asserts its own outcome: if a deliberate fault ever passes,
the demo returns non-zero. This keeps that promise honest as the code changes.
"""
import contextlib
import io
import unittest

from restore_drill import demo


class DemoTest(unittest.TestCase):
    def test_demo_every_scenario_behaves_as_designed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = demo.run()
        text = out.getvalue()
        self.assertEqual(rc, 0, text[-2000:])
        self.assertIn("5/5 scenarios behaved as designed", text)
        self.assertEqual(text.count("DRILL-PASS"), 3)      # two destinations, plus drift
        self.assertEqual(text.count("DRILL-FAIL"), 3)      # three deliberate faults

    def test_demo_output_keeps_one_line_per_check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            demo.run()
        for line in out.getvalue().splitlines():
            self.assertLess(len(line), 400, line)


if __name__ == "__main__":
    unittest.main()
