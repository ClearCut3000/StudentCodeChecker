import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path

from studentcheck.ai import parse_patch, sparse_grammar, system_prompt, validate
from studentcheck.ai_review import review_answer, review_instruction
from studentcheck.cpp import CppProfile
from studentcheck.languages import CPP, PYTHON, profile_from_dict
from studentcheck.profile import Profile

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QPushButton
except ModuleNotFoundError:
    QApplication = None


class CppAssistantTests(unittest.TestCase):
    def test_keyword_macro_is_an_individual_cpp_setting(self):
        base = CppProfile()
        proposal = parse_patch({"keyword_macro": False}, CPP)
        result = review_answer(proposal, "Отключи проверку #define int", CPP, base)
        self.assertEqual(set(base.enabled) - set(validate(base, result).after.enabled), {"CPPBUG003"})
        self.assertEqual(review_answer(proposal, "Разреши пустой catch", CPP, base)["status"], "clarify")

    def test_sparse_patch_updates_only_one_cpp_setting(self):
        base = CppProfile()
        p = validate(base, parse_patch({"max_params": 5}, CPP))
        self.assertEqual(p.after, replace(base, max_params=5))
        self.assertEqual(p.changes(), ["CPPHEU001 · Параметров — 4 → 5"])

    def test_language_isolation_in_both_directions(self):
        for base, foreign in ((CppProfile(), parse_patch({"max_params": 5}, PYTHON)),
                              (Profile(), parse_patch({"empty_catch": False}, CPP))):
            with self.assertRaises(ValueError):
                validate(base, foreign)
        with self.assertRaises(ValueError):
            parse_patch({"public_docstrings": True}, CPP)
        self.assertNotIn("max_line_length", sparse_grammar(CPP) + system_prompt(CPP))
        self.assertNotIn("empty_catch", sparse_grammar(PYTHON) + system_prompt(PYTHON))
        with self.assertRaises(ValueError):
            profile_from_dict({**CppProfile().as_dict(), "language": "csharp"})

    def test_mixed_unsupported_and_zero_limits(self):
        for text in ("Убери предупреждение goto и ищи утечки памяти", "Маркируй методы без параметров"):
            raw = review_instruction(text, CPP)
            self.assertEqual((raw["status"],raw["edits"]), ("unsupported",[]))
            self.assertEqual(validate(CppProfile(), raw).after, CppProfile())
        zero = review_instruction("Максимум параметров 0", CPP)
        self.assertEqual(zero["edits"][0]["rule"], "CPPHEU001")
        self.assertEqual(validate(CppProfile(), zero).after.max_params, 0)
        unsolicited = review_answer(zero, "Проверь сигнатуры", CPP, CppProfile())
        self.assertEqual(unsolicited["status"], "clarify")

    def test_rejects_extra_settings_atomically(self):
        base = CppProfile()
        raw = parse_patch({"goto_statement":False,"max_params":2}, CPP)
        result = review_answer(raw, "Отключи goto", CPP, base)
        self.assertEqual(result["status"], "clarify")
        self.assertEqual(validate(base, result).after, base)
        no_change = review_instruction("Ничего не меняй.", CPP)
        self.assertEqual(validate(base, no_change).changes(), [])

    def test_cli_restores_cpp_profile_and_guards_without_weights(self):
        result = subprocess.run([sys.executable,"-m","studentcheck.ai_cli","suggest","--weights","absent.gguf"],
                                input=json.dumps({"profile":CppProfile().as_dict(),"instruction":"Максимум параметров 0"}),
                                cwd=ROOT, text=True, capture_output=True, check=True)
        self.assertEqual(validate(CppProfile(), json.loads(result.stdout)).after.max_params, 0)


@unittest.skipUnless(QApplication, "Нужен PySide6")
class DialogTests(unittest.TestCase):
    def test_cpp_dialog_cancel_and_accept_from_main_window(self):
        from studentcheck.gui import MainWindow
        app = QApplication.instance() or QApplication([])
        w = MainWindow()
        errors = []
        try:
            w.language_picker.setCurrentIndex(w.language_picker.findData("cpp"))
            def inspect(apply):
                d = app.activeModalWidget()
                try:
                    self.assertIn("C++", d.windowTitle())
                    self.assertIsInstance(d.base, CppProfile)
                    d.show_answer(parse_patch({"empty_catch": False}, CPP))
                    self.assertEqual(d.pending.before, CppProfile())
                    self.assertIn("CPPBUG001", d.preview.toPlainText())
                    self.assertTrue(w.boxes["CPPBUG001"].isChecked())
                    if apply:
                        d.confirm()
                    else:
                        d.reject()
                except Exception as err:
                    errors.append(err)
                    d.reject()
            for apply in (False,True):
                QTimer.singleShot(5, lambda: inspect(apply))
                button = next(b for b in w.profile_panel.findChildren(QPushButton) if b.text()=="Настроить по описанию…")
                button.click()
                if errors: raise errors[0]
                self.assertEqual(w.boxes["CPPBUG001"].isChecked(), not apply)
            w.language_picker.setCurrentIndex(w.language_picker.findData("python"))
            self.assertEqual(w.current_profile(), Profile())
        finally:
            w.close()
            app.processEvents()
