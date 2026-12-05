"""Окно подготовки и подтверждения изменений. Исходники студентов сюда не передаются."""
import json
import sys
from concurrent.futures import CancelledError
from importlib import metadata
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QThread, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QProgressBar, QPushButton, QVBoxLayout)

from .languages import LANGUAGES
from .ai import instruction_text, validate
from .ai_models import MODELS, RUNTIME_VERSION, install_model, model_dir, runtime_install_args


class Download(QThread):
    progress = Signal(int)

    def __init__(self, spec, parent):
        super().__init__(parent)
        self.spec, self.error = spec, ""

    def run(self):
        try:
            install_model(self.spec, model_dir(), self.progress.emit, cancelled=self.isInterruptionRequested)
        except CancelledError:
            self.error = "Загрузка отменена."
        except Exception as error:
            self.error = str(error)


def plain(text):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


def runtime_ready():
    try:
        return metadata.version("llama-cpp-python") == RUNTIME_VERSION
    except metadata.PackageNotFoundError:
        return False


class AssistantDialog(QDialog):
    def __init__(self, profile, parent=None):
        super().__init__(parent)
        self.base = profile
        self.pending = self.download = self.process = None
        self.closing = False
        language = LANGUAGES[profile.language]
        self.setWindowTitle(f"Пожелания к проверке · {language.name}")
        self.resize(590, 540)
        layout = QVBoxLayout(self)
        layout.addWidget(plain(f"Локальная модель переводит пожелание в настройки правил {language.name}."))
        row = QHBoxLayout()
        self.models = QComboBox()
        for key, spec in MODELS.items():
            self.models.addItem(f"{spec.title} · {spec.size / 1e6:.1f} МБ", key)
        self.models.setCurrentIndex(self.models.findData("qwen3"))
        row.addWidget(self.models, 1)
        self.setup = QPushButton("Установить ИИ")
        self.setup.clicked.connect(self.prepare)
        row.addWidget(self.setup)
        layout.addLayout(row)
        self.state = plain("")
        layout.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.hide()
        layout.addWidget(self.bar)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Например, разреши до пяти параметров функции включительно.")
        self.input.setAccessibleName("Пожелание к профилю")
        self.input.setMaximumHeight(90)
        layout.addWidget(self.input)
        self.ask = QPushButton("Подготовить изменения")
        self.ask.clicked.connect(self.suggest)
        layout.addWidget(self.ask)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Изменения для подтверждения")
        self.preview.setPlaceholderText("Здесь появятся прежние и предложенные значения.")
        layout.addWidget(self.preview)
        buttons = QHBoxLayout()
        self.back = QPushButton("Закрыть")
        self.back.clicked.connect(self.reject)
        buttons.addWidget(self.back)
        buttons.addStretch()
        self.apply = QPushButton("Применить изменения")
        self.apply.setObjectName("primary")
        self.apply.setAutoDefault(False)
        self.apply.clicked.connect(self.confirm)
        buttons.addWidget(self.apply)
        layout.addLayout(buttons)
        self.input.textChanged.connect(self.invalidate)
        self.models.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @property
    def spec(self):
        return MODELS[self.models.currentData()]

    def invalidate(self):
        self.pending = None
        self.preview.clear()
        self.apply.setEnabled(False)
        self.ask.setEnabled(self.ready and bool(self.input.toPlainText().strip()))

    def refresh(self):
        have_weights = (model_dir() / self.spec.filename).is_file()
        self.ready = runtime_ready() and have_weights
        if self.ready:
            status = "Экспериментальный режим. Сверяйте предложение с исходной инструкцией."
        elif have_weights:
            status = "Файл модели уже на компьютере. Для этой копии приложения требуется установить движок."
        else:
            status = "Первая установка подготовит движок и скачает выбранную модель."
        self.state.setText(status)
        self.setup.setText("Проверить загрузку" if self.ready else "Установить ИИ")
        self.models.setEnabled(True)
        self.setup.setEnabled(True)
        self.input.setEnabled(True)
        self.back.setEnabled(True)
        self.back.setText("Закрыть")
        self.bar.hide()
        self.invalidate()

    def busy(self, text):
        self.invalidate()
        for control in (self.models, self.setup, self.input, self.ask):
            control.setEnabled(False)
        self.state.setText(text)
        self.back.setText("Отменить")
        self.bar.setRange(0, 0)
        self.bar.show()

    def prepare(self):
        if runtime_ready():
            self.fetch()
        elif sys.prefix == sys.base_prefix:
            self.state.setText("Откройте приложение через Start-macOS.command или из виртуального окружения.")
        else:
            self.busy("Устанавливается движок llama.cpp в окружение приложения…")
            self.back.setEnabled(False)
            self.launch("install", runtime_install_args())

    def fetch(self):
        self.busy("Загружается и проверяется файл модели…")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.download = Download(self.spec, self)
        self.download.progress.connect(self.bar.setValue)
        self.download.finished.connect(self.download_done)
        self.download.start()

    def download_done(self):
        task, self.download = self.download, None
        self.refresh()
        if task.error:
            self.state.setText(task.error)
        task.deleteLater()
        if self.closing:
            super().reject()

    def suggest(self):
        try:
            text = instruction_text(self.input.toPlainText())
        except ValueError as error:
            self.state.setText(str(error))
            return
        self.busy("Модель готовит предложение на этом компьютере…")
        self.launch("suggest", ["-m", "studentcheck.ai_cli", "suggest", "--model", self.models.currentData()],
                    {"instruction": text, "profile": self.base.as_dict()})

    def launch(self, job, args, payload=None):
        self.job = job
        process = self.process = QProcess(self)
        process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        process.setProcessEnvironment(env)
        process.finished.connect(self.process_done)
        process.errorOccurred.connect(self.process_error)
        process.start(sys.executable, args)
        if payload is not None:
            process.write(json.dumps(payload).encode("ascii"))
        process.closeWriteChannel()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.process_done(2, QProcess.ExitStatus.CrashExit)

    def process_done(self, code, status):
        task, self.process = self.process, None
        if task is None:
            return
        raw = bytes(task.readAllStandardOutput())
        err = bytes(task.readAllStandardError()).decode("utf-8", "replace").strip()
        task.deleteLater()
        self.refresh()
        if self.closing:
            super().reject()
            return
        if code or status == QProcess.ExitStatus.CrashExit:
            self.state.setText("Операция завершилась ошибкой.")
            self.preview.setPlainText(err[-2200:] or "Проверьте установку движка и файла модели.")
        elif self.job == "install":
            self.fetch()
        else:
            try:
                self.show_answer(json.loads(raw))
            except (ValueError, TypeError) as error:
                self.state.setText("Предложение модели не прошло проверку.")
                self.preview.setPlainText(str(error))

    def show_answer(self, raw):
        self.pending = None
        self.apply.setEnabled(False)
        proposal = validate(self.base, raw)
        if proposal.status == "propose":
            changes = proposal.changes()
            self.state.setText("Сверьте каждое изменение с пожеланием.")
            self.preview.setPlainText("\n".join(changes) or "По предложению модели текущие настройки уже подходят.")
            if changes:
                self.pending = proposal
                self.apply.setEnabled(True)
        else:
            self.state.setText("Уточните пожелание." if proposal.status == "clarify" else
                               "Требование не поддерживается профилем.")
            self.preview.setPlainText(proposal.reason)

    def confirm(self):
        if self.pending is not None:
            self.accept()

    def reject(self):
        if self.download:
            self.closing = True
            self.download.requestInterruption()
            self.back.setEnabled(False)
        elif self.process:
            if self.job == "install":
                self.state.setText("Дождитесь завершения установки движка.")
                return
            self.closing = True
            self.process.kill()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.process or self.download:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
