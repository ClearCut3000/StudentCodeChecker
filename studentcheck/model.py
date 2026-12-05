from dataclasses import asdict, dataclass, field


from .profile import Profile

from .cpp import CppProfile

ENGINE_VERSION = "0.5.2"


@dataclass(frozen=True)
class Finding:
    code: str
    category: str
    line: int | None
    message: str
    hint: str


@dataclass
class FileResult:
    path: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def parse_notice(self):
        return ""


@dataclass
class CppFileResult(FileResult):
    parse_status: str = "complete"
    skipped_rules: tuple[str, ...] = ()

    @property
    def parse_notice(self):
        if self.parse_status == "complete":
            return ""
        text = "Разбор C++ прерван." if self.parse_status == "partial" else "Разбор C++ недоступен."
        if self.skipped_rules:
            text += " Пропущены правила " + ", ".join(self.skipped_rules) + "."
        return text


@dataclass
class Report:
    profile: Profile | CppProfile
    files: list[FileResult] = field(default_factory=list)
    input_errors: list[str] = field(default_factory=list)

    @property
    def finding_count(self) -> int:
        return sum(len(file.findings) for file in self.files)

    @property
    def exit_code(self) -> int:
        if self.input_errors or any(issue.code == "IO001" for file in self.files for issue in file.findings):
            return 2
        return int(self.finding_count > 0)

    def as_dict(self) -> dict:
        return {
            "schema_version": 1,
            "engine_version": ENGINE_VERSION,
            "language": self.profile.language,
            "registry_version": self.profile.registry_version,
            "profile": self.profile.as_dict(),
            "profile_id": self.profile.fingerprint,
            "files": [asdict(file) for file in self.files],
            "input_errors": self.input_errors.copy(),
            "file_count": len(self.files),
            "finding_count": self.finding_count,
        }
