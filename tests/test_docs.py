"""The README is a claim about the code, so it gets tested like one.

Every assertion here caught a real drift at least once: the test count, the
sample log lines, the flags, the defaults. A doc that lies is worse than no doc,
and a portfolio repo is read at the README before it is read at the code.
"""
import os
import re
import unittest

from restore_drill import cli, crypto, snapshot, verify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
README = os.path.join(ROOT, "README.md")

def _readme():
    with open(README, encoding="utf-8") as f:
        return f.read()

def _parser_flags():
    p = cli.build_parser()
    flags = set()
    for action in p._actions:
        flags.update(action.option_strings)
    for sub in p._subparsers._group_actions[0].choices.values():
        for action in sub._actions:
            flags.update(action.option_strings)
    return {f for f in flags if f not in ("-h", "--help")}

class ReadmeTest(unittest.TestCase):
    def test_every_flag_in_the_readme_exists(self):
        documented = set(re.findall(r"--[a-z][a-z-]+", _readme()))
        unknown = sorted(documented - _parser_flags())
        self.assertEqual(unknown, [], "README documents flags the parser does not accept")

    def test_every_parser_flag_is_documented(self):
        undocumented = sorted(f for f in _parser_flags()
                              if f not in _readme())
        self.assertEqual(undocumented, [], "flags exist that the README never mentions")

    def test_the_claimed_test_count_is_the_real_one(self):
        claims = {int(n) for n in re.findall(r"(\d+) tests", _readme())}
        actual = unittest.defaultTestLoader.discover(
            os.path.dirname(os.path.abspath(__file__)),
            top_level_dir=ROOT).countTestCases()
        self.assertEqual(claims, {actual},
                         "README claims %s tests; the suite has %d" % (sorted(claims), actual))

    def test_documented_defaults_match_the_code(self):
        text = _readme()
        self.assertEqual(snapshot.DEFAULT_KEEP, 20)
        self.assertIn("default 20", text)
        self.assertEqual(verify.DEFAULT_LIVE_MODE, "drift")
        self.assertIn("(default)", text)
        self.assertEqual(crypto.ITERATIONS, 200000)
        self.assertIn("PBKDF2 200k", text)

    def test_the_documented_exit_codes_match_the_constants(self):
        text = _readme()
        self.assertEqual((cli.EXIT_OK, cli.EXIT_DRILL, cli.EXIT_USAGE, cli.EXIT_SNAPSHOT),
                         (0, 1, 2, 3))
        table = text[text.index("| code | meaning |"):text.index("A scheduled run")]
        self.assertIn("| 0 |", table)
        self.assertIn("| 1 |", table)
        self.assertIn("| 2 |", table)
        self.assertIn("| 3 |", table)

    def test_sample_log_lines_have_the_shape_the_code_prints(self):
        """The samples must be reproducible, not decorative."""
        import tempfile
        from restore_drill import synth

        tmp = tempfile.mkdtemp()
        db = synth.make_db(os.path.join(tmp, "app.db"), rows=(3, 7))
        files = synth.make_files(os.path.join(tmp, "files"), count=2)
        key = os.path.join(tmp, "key")
        snap_rep = snapshot.snapshot(db, os.path.join(tmp, "dest"), files_dir=files,
                                     key=key, allow_same_device=True)
        drill_rep = verify.verify(os.path.join(tmp, "dest"), live_db=db,
                                  live_files=files, key=key)

        def keys(line):
            return [k for k, _v in re.findall(r"(\w+)=([^\s]+)", line)
                    if k != "warning"]

        text = _readme()
        doc_snapshot = [l for l in text.splitlines() if l.startswith("SNAPSHOT-OK")]
        doc_drill = [l for l in text.splitlines() if l.startswith("DRILL-PASS")]
        self.assertTrue(doc_snapshot and doc_drill)
        for line in doc_snapshot:
            self.assertEqual(keys(line), keys(snapshot.summary_line(snap_rep)), line)
        for line in doc_drill:
            self.assertEqual(keys(line), keys(verify.summary_line(drill_rep)), line)

    def test_the_strip_and_the_page_match_the_captured_run(self):
        """The image is generated, so it cannot drift into being a lie."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "render_docs", os.path.join(ROOT, "tools", "render_docs.py"))
        render = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(render)
        run = render.load()
        with open(os.path.join(ROOT, "docs", "strip.svg"), encoding="utf-8") as f:
            committed_strip = f.read()
        with open(os.path.join(ROOT, "docs", "index.html"), encoding="utf-8") as f:
            committed_page = f.read()
        self.assertEqual(committed_strip, render.strip_svg(run),
                         "docs/strip.svg is stale - re-run tools/capture_demo.py + "
                         "tools/render_docs.py")
        self.assertEqual(committed_page, render.page_html(run),
                         "docs/index.html is stale - re-run the renderers")

    def test_the_readme_points_at_an_artifact_that_exists(self):
        text = _readme()
        for name in ("docs/strip.svg", "docs/index.html", "docs/runs/latest.json"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, name)), name)
        self.assertIn("docs/strip.svg", text)

    def test_the_readme_check_numbers_match_the_drill(self):
        """Every check number in the prose is derived from the captured run, so a new
        check cannot leave 'seven checks' and 'check 6' behind."""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "render_docs_nums", os.path.join(ROOT, "tools", "render_docs.py"))
        render = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(render)
        run = render.load()
        total = len(run["checks"])
        words = {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
                 8: "eight", 9: "nine", 10: "ten"}
        text = _readme()

        self.assertIn("## The %s checks" % words[total], text)
        for n, word in words.items():
            if n != total:
                self.assertNotIn("%s checks" % word, text,
                                 "README still says '%s checks' but the drill has %d"
                                 % (word, total))

        layout = [l for l in text.splitlines() if "verify.py" in l]
        self.assertTrue(layout, "the Layout section no longer lists verify.py")
        for line in layout:
            self.assertIn(words[total], line, "layout line is stale: %r" % line)

        faq = os.path.join(ROOT, "docs", "FAQ.md")
        self.assertTrue(os.path.isfile(faq), "docs/FAQ.md is missing")
        with open(faq, encoding="utf-8") as f:
            faq_text = f.read()
        self.assertIn("docs/FAQ.md", text, "the README does not point at the FAQ")
        flat = " ".join((text + " " + faq_text).split())  # prose wraps; numbers still count
        named = {int(n) for n in re.findall(r"check (\d+)", flat)}
        self.assertTrue(named, "the README never names a check number")
        self.assertTrue(max(named) <= total,
                        "README names check %d but the drill has %d" % (max(named), total))
        live = [i for i, c in enumerate(run["checks"], 1)
                if c["name"].startswith("live database")][0]
        self.assertIn(live, named, "the live comparison check (%d) is not named where the "
                                   "README explains it" % live)

    def test_the_declared_version_matches_pyproject(self):
        import restore_drill
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            pyproject = f.read()
        declared = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
        self.assertEqual(restore_drill.__version__, declared)

if __name__ == "__main__":
    unittest.main()
