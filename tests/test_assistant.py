import hashlib
import io
import json
import os
import tempfile
import unittest
from concurrent.futures import CancelledError
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from studentcheck.ai import distinct, instruction_text, parse_patch, validate
from studentcheck.ai_cli import benchmark
from studentcheck.ai_models import Model, install_model, verify
from studentcheck.profile import Profile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QDialog
    from studentcheck.ai_gui import AssistantDialog
except ModuleNotFoundError:
    QApplication = None


class AssistantTests(unittest.TestCase):
    def test_sparse_threshold_changes_only_one_setting(self):
        original = Profile()
        result = validate(original, parse_patch({"max_params": 9}))
        self.assertEqual(original.max_params, 4)
        self.assertEqual(result.after, Profile(max_params=9))
        self.assertIn("4 → 9", result.changes()[0])

    def test_only_selection_retains_thresholds(self):
        base = Profile.preset("pep")
        candidate = validate(base, parse_patch({"only": ["mutable_defaults", "max_prose_length"]})).after
        self.assertEqual(set(candidate.enabled), {"BUG001", "STY005"})
        self.assertEqual(candidate.max_line_length, base.max_line_length)

    def test_unsupported_and_clarification_do_not_apply(self):
        base = Profile()
        for state in ("clarify", "unsupported"):
            result = validate(base, parse_patch({state: "Какой предел?"}))
            self.assertEqual(result.after, base)
            self.assertEqual(result.changes(), [])
            with self.assertRaises(ValueError):
                parse_patch({state: "Причина", "function_names": False})

    def test_invalid_responses(self):
        for data in ({"unknown": 7}, {"public_docstrings": 2}, {"max_params": -1}, {"max_line_length": 0},
                     {"max_depth": 2**32}, {"max_prose_length": "90"}, {"only": ["invalid"]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate(Profile(), parse_patch(data))
        with self.assertRaises(ValueError):
            json.loads('{"max_params":2,"max_params":3}', object_pairs_hook=distinct)
        for text in (" ", "x" * 701, "<|im_end|>"):
            with self.assertRaises(ValueError):
                instruction_text(text)

    def test_wrong_output_cannot_corrupt_installed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            spec = Model("test", "test", "a", "test.gguf", 3, hashlib.sha256(b"abc").hexdigest())
            target = directory / spec.filename
            target.write_bytes(b"old")
            for source in (b"xxx", b"a", b"thousand"):
                with self.assertRaises(ValueError):
                    install_model(spec, directory, opener=lambda *a, **kw: io.BytesIO(source))
                self.assertEqual(target.read_bytes(), b"old")
                self.assertEqual(list(directory.glob("*.part")), [])
            with self.assertRaises(CancelledError):
                install_model(spec, directory, opener=lambda *a, **kw: io.BytesIO(b"abc"), cancelled=lambda: True)
            self.assertEqual(target.read_bytes(), b"old")
            install_model(spec, directory, opener=lambda *a, **kw: io.BytesIO(b"abc"))
            verify(target, spec)
            install_model(spec, directory, opener=lambda *a, **kw: self.fail("Лишний сетевой запрос"))

    def test_benchmark_scores_status_and_complete_profile(self):
        base = Profile()
        inputs = {"instruction": "Запрос", "profile": base.as_dict()}
        case = {"id": "probe", "input": inputs, "expected": {
            "status": "propose", "profile_after_confirmation": Profile(max_params=7).as_dict()}}
        class WrongModel:
            def request(self, profile, instruction):
                assert profile == base and instruction == inputs["instruction"]
                return parse_patch({"max_params": 6})
        with redirect_stderr(io.StringIO()):
            result = benchmark(WrongModel(), [case])
        self.assertEqual(result["status_ok"], 1)
        self.assertEqual(result["exact"], 0)


@unittest.skipUnless(QApplication, "Требуется PySide6")
class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_confirm_and_invalidate(self):
        with tempfile.TemporaryDirectory() as tmp, patch("studentcheck.ai_gui.model_dir", return_value=Path(tmp)):
            dialog = AssistantDialog(Profile())
            self.assertFalse(dialog.apply.isEnabled())
            dialog.show_answer(parse_patch({"max_params": 7}))
            self.assertTrue(dialog.apply.isEnabled())
            self.assertIn("4 → 7", dialog.preview.toPlainText())
            self.assertEqual(dialog.base.max_params, 4)
            dialog.input.setPlainText("Другая инструкция")
            self.assertFalse(dialog.apply.isEnabled())
            self.assertIsNone(dialog.pending)
            dialog.show_answer(parse_patch({"clarify": "Какой предел?"}))
            self.assertFalse(dialog.apply.isEnabled())
            dialog.show_answer(parse_patch({"max_params": 6}))
            dialog.confirm()
            self.assertEqual(dialog.result(),
                             QDialog.DialogCode.Accepted)
            self.assertEqual(dialog.pending.after.max_params, 6)
            dialog.deleteLater()
