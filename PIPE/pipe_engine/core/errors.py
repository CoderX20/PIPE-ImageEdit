"""Engine errors shared by CLI and JSONL."""

import errno


class EngineError(Exception):
    def __init__(self, code, message, details=None, retryable=False):
        super().__init__(message)
        self.code = code
        self.details = details or {}
        self.retryable = retryable

    def payload(self):
        return dict(code=self.code, message=str(self), details=self.details,
                    retryable=self.retryable)


def invalid(message):
    return EngineError("INVALID_ARGUMENT", message)


def classify(error):
    if isinstance(error, EngineError):
        return error
    if isinstance(error, FileNotFoundError):
        return EngineError("FILE_NOT_FOUND", str(error))
    if isinstance(error, MemoryError):
        return EngineError("RESOURCE_EXHAUSTED", str(error) or "Memory exhausted")
    if isinstance(error, OSError):
        code = "DISK_FULL" if error.errno == errno.ENOSPC else "IO_ERROR"
        return EngineError(code, str(error), retryable=True)
    return EngineError("INTERNAL_ERROR", str(error))


def exit_code(code):
    return {
        "INVALID_ARGUMENT": 2, "STALE_VERSION": 2, "FILE_NOT_FOUND": 3,
        "UNSUPPORTED_FORMAT": 3, "IO_ERROR": 3, "SOURCE_CHANGED": 3,
        "BACKEND_FAILED": 4, "AI_ALIGNMENT_FAILED": 4, "MODEL_INVALID": 4, "CAPABILITY_MISSING": 4,
        "RESOURCE_EXHAUSTED": 5, "DISK_FULL": 5, "CANCELLED": 6, "TIMEOUT": 6,
    }.get(code, 1)
