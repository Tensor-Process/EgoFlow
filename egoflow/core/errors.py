"""Execution ownership errors shared by storage and task APIs."""


class JobError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class ModelInputError(ValueError):
    """A safe input error which does not poison an already loaded model."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")
