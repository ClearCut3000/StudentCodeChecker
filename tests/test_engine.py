import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from studentcheck import Profile, analyze_path, analyze_source


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "example.py"


def codes(source, limit=4):
    return [x.code for x in analyze_source(source, profile=Profile(limit)).findings]


class CoreTests(unittest.TestCase):
    def test_acceptance(self):
        strict = analyze_path(EXAMPLE)
        relaxed = analyze_path(EXAMPLE, Profile(5))
        a, b = strict.files[0].findings, relaxed.files[0].findings
        self.assertEqual({x.code for x in a}, {"STY001", "BUG001", "HEU001"})
        self.assertEqual([x.line for x in a], [1, 1, 1])
        self.assertEqual(b, [x for x in a if x.code != "HEU001"])
        self.assertEqual(strict.as_dict(), analyze_path(EXAMPLE).as_dict())
        self.assertEqual(analyze_path(ROOT / "examples" / "fixed.py").exit_code, 0)

    def test_default_locations_and_kinds(self):
        source = "def f(a, /, b=(), c=[1], *,\n      d={}, e={1}, f=None): pass"
        issues = analyze_source(source, profile=Profile(6)).findings
        self.assertEqual([(x.line, x.code) for x in issues],
                         [(1, "BUG001"), (2, "BUG001"), (2, "BUG001")])
        for name, issue in zip(["c", "d", "e"], issues):
            self.assertIn(f" {name} ", issue.message)

    def test_arity_boundary_and_variadic_args(self):
        source = "async def read(a, /, b, *rest, c, **options): pass"
        self.assertEqual(codes(source, 4), ["HEU001"])
        self.assertEqual(codes(source, 5), [])

    def test_methods_and_scopes(self):
        source = ("class C:\n"
                  "    if True:\n"
                  "        def run(self, x): pass\n"
                  "    @classmethod\n"
                  "    def make(cls, x): pass\n"
                  "    @staticmethod\n"
                  "    def accept(self, x): pass\n"
                  "    def wrapper(self):\n"
                  "        def nested(self, x): pass\n"
                  "def ordinary(self, x): pass\n")
        self.assertEqual([i.line for i in analyze_source(source, profile=Profile(1)).findings],
                         [7, 9, 10])

    def test_naming_language_and_async(self):
        self.assertEqual(codes("async def ReadData(): pass"), ["STY001"])
        self.assertEqual(codes("def Ёлка(): pass\ndef _read_data_2(): pass"), [])

    def test_syntax_and_context(self):
        for source in ["def incomplete(", "return 7"]:
            with self.subTest(source=source):
                self.assertEqual(codes(source), ["SYN001"])

    def test_folder_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "project").mkdir()
            (folder / "project" / "valid.py").write_bytes(EXAMPLE.read_bytes())
            (folder / "bad.py").write_text("def f(:", encoding="utf-8")
            for name in [".git", "venv", "__pycache__", "custom_env"]:
                child = folder / name
                child.mkdir()
                (child / "hidden.py").write_bytes(EXAMPLE.read_bytes())
            (folder / "custom_env" / "pyvenv.cfg").touch()
            report = analyze_path(folder)
            self.assertEqual([f.path for f in report.files], ["bad.py", "project/valid.py"])
            self.assertEqual(report.finding_count, 4)
            self.assertEqual(report.exit_code, 1)

    def test_source_is_never_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "executed"
            source = f"from pathlib import Path\nPath({str(marker)!r}).touch()\nraise AssertionError"
            file = marker.with_suffix(".py")
            file.write_text(source, encoding="utf-8")
            self.assertEqual(analyze_path(file).exit_code, 0)
            self.assertFalse(marker.exists())

    def test_encoding_and_unreadable_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sample = folder / "sample.py"
            sample.write_bytes("# coding: cp1251\n# Пример\ndef Example(): pass".encode("cp1251"))
            self.assertEqual(analyze_path(sample).files[0].findings[0].line, 3)
            (folder / "broken.py").write_bytes(b"# coding: XXX-invalid\n")
            report = analyze_path(folder)
            self.assertEqual(report.exit_code, 2)
            self.assertEqual([f.findings[0].code for f in report.files], ["IO001", "STY001"])

    def test_cli_json_and_errors(self):
        def run(*args):
            return subprocess.run([sys.executable, "-m", "studentcheck", *args],
                                  cwd=ROOT, capture_output=True, text=True)
        result = run(str(EXAMPLE), "--max-params", "5", "--json")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["finding_count"], 2)
        self.assertEqual(run("examples/fixed.py").returncode, 0)
        with tempfile.TemporaryDirectory() as tmp:
            for path in [tmp, str(Path(tmp) / "missing.py")]:
                result = run(path, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertTrue(json.loads(result.stdout)["input_errors"])
        self.assertEqual(run(str(EXAMPLE), "--max-params", "-1").returncode, 2)
