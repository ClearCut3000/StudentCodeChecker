import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog
except ModuleNotFoundError:
    QApplication = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(QApplication is None, "Установите requirements-gui.txt для проверки интерфейса")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        from studentcheck.gui import MainWindow
        self.window = MainWindow()
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def run_check(self):
        QTest.mouseClick(self.window.start, Qt.MouseButton.LeftButton)
        for _ in range(200):
            if self.window.worker is None:
                break
            QTest.qWait(10)
        self.assertIsNone(self.window.worker)
        self.app.processEvents()
        return self.window.report

    def test_demo_and_profile_roundtrip(self):
        w = self.window
        w.open_example()
        self.assertEqual(self.run_check().finding_count, 3)
        w.limits["max_params"].setValue(5)
        self.assertFalse(w.export.isEnabled())
        self.assertEqual(self.run_check().finding_count, 2)
        with tempfile.TemporaryDirectory() as tmp:
            profile = str(Path(tmp) / "course.json")
            html = str(Path(tmp) / "report.html")
            with patch.object(QFileDialog, "getSaveFileName", return_value=(profile,"")):
                w.export_profile()
            w.preset_selected(1)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(profile,"")):
                w.import_profile()
            report = self.run_check()
            self.assertEqual(report.finding_count, 2)
            with patch.object(QFileDialog, "getSaveFileName", return_value=(html,"")):
                w.export_report()
            page = Path(html).read_text(encoding="utf-8")
            for row, (path, issue) in enumerate(w.model.rows):
                w.table.selectRow(row)
                self.assertEqual(w.message.text(), issue.message)
                for text in [path, issue.code, f"Строка {issue.line}", issue.message, issue.hint]:
                    self.assertIn(text,page)

    def test_all_rules_and_clean_result(self):
        w = self.window
        w.preset_selected(1)
        w.set_target(ROOT/"examples/full_check.py")
        self.assertEqual(self.run_check().finding_count, 8)
        w.preset_selected(0)
        w.set_target(ROOT/"examples/fixed.py")
        self.assertEqual(self.run_check().finding_count, 0)
        self.assertTrue(w.export.isEnabled())

    def test_cancel_and_retry(self):
        w = self.window
        w.set_target(ROOT/"examples")
        w.start_check()
        w.cancel_check()
        for _ in range(200):
            if w.worker is None:
                break
            QTest.qWait(10)
        self.assertIsNone(w.report)
        self.assertFalse(w.export.isEnabled())
        self.assertTrue(w.start.isEnabled())
        self.assertIsNotNone(self.run_check())

    def test_registry_preset_and_catalog_dialog(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QTextBrowser
        from studentcheck.registry import COMMUNITY, REGISTRY
        w = self.window
        w.preset_selected(w.presets.findData(COMMUNITY))
        self.assertEqual(set(w.boxes), set(REGISTRY))
        self.assertEqual(w.limits["max_line_length"].value(), 79)
        self.assertEqual(w.limits["max_prose_length"].value(), 72)
        self.assertFalse(w.limits["max_params"].isEnabled())
        w.set_target(ROOT / "examples/community_style.py")
        self.assertEqual(self.run_check().finding_count, 4)
        rendered = []
        def read_and_close():
            dialog = self.app.activeModalWidget()
            rendered.append(dialog.findChild(QTextBrowser).toPlainText())
            dialog.accept()
        QTimer.singleShot(25, read_and_close)
        w.open_catalog()
        self.assertTrue(all(code in rendered[0] for code in REGISTRY))
