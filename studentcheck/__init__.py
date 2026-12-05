"""Публичный интерфейс статического анализатора учебного кода."""
from .engine import analyze_path, analyze_source
from .model import Profile
from .cpp import CppProfile

__all__ = ["Profile", "CppProfile", "analyze_path", "analyze_source"]
