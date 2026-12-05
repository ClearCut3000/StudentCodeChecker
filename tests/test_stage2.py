import json
import tempfile
import unittest
from concurrent.futures import CancelledError
from pathlib import Path

from studentcheck import Profile, analyze_source, analyze_path
from studentcheck.export import html_report, load_profile, save_profile
from studentcheck.profile import PROFILE_VERSION
from studentcheck.model import ENGINE_VERSION
from studentcheck.registry import COURSE, preset_codes

ROOT = Path(__file__).resolve().parents[1]


def findings(src, code, **opts):
    return [(f.code, f.line) for f in analyze_source(src, profile=Profile(enabled=(code,), **opts)).findings]


class NewRules(unittest.TestCase):
    def test_length_unicode_and_boundary(self):
        self.assertEqual(findings("#ёж  \r\n#12345\r\n", "STY002", max_line_length=5), [("STY002", 2)])

    def test_public_docs(self):
        src = ('async def empty():\n    """   """\n'
               'def documented():\n    """Описание."""\n    def nested(): pass\n'
               'class C:\n    def method(self): pass\ndef _private(): pass\n')
        self.assertEqual(findings(src, "STY003"), [("STY003", 1)])

    def test_bare_except(self):
        self.assertEqual(findings("try: pass\nexcept ValueError: pass\nexcept: pass", "BUG002"),
                         [("BUG002", 3)])

    def test_unused_compare(self):
        src = "def f(x):\n    x == 2\n    if x < 2: pass\n    assert x == 2\n    return x > 1"
        self.assertEqual(findings(src, "BUG003"), [("BUG003", 2)])

    def test_elif_else_nested_if_and_nested_function(self):
        src = ("def f(x):\n    if x: pass\n    elif x == 1: pass\n"
               "    else:\n        if x == 2:\n            def g():\n                if x: pass\n")
        self.assertEqual(findings(src, "HEU002", max_depth=1), [("HEU002", 5)])
        self.assertEqual(findings(src, "HEU002", max_depth=2), [])

    def test_loop_else_and_async(self):
        src = "async def f(xs):\n    async for x in xs:\n        while x: break\n    else:\n        if xs: pass"
        self.assertEqual(findings(src,"HEU002",max_depth=1), [("HEU002",3)])

    def test_full_example(self):
        report = analyze_path(ROOT/"examples/full_check.py", Profile.preset(COURSE))
        self.assertCountEqual([i.code for i in report.files[0].findings], preset_codes(COURSE))

    def test_profile_versions_validation_and_io(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td)/"profile.json"
            profile = Profile(5, max_depth=1, enabled=("HEU001", "BUG002"))
            save_profile(f, profile)
            self.assertEqual(load_profile(f), profile)
            self.assertEqual(Profile.from_dict({"max_params": 4}), Profile())
            for change in [{"enabled":["XXX"]}, {"profile_version":PROFILE_VERSION + 1}, {"max_params":True}, {"extra":1}]:
                f.write_text(json.dumps({**profile.as_dict(), **change}),encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_profile(f)

    def test_html_matches_report_and_escapes_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder)/"student.py"
            f.write_text("def Demo(): pass",encoding="utf-8")
            report = analyze_path(f)
            report.files[0].path = "<demo>.py"
            html = html_report(report)
            for text in ("Строка 1", "STY001", report.profile.fingerprint, "&lt;demo&gt;.py", ENGINE_VERSION):
                self.assertIn(text, html)
            self.assertNotIn("<demo>", html)

    def test_empty_profile_keeps_parser(self):
        self.assertEqual(analyze_source("def A(x=[]): pass", profile=Profile(enabled=())).findings, [])
        self.assertEqual(analyze_source("def A(:",profile=Profile(enabled=())).findings[0].code,"SYN001")

    def test_cancel_between_files(self):
        with self.assertRaises(CancelledError):
            analyze_path(ROOT/"examples",cancelled=lambda: True)
