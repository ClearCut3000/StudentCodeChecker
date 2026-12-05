"""Настольное приложение. Запуск: python -m studentcheck.gui"""
import sys
from concurrent.futures import CancelledError
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QThread
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QTextBrowser, QCheckBox, QComboBox, QFileDialog, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTableView,
    QVBoxLayout, QWidget,
)

from .engine import analyze_path
from .export import html_report, load_profile, save_profile, write_text
from .profile import Profile
from .model import ENGINE_VERSION
from .languages import LANGUAGES, PYTHON, for_path
from .export import catalog_html


class AnalysisThread(QThread):
    def __init__(self, path, profile, parent=None):
        super().__init__(parent)
        self.path, self.profile = path, profile
        self.report = None
        self.error = ""

    def run(self):
        try:
            self.report = analyze_path(self.path, self.profile, cancelled=self.isInterruptionRequested)
        except CancelledError:
            pass
        except Exception as error:
            self.error = str(error) or type(error).__name__


class FindingsModel(QAbstractTableModel):
    columns = ("Файл", "Строка", "Правило", "Категория")
    def __init__(self):
        super().__init__()
        self.rows = []
        self.rules = {}
        self.parse_notices = {}

    def show_report(self, report):
        self.beginResetModel()
        self.rules = LANGUAGES[report.profile.language].rules if report else {}
        self.parse_notices = {f.path: f.parse_notice for f in report.files if f.parse_notice} if report else {}
        self.rows = ([(f.path, issue) for f in report.files for issue in f.findings]
                     if report is not None else [])
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        path, issue = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            rule = f"{issue.code} · {self.rules[issue.code].title}" if issue.code in self.rules else issue.code
            return (path, str(issue.line or "—"), rule, issue.category)[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{path}\n{issue.message}"
        return None


def label(text="", kind=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if kind:
        widget.setProperty("kind", kind)
    return widget


STYLE = """
QWidget { color:#192e33; font-size:14px; }
QMainWindow, QWidget#workspace { background:#f5f7f6; }
QFrame#panel { background:white; border:1px solid #cedad6; border-radius:9px; }
QLabel[kind="title"] { font-size:27px; font-weight:700; }
QLabel[kind="heading"] { font-size:18px; font-weight:650; }
QLabel[kind="section"] { color:#276658; font-size:13px; font-weight:650; }
QLabel[kind="muted"] { color:#49615e; }
QPushButton { background:#fff; border:1px solid #b7c8c2; border-radius:5px; padding:5px 9px; min-height:19px; }
QPushButton:hover { background:#eef5f2; }
QPushButton#primary { color:#fff; background:#146453; border-color:#146453; font-weight:bold; }
QPushButton#primary:hover { background:#0b5244; }
QComboBox, QSpinBox { min-height:25px; }
QPushButton:disabled { color:#889794; background:#f4f6f5; }
QPushButton#primary:disabled { color:#f5f8f7; background:#73958d; border-color:#73958d; }
QCheckBox { spacing:7px; padding:2px 0; }
QTableView { background:white; alternate-background-color:#f3f7f5; border:0; gridline-color:#e2eae6; selection-background-color:#d0e9df; selection-color:#113e32; }
QHeaderView::section { background:#e8f0ec; color:#304a43; border:0; padding:8px 5px; font-weight:bold; }
QSplitter::handle { background:transparent; }
"""


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Проверка учебного кода · {ENGINE_VERSION}")
        self.resize(1080, 700)
        self.language = PYTHON
        self.saved_profiles = {}
        self.target = None
        self.report = None
        self.worker = None
        self.close_pending = False
        self.changing = False
        self.boxes, self.limits = {}, {}
        root = QWidget()
        root.setObjectName("workspace")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(12)
        outer.addWidget(label("Проверка учебного кода", "title"))
        self.source = QFrame()
        self.source.setObjectName("panel")
        src = QHBoxLayout(self.source)
        self.language_picker = QComboBox()
        self.language_picker.setAccessibleName("Язык проверки")
        for language in LANGUAGES.values():
            self.language_picker.addItem(language.name, language.key)
        self.language_picker.currentIndexChanged.connect(self.change_language)
        src.addWidget(self.language_picker)
        self.path_label = label("Файл или папка не выбраны", "muted")
        src.addWidget(self.path_label, 1)
        for title, handler in (("Файл…", self.pick_file), ("Папка…", self.pick_dir),
                               ("Учебный пример", self.open_example)):
            b = QPushButton(title)
            b.clicked.connect(handler)
            src.addWidget(b)
        outer.addWidget(self.source)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        outer.addWidget(split, 1)
        self.profile_panel = self.build_profile_panel()
        scroll = self.profile_scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(375)
        scroll.setWidget(self.profile_panel)
        split.addWidget(scroll)
        split.addWidget(self.build_result_panel())
        split.setStretchFactor(1, 1)
        split.setSizes([376, 670])
        controls = QHBoxLayout()
        self.status = label("Выберите работу для проверки.", "muted")
        controls.addWidget(self.status, 1)
        self.cancel = QPushButton("Отменить")
        self.cancel.clicked.connect(self.cancel_check)
        self.cancel.hide()
        controls.addWidget(self.cancel)
        self.start = QPushButton("Проверить")
        self.start.setObjectName("primary")
        self.start.clicked.connect(self.start_check)
        controls.addWidget(self.start)
        outer.addLayout(controls)
        self.setStyleSheet(STYLE)
        self.apply_profile(Profile())

    def change_language(self):
        new = LANGUAGES[self.language_picker.currentData()]
        if new == self.language:
            return
        self.saved_profiles[self.language.key] = self.current_profile()
        self.language = new
        old = self.profile_scroll.takeWidget()
        self.boxes, self.limits = {}, {}
        self.profile_panel = self.build_profile_panel()
        self.profile_scroll.setWidget(self.profile_panel)
        old.deleteLater()
        if self.target and self.target.is_file() and not new.matches(self.target):
            self.target = None
            self.path_label.setText("Файл или папка не выбраны")
            self.path_label.setToolTip("")
        self.apply_profile(self.saved_profiles.get(new.key) or new.profile())

    def build_profile_panel(self):
        panel = QFrame()
        panel.setObjectName("panel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(14, 14, 14, 14)
        heading = QHBoxLayout()
        heading.addWidget(label("Профиль проверки", "heading"), 1)
        catalog_button = QPushButton("Реестр…")
        catalog_button.clicked.connect(self.open_catalog)
        heading.addWidget(catalog_button)
        v.addLayout(heading)
        self.presets = QComboBox()
        for key, title in self.language.presets.items():
            self.presets.addItem(f"{title} ({len(self.language.profile.preset(key).enabled)})", key)
        self.presets.addItem("Свои настройки", None)
        self.presets.activated.connect(self.preset_selected)
        v.addWidget(self.presets)
        assistant = QPushButton("Настроить по описанию…")
        assistant.clicked.connect(self.open_assistant)
        v.addWidget(assistant)
        for category in dict.fromkeys(rule.category for rule in self.language.rules.values()):
            v.addSpacing(5)
            v.addWidget(label(category, "section"))
            for code, rule in self.language.rules.items():
                if rule.category != category:
                    continue
                box = QCheckBox(rule.title)
                box.setToolTip(f"{code} · {rule.basis}\n{rule.scope}")
                self.boxes[code] = box
                box.toggled.connect(self.edited)
                if rule.limit is None:
                    v.addWidget(box)
                else:
                    key, unit, minimum = rule.limit.key, rule.limit.label, rule.limit.minimum
                    row = QHBoxLayout()
                    row.addWidget(box, 1)
                    spin = QSpinBox()
                    spin.setAccessibleName(unit)
                    spin.setRange(minimum, 2147483647)
                    spin.setFixedWidth(75)
                    spin.setToolTip(f"Максимум: {unit.lower()}")
                    row.addWidget(spin)
                    self.limits[key] = spin
                    spin.valueChanged.connect(self.edited)
                    box.toggled.connect(spin.setEnabled)
                    v.addLayout(row)
        v.addStretch(1)
        buttons = QHBoxLayout()
        for title, slot in (("Загрузить…", self.import_profile), ("Сохранить…", self.export_profile)):
            b = QPushButton(title)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        v.addLayout(buttons)
        return panel

    def open_assistant(self):
        from .ai_gui import AssistantDialog
        dialog = AssistantDialog(self.current_profile(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.pending:
            self.apply_profile(dialog.pending.after)
        dialog.deleteLater()

    def open_catalog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Реестр правил {self.language.name}")
        dialog.resize(720, 560)
        layout = QVBoxLayout(dialog)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setHtml(catalog_html(self.language))
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def build_result_panel(self):
        panel = QFrame()
        panel.setObjectName("panel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(15, 14, 15, 14)
        row = QHBoxLayout()
        row.addWidget(label("Результаты", "heading"), 1)
        self.export = QPushButton("Отчёт HTML…")
        self.export.clicked.connect(self.export_report)
        row.addWidget(self.export)
        v.addLayout(row)
        self.summary = label("", "muted")
        v.addWidget(self.summary)
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)
        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.empty)
        self.table = QTableView()
        self.model = FindingsModel()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.selectionModel().currentRowChanged.connect(self.select_issue)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.stack.addWidget(self.table)
        self.message = label("", "heading")
        self.hint = label()
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.message)
        v.addWidget(self.hint)
        return panel

    def current_profile(self):
        limits = {k: spin.value() for k, spin in self.limits.items()}
        return self.language.profile(enabled=tuple(c for c, box in self.boxes.items() if box.isChecked()), **limits)

    def apply_profile(self, profile):
        if profile.language != self.language.key:
            self.language_picker.setCurrentIndex(self.language_picker.findData(profile.language))
        if any(getattr(profile, key) > spin.maximum() for key, spin in self.limits.items()):
            raise ValueError("Значение порога превышает диапазон поля интерфейса.")
        self.changing = True
        try:
            for code, box in self.boxes.items():
                box.setChecked(code in profile.enabled)
            for key, spin in self.limits.items():
                spin.setValue(getattr(profile, key))
            for code, rule in self.language.rules.items():
                if rule.limit:
                    self.limits[rule.limit.key].setEnabled(code in profile.enabled)
        finally:
            self.changing = False
        self.edited()

    def preset_selected(self, index):
        key = self.presets.itemData(index)
        if key:
            self.apply_profile(self.language.profile.preset(key))

    def edited(self):
        if self.changing:
            return
        profile = self.current_profile()
        key = next((name for name in self.language.presets if profile == self.language.profile.preset(name)), None)
        self.presets.setCurrentIndex(self.presets.findData(key) if key else self.presets.count() - 1)
        self.clear_result()

    def clear_result(self):
        self.report = None
        self.export.setEnabled(False)
        self.model.show_report(None)
        self.stack.setCurrentIndex(0)
        self.empty.setText("Здесь появятся результаты проверки.")
        self.summary.setText("")
        self.message.clear()
        self.hint.clear()
        self.status.setToolTip("")
        self.status.setText("Можно запускать проверку." if self.target else "Выберите работу для проверки.")
        self.start.setEnabled(bool(self.target))

    def set_target(self, path):
        if path:
            target = Path(path)
            detected = for_path(target) if target.is_file() else None
            if detected and detected != self.language:
                self.language_picker.setCurrentIndex(self.language_picker.findData(detected.key))
            self.target = target
            self.path_label.setText(self.target.name or str(self.target))
            self.path_label.setToolTip(str(self.target))
            self.clear_result()

    def pick_file(self):
        patterns = " ".join("*" + suffix for lang in LANGUAGES.values() for suffix in lang.suffixes)
        self.set_target(QFileDialog.getOpenFileName(self, "Исходный файл", "", f"Исходный код ({patterns})")[0])

    def pick_dir(self):
        self.set_target(QFileDialog.getExistingDirectory(self, "Папка с исходным кодом"))

    def open_example(self):
        self.set_target(Path(__file__).resolve().parents[1] / "examples" / self.language.example)

    def import_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, "Загрузить профиль", "", "JSON (*.json)")
        if path:
            try:
                self.apply_profile(load_profile(Path(path)))
            except (OSError, ValueError) as err:
                QMessageBox.warning(self, "Ошибка профиля", str(err))

    def export_profile(self):
        self.save_as("Профиль проверки", "profile.json", "JSON (*.json)",
                     lambda path: save_profile(path, self.current_profile()))

    def export_report(self):
        if self.report is not None:
            self.save_as("Сохранить отчёт", "report.html", "HTML (*.html)",
                         lambda path: write_text(path, html_report(self.report)))

    def save_as(self, title, default, formats, writer):
        path, _ = QFileDialog.getSaveFileName(self, title, default, formats)
        if path:
            try:
                output = Path(path)
                suffix = Path(default).suffix
                if not output.suffix:
                    output = output.with_suffix(suffix)
                if output.suffix.lower() != suffix:
                    raise ValueError(f"Укажите расширение {suffix}.")
                writer(output)
                self.status.setText(f"Сохранено: {output.name}")
            except (OSError, ValueError) as err:
                QMessageBox.warning(self, "Ошибка сохранения", str(err))

    def select_issue(self, index, previous):
        if index.isValid():
            path, issue = self.model.rows[index.row()]
            self.message.setText(issue.message)
            self.hint.setText("\n".join(filter(None, (issue.hint, self.model.parse_notices.get(path)))))

    def start_check(self):
        if self.worker is not None or self.target is None:
            return
        self.clear_result()
        self.source.setEnabled(False)
        self.profile_panel.setEnabled(False)
        self.start.setEnabled(False)
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.status.setText("Идёт проверка…")
        self.empty.setText("Обработка исходных файлов…")
        self.worker = AnalysisThread(self.target, self.current_profile(), self)
        self.worker.finished.connect(self.analysis_done)
        self.worker.start()

    def cancel_check(self):
        if self.worker is not None:
            self.worker.requestInterruption()
            self.cancel.setEnabled(False)
            self.status.setText("Завершается обработка текущего файла…")

    def analysis_done(self):
        worker, self.worker = self.worker, None
        cancelled = not self.cancel.isEnabled()
        self.cancel.hide()
        self.source.setEnabled(True)
        self.profile_panel.setEnabled(True)
        self.clear_result()
        if cancelled or worker.report is None:
            self.status.setText(worker.error or "Проверка отменена.")
        else:
            report = self.report = worker.report
            self.model.show_report(report)
            summary = f"Файлов: {len(report.files)}    ·    Замечаний: {report.finding_count}"
            notices = self.model.parse_notices
            if notices:
                summary += f"    ·    Неполный разбор: {len(notices)}"
            self.summary.setText(summary)
            self.export.setEnabled(True)
            self.status.setText("Проверка завершена." if report.exit_code != 2 else
                                "Проверка завершена с ошибками обработки.")
            if report.input_errors:
                self.status.setToolTip("\n".join(report.input_errors))
                self.status.setText(report.input_errors[0])
            elif notices:
                status = (next(iter(notices.values())) if len(report.files) == 1
                          else "Для части файлов выполнена неполная проверка C++.")
                self.status.setText(status)
                self.status.setToolTip("\n".join(f"{path} — {notice}" for path, notice in notices.items()))
            else:
                self.status.setToolTip("")
            if self.model.rows:
                self.stack.setCurrentIndex(1)
                self.table.selectRow(0)
            else:
                self.empty.setText(report.input_errors[0] if report.input_errors else
                                   "Замечаний по выбранному профилю нет.")
        worker.deleteLater()
        if self.close_pending:
            self.close()

    def closeEvent(self, event):
        if self.worker is not None:
            self.close_pending = True
            self.cancel_check()
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
