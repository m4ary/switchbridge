"""Base error for vendor sources: fixed codes only, never device messages or secrets."""


class SourceError(ValueError):
    """Raised by a vendor source when the switch cannot be read or controlled.

    Subclasses set ``label`` (shown in the reason) and override ``public()`` with
    vendor-specific hints. ``code`` must be a fixed, non-secret string.
    """

    label = "Source"

    def __init__(self, code: str, *, stage: str | None = None, error_number: int | None = None):
        self.code = code
        self.stage = stage
        self.error_number = error_number
        super().__init__(f"{self.label} {code}")

    def public(self) -> dict:
        return {"reason": str(self), "stage": self.stage, "hint": None}
