import json
import subprocess
import sys
import unittest
from pathlib import Path

from studentcheck.ai import parse_patch, validate
from studentcheck.ai_review import review_answer, review_instruction
from studentcheck.profile import Profile
from studentcheck.engine import analyze_source


class ParameterIntentTests(unittest.TestCase):
    def test_zero_max_counts_user_parameters(self):
        code = """class Counter:
    def reset(self): pass
    def add(self, value): pass
    @classmethod
    def clear(cls): pass
    @staticmethod
    def empty(): pass
    @staticmethod
    def with_value(self): pass
"""
        findings = analyze_source(code, profile=Profile(enabled=("HEU001",), max_params=0)).findings
        self.assertEqual([(f.code, f.line) for f in findings], [("HEU001", 3), ("HEU001", 9)])

    def test_missing_check_never_proposes_a_patch(self):
        base = Profile.preset("all")
        for text in ("Маркируй методы без параметров", "Выделяй безаргументные методы.",
                     "Сообщай о функциях с нулём аргументов", "Помечай методы без явных параметров и снизь лимит длины строки"):
            with self.subTest(text=text):
                p = validate(base, review_instruction(text))
                self.assertEqual(p.status, "unsupported")
                self.assertEqual(p.after, base)

    def test_unsolicited_zero_requests_clarification_including_mixed_requests(self):
        patch_ = parse_patch({"max_params": 0, "function_names": False})
        for text in ("Найди пустые сигнатуры", "Не ставь максимум параметров 0",
                     "Длина строки 100, число параметров прежнее", "Число параметров от 0 до 3"):
            with self.subTest(text=text):
                answer = review_answer(patch_, text)
                self.assertEqual((answer["status"], answer["edits"]), ("clarify", []))

    def test_explicit_zero_maximum_preserves_other_settings(self):
        base = Profile.preset("course")
        for text in ("Максимум параметров 0", "Установи предел числа параметров равным нулю.",
                     "Не более 0 аргументов", "Установи лимит аргументов: 0"):
            with self.subTest(text=text):
                answer = review_instruction(text)
                proposal = validate(base, review_answer(answer, text))
                self.assertEqual(proposal.status, "propose")
                self.assertEqual(proposal.after.as_dict(), {**base.as_dict(), "max_params": 0})

    def test_suggest_without_weights_uses_same_logic_as_gui(self):
        for text, status in (("Маркируй методы без параметров", "unsupported"),
                             ("Максимум параметров 0", "propose")):
            with self.subTest(text=text):
                result = subprocess.run([sys.executable, "-m", "studentcheck.ai_cli", "suggest", "--weights",
                                         "missing-model.gguf"], input=json.dumps({"instruction": text,
                                         "profile": Profile().as_dict()}), text=True, capture_output=True,
                                        cwd=Path(__file__).resolve().parents[1], check=True)
                self.assertEqual(json.loads(result.stdout)["status"], status)
