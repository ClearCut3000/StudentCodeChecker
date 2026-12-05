from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import unittest

from studentcheck import Profile, analyze_source
from studentcheck.export import catalog_html
from studentcheck.registry import ALL, COMMUNITY, COURSE, REGISTRY, build_registry, catalog

ROOT = Path(__file__).resolve().parents[1]


def issues(src, profile):
    return analyze_source(src, profile=profile).findings


def codes(src, profile):
    return [item.code for item in issues(src, profile)]


class RegistryTests(unittest.TestCase):
    def test_import_compatibility(self):
        # Форма реального профиля из архива 0.2.
        old = json.loads((ROOT / "demo" / "course-v1.json").read_text())
        migrated = Profile.from_dict(old)
        self.assertEqual(migrated, Profile.preset(COURSE))
        self.assertEqual(len(migrated.enabled), 8)
        self.assertEqual(migrated.max_line_length, 100)
        self.assertEqual(Profile.from_dict(migrated.as_dict()), migrated)
        self.assertEqual(replace(Profile(5, 80, 2), max_params=4).max_line_length, 80)

    def test_catalog_hooks_and_consumers(self):
        with self.assertRaises(ValueError):
            build_registry([REGISTRY["BUG001"]]*2)
        data = catalog()
        self.assertEqual(len(data["rules"]), 10)
        self.assertEqual(set(Profile.preset(ALL).enabled), set(REGISTRY))
        for rule in data["rules"]:
            self.assertTrue(rule["scope"] and rule["basis"])
            self.assertIn(rule["id"], catalog_html())
            self.assertTrue(callable(REGISTRY[rule["id"]].check))
        run = subprocess.run([sys.executable, "-m", "studentcheck", "--list-rules", "--json"],
                             cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(run.stdout), data)

    def test_community_excludes_course_limits(self):
        p = Profile.preset(COMMUNITY)
        self.assertEqual(len(p.enabled), 6)
        self.assertTrue(all(REGISTRY[code].basis.startswith("PEP ") for code in p.enabled))
        self.assertFalse({"HEU001", "HEU002", "BUG001", "BUG003"}.intersection(p.enabled))

    def test_line_limit_and_prose_boundary(self):
        p = Profile.preset(COMMUNITY)
        for n, wanted in [(79, []), (80, ["STY002"])]:
            self.assertEqual(codes('s = "' + 'a' * (n-6) + '"', p), wanted)
        for n, wanted in [(72, []), (73, ["STY005"]), (80, ["STY005"])]:
            self.assertEqual(codes('#'+'я'*(n-1), p), wanted)
            self.assertEqual(codes('"""'+'я'*(n-6)+'"""', p), wanted)

    def test_prose_strings_and_inline_comment(self):
        p = Profile.preset(COMMUNITY)
        src = 'x = """\n#' + 'x'*74 + '\n"""'
        self.assertEqual(codes(src, p), [])
        self.assertEqual(codes('x = 1  #' + 'a'*67, p), [])
        self.assertEqual(codes('def f():\n    """Текст\n    '+ 'я'*69+'\n    """\n',p), ['STY005'])
        self.assertEqual(codes('#'+'я'*88, replace(p,max_line_length=60,max_prose_length=70)), ['STY002'])

    def test_imports(self):
        p = Profile.preset(COMMUNITY)
        self.assertEqual(codes("import os, sys\nfrom os import name, sep", p), ["STY004"])

    def test_shared_defaults_and_shadowing(self):
        p = Profile(enabled=("BUG001",))
        for expr in ["list()", "dict(a=1)", "set()", "[x for x in ()]"]:
            self.assertEqual(codes(f"def f(items={expr}): pass", p), ["BUG001"])
        for pre in ["list = tuple", "from helpers import list", "from helpers import *", "def list(): return ()"]:
            self.assertEqual(codes(pre + "\ndef f(items=list()): pass", p), [])
        self.assertEqual(codes("list = tuple\ndef f(items=[]): pass", p), ["BUG001"])

    def test_framework_method_advice(self):
        p = Profile(enabled=("STY001",))
        note, = issues("class Window(QWidget):\n    def closeEvent(self, e): pass", p)
        self.assertIn("Сохраните имя", note.hint)
        self.assertNotIn("Сохраните имя", issues("def AddStudent(): pass", p)[0].hint)

    def test_example(self):
        src = (ROOT/'examples/community_style.py').read_text()
        self.assertEqual(codes(src, Profile.preset(COMMUNITY)), ["STY004", "STY001", "STY003", "STY005"])
