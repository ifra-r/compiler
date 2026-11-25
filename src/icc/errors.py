"""Diagnostics shared by every phase of icc."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Diagnostic:
    message: str
    line: int
    col: int
    severity: str = "error"      # "error" or "warning"

    def format(self, filename: str) -> str:
        return f"{filename}:{self.line}:{self.col}: {self.severity}: {self.message}"


class CompileErrors(Exception):
    """Raised at the end of a phase when it collected one or more errors."""

    def __init__(self, diagnostics):
        super().__init__(f"{len(diagnostics)} error(s)")
        self.diagnostics = list(diagnostics)