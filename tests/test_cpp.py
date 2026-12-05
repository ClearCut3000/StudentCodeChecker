import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studentcheck import Profile, analyze_path, analyze_source
from studentcheck.cpp import CppProfile, CPP_RULES
from studentcheck.export import load_profile, save_profile, html_report
from studentcheck.languages import CPP, PYTHON
from studentcheck.clang_ast import bindings

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
except ModuleNotFoundError:
    QApplication = None

def cli(*args):
    return subprocess.run([sys.executable, "-m", "studentcheck", *args], cwd=ROOT, capture_output=True, text=True)


class CppProfileTests(unittest.TestCase):
    def test_legacy_and_cpp_profile_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "profile.json"
            chosen = CppProfile(("CPPHEU001",), 0)
            save_profile(file, chosen)
            self.assertEqual(load_profile(file), chosen)
            with self.assertRaises(ValueError):
                Profile.from_dict(chosen.as_dict())
            for invalid in ({"enabled": ["HEU001"]}, {"language": "csharp"}, {"max_params": True}):
                with self.assertRaises(ValueError):
                    CppProfile.from_dict({**chosen.as_dict(), **invalid})
        self.assertEqual(load_profile(ROOT/"demo/course-v1.json"), Profile.preset("course"))
        self.assertFalse(CPP.matches(Path("main.c")))
        self.assertTrue(CPP.matches(Path("main.C")))

    def test_separate_catalogs_and_cli_mismatch(self):
        rules = cli("--language", "cpp", "--list-rules", "--json")
        self.assertEqual(json.loads(rules.stdout), CPP.catalog())
        self.assertTrue(all(r["language"] == "cpp" for r in CPP.catalog()["rules"]))
        self.assertEqual(len(PYTHON.catalog()["rules"]), 10)
        self.assertEqual(cli("examples/example.cpp", "--pep").returncode, 2)
        self.assertEqual(cli("examples/example.cpp", "--profile", "demo/course-v1.json").returncode, 2)

    def test_missing_parser_reports_error(self):
        with patch("studentcheck.clang_ast.bindings", side_effect=OSError("libclang недоступен")):
            report = analyze_path(ROOT/"examples/example.cpp")
            self.assertEqual(report.exit_code, 2)
            self.assertEqual(report.files[0].parse_status, "unavailable")
            self.assertEqual(report.files[0].skipped_rules, report.profile.enabled)
            self.assertIn("libclang", report.files[0].findings[0].message)
            self.assertEqual(analyze_path(ROOT/"examples/fixed.py").finding_count, 0)


class CppAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            bindings()
        except OSError as err:
            raise unittest.SkipTest(str(err))

    def test_full_demo_and_boundary(self):
        result = analyze_path(ROOT/"examples/example.cpp")
        self.assertEqual([(f.code, f.line) for f in result.files[0].findings],
                         [("CPPHEU001", 2), ("CPPBUG002", 3), ("CPPBUG001", 6), ("CPPSTY001", 8)])
        self.assertEqual(analyze_path(ROOT/"examples/example.cpp", CppProfile(max_params=5)).finding_count, 3)
        self.assertEqual(analyze_path(ROOT/"examples/fixed.cpp").exit_code, 0)

    def test_excludes_comments_raw_strings_inactive_code_and_nonempty_bodies(self):
        code = '''void f() {
            const char* text = R"tag(while(x); catch(...){} goto end;)tag";
            // goto again;
            #if 0
            goto absent;
            #endif
            for (int i=0; i<2; ++i) {}
            try {} catch (...) { throw; }
        }'''
        self.assertEqual(analyze_source(code, "student.cc").findings, [])

    def test_templates_methods_prototypes_and_named_default_arguments(self):
        code = """template<class T> int f(T a, T b) {return 0;}
                  struct A {int sum(int x, int y=2){return x+y;}};
                  int forward(int, int, int);
                  int g(void) {return 1;}"""
        p = CppProfile(enabled=("CPPHEU001",), max_params=1)
        result = analyze_source(code, "input.hpp", p)
        self.assertEqual([(f.code, f.line) for f in result.findings], [("CPPHEU001", 1), ("CPPHEU001", 2)])

    def test_errors_survive_empty_profile(self):
        result = analyze_source("int main( {", "work.cpp", CppProfile(enabled=()))
        self.assertTrue(result.findings)
        self.assertEqual({f.code for f in result.findings}, {"CPPDIAG"})
        self.assertEqual((result.parse_status, result.skipped_rules), ("partial", ()))

    def test_keyword_macro_only_on_active_definitions_in_main_file(self):
        code = '''// #define float xxx
/* #define break y */
const char* s = R"delim(
#define else false
)delim";
#define ORDINARY int
#if 0
#define char short
#endif
%: define /* comment */ static_assert(x, y)
#define \\
  int long
#undef int
#define Final 1
'''
        result = analyze_source(code, "macros.cpp")
        self.assertEqual(result.parse_status, "complete")
        self.assertEqual([(f.code, f.line) for f in result.findings], [("CPPBUG003", 10), ("CPPBUG003", 12)])
        with tempfile.TemporaryDirectory() as tmp:
            header = Path(tmp) / "helper.hpp"
            header.write_text("#define short long\n", encoding="utf-8")
            target = Path(tmp) / "unit.cpp"
            target.write_text('#include "helper.hpp"\n', encoding="utf-8")
            self.assertEqual(analyze_path(target).finding_count, 0)
            self.assertEqual(analyze_path(header).finding_count, 1)

    def test_missing_include_keeps_macro_and_skips_only_enabled_ast_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "input.cpp"
            code = '#include "absent_student_test.hpp"\nvoid f(){while(true);}\n#define int long\n'
            target.write_text(code, encoding="utf-8")
            profile = CppProfile(("CPPBUG002", "CPPBUG003"))
            report = analyze_path(target, profile)
            file = report.files[0]
            self.assertEqual([(f.code, f.line) for f in file.findings], [("CPPDIAG", 1), ("CPPBUG003", 3)])
            self.assertEqual((file.parse_status, file.skipped_rules), ("partial", ("CPPBUG002",)))
            self.assertIn(file.parse_notice, html_report(report))
            self.assertIn("Разбор C++ прерван", cli(str(target)).stdout)
            data = json.loads(cli(str(target), "--json").stdout)
            self.assertEqual(data["files"][0]["parse_status"], "partial")
            self.assertNotIn("CPPBUG003", data["files"][0]["skipped_rules"])
            old = CppProfile(("CPPBUG002",))
            self.assertEqual([f.code for f in analyze_path(target, old).files[0].findings], ["CPPDIAG"])
            target.write_text(code.replace('#include "absent_student_test.hpp"', "#include <cstdint>"), encoding="utf-8")
            file = analyze_path(target, profile).files[0]
            self.assertEqual((file.parse_status, file.skipped_rules), ("complete", ()))
            self.assertEqual([f.code for f in file.findings], ["CPPBUG002", "CPPBUG003"])

    def test_folder_headers_and_main_file_locations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"helper.hpp").write_text("#pragma once\ninline void f(int n){while(n--);}", encoding="utf-8")
            (root/"unit.cpp").write_text('#include "helper.hpp"\n#include <vector>\nint g(){std::vector<int> v; return v.size();}', encoding="utf-8")
            (root/"broken.cc").write_text("int b = ;", encoding="utf-8")
            (root/"ok.py").write_text("x = 2", encoding="utf-8")
            r = analyze_path(root, CppProfile())
            by_name = {f.path: [i.code for i in f.findings] for f in r.files}
            self.assertEqual(by_name, {"broken.cc": ["CPPDIAG"], "helper.hpp": ["CPPBUG002"], "unit.cpp": []})
            self.assertEqual([f.path for f in analyze_path(root).files], ["ok.py"])
            self.assertIn("C++", html_report(r))

    def test_report_cli_and_individual_rule_toggle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"cpp.json"
            save_profile(path, CppProfile(("CPPBUG002",)))
            r = cli("examples", "--profile", str(path), "--json")
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertEqual((payload["language"], payload["file_count"], payload["finding_count"]), ("cpp", 2, 1))


@unittest.skipUnless(QApplication, "Требуется PySide6")
class CppGuiTests(unittest.TestCase):
    def test_partial_parse_visible_in_folder_and_cleared_on_next_run(self):
        from studentcheck.gui import MainWindow
        try:
            bindings()
        except OSError as err:
            self.skipTest(str(err))
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                broken = folder / "broken.cpp"
                broken.write_text('#include "absent_student_test.hpp"\n#define int long\n')
                clean = folder / "ok.cpp"
                clean.write_text("int main() {}\n")
                window.language_picker.setCurrentIndex(window.language_picker.findData("cpp"))
                for path in (broken, folder, clean):
                    window.set_target(path)
                    window.start_check()
                    for _ in range(500):
                        if window.worker is None:
                            break
                        QTest.qWait(10)
                    self.assertIsNone(window.worker)
                    if path == clean:
                        self.assertNotIn("Неполный", window.summary.text())
                        self.assertEqual(window.model.rowCount(), 0)
                    else:
                        self.assertEqual(window.model.rowCount(), 2)
                        self.assertIn("Неполный разбор: 1", window.summary.text())
                        window.table.selectRow(1)
                        self.assertIn("Разбор C++ прерван", window.hint.text())
                        self.assertIn("CPPBUG003", window.boxes)
        finally:
            window.close()
            app.processEvents()

    def test_switch_languages_and_run_each_demo(self):
        from studentcheck.gui import MainWindow
        try:
            bindings()
        except OSError as err:
            self.skipTest(str(err))
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        try:
            window.limits["max_params"].setValue(8)
            window.set_target(ROOT/"examples/example.cpp")
            self.assertEqual(window.language, CPP)
            self.assertEqual(set(window.boxes), set(CPP_RULES))
            window.open_example()
            for language, expected in ((CPP, 4), (PYTHON, 2)):
                window.language_picker.setCurrentIndex(window.language_picker.findData(language.key))
                window.open_example()
                window.start_check()
                for _ in range(500):
                    if window.worker is None:
                        break
                    QTest.qWait(10)
                self.assertIsNone(window.worker)
                self.assertEqual(window.report.finding_count, expected)
                self.assertEqual(window.report.profile.language, language.key)
            self.assertEqual(window.limits["max_params"].value(), 8)
            window.language_picker.setCurrentIndex(window.language_picker.findData("cpp"))
            self.assertEqual(window.limits["max_params"].value(), 4)
        finally:
            window.close()
            app.processEvents()
