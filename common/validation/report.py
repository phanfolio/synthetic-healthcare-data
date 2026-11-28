from __future__ import annotations

from collections import Counter

from .checks import Finding


class ValidationReport:
    """Collects findings and summarizes pass/fail status."""

    def __init__(self) -> None:
        self._findings: list[Finding] = []

    def add(self, finding: Finding) -> None:
        self._findings.append(finding)

    def add_all(self, findings: list[Finding]) -> None:
        self._findings.extend(findings)

    @property
    def findings(self) -> list[Finding]:
        return list(self._findings)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self._findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self._findings if f.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> dict:
        return {
            "total": len(self._findings),
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "by_check": dict(Counter(f.check for f in self._findings)),
        }

    def to_dict(self) -> dict:
        return {
            "summary": self.summary(),
            "findings": [f.model_dump() for f in self._findings],
        }
