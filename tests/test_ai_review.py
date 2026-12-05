import unittest

from studentcheck.ai import parse_patch
from studentcheck.ai_review import review_answer, review_instruction


class ReviewTests(unittest.TestCase):
    def test_rejects_unavailable_scopes_and_features(self):
        for instruction in ("Применяй проверку только для каталога examples",
                            "Проверь покрытие кода тестами", "Хочу type hints"):
            with self.subTest(instruction=instruction):
                self.assertEqual(review_instruction(instruction)["status"], "unsupported")

    def test_ambiguity_has_no_side_effects(self):
        for instruction in ("Вложенность 2 либо 7", "Параметров минус два", "Сократи длину",
                            "Порог выберем потом"):
            with self.subTest(instruction=instruction):
                answer = review_instruction(instruction)
                self.assertEqual((answer["status"], answer["edits"]), ("clarify", []))

    def test_supported_requests_pass_to_model(self):
        for instruction in ("До 93 символов в строке кода", "Сократи вложенность до двух",
                            "Параметров максимум 4, вложенность 2", "Отключи проверку имён функций"):
            self.assertIsNone(review_instruction(instruction))

    def test_invalid_threshold_pair(self):
        answer = review_answer(parse_patch({"max_line_length": 100, "max_prose_length": 120}))
        self.assertEqual(answer["status"], "clarify")
        valid = parse_patch({"max_line_length": 102, "max_prose_length": 70})
        self.assertEqual(review_answer(valid), valid)
