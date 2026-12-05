"""Установка необязательных компонентов и проверка локальных весов."""
from concurrent.futures import CancelledError
import hashlib
import os
import platform
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Model:
    title: str
    repository: str
    revision: str
    filename: str
    size: int
    sha256: str

    @property
    def url(self):
        return f"https://huggingface.co/{self.repository}/resolve/{self.revision}/{self.filename}"


MODELS = {
    "coder": Model("Qwen2.5-Coder-0.5B-Instruct", "Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF",
                   "ebb2015119c907b064c512bf053e945850b5875f", "qwen2.5-coder-0.5b-instruct-q4_k_m.gguf",
                   491400064, "1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32"),
    "qwen3": Model("Qwen3-0.6B", "unsloth/Qwen3-0.6B-GGUF", "50968a4468ef4233ed78cd7c3de230dd1d61a56b",
                   "Qwen3-0.6B-Q4_K_M.gguf", 396705472,
                   "ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a"),
}
RUNTIME_VERSION = "0.3.22"


def model_dir():
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "StudentCodeChecker" / "models"


def runtime_install_args():
    backend = "metal" if sys.platform == "darwin" and platform.machine() == "arm64" else "cpu"
    return ["-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
            "--extra-index-url", f"https://abetlen.github.io/llama-cpp-python/whl/{backend}",
            f"llama-cpp-python=={RUNTIME_VERSION}"]


def verify(path, spec):
    if path.stat().st_size != spec.size:
        raise ValueError("Размер файла модели отличается от указанного в каталоге.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != spec.sha256:
        raise ValueError("Контрольная сумма модели не совпала. Загрузите файл повторно.")
    return path


def install_model(spec, directory, progress=lambda percent: None, opener=urllib.request.urlopen,
                  cancelled=lambda: False):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / spec.filename
    if target.exists():
        try:
            return verify(target, spec)
        except ValueError:
            pass
    # Частично загруженные данные принадлежат только текущему процессу.
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as temp:
        partial = Path(temp.name)
    try:
        with opener(spec.url, timeout=45) as source, partial.open("wb") as dest:
            count, previous = 0, -1
            for block in iter(lambda: source.read(1024 * 1024), b""):
                if cancelled():
                    raise CancelledError()
                count += len(block)
                if count > spec.size:
                    raise ValueError("Размер скачиваемой модели превышает ожидаемый.")
                dest.write(block)
                percent = count * 100 // spec.size
                if percent != previous:
                    progress(percent)
                    previous = percent
        verify(partial, spec)
        if cancelled():
            raise CancelledError()
        os.replace(partial, target)
        return target
    finally:
        partial.unlink(missing_ok=True)
