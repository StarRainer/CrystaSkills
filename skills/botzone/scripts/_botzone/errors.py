"""Safe machine-readable failure details shared by CLI entry points."""

import json
import sys


class Problem(ValueError):
    def __init__(self, message="", *, error_code="INVALID_REQUEST", phase="preflight", **details):
        super().__init__(message)
        self.details = dict(error_code=error_code, phase=phase, **details)


def error_info(exc):
    """Copy only diagnostic metadata. Never copy arbitrary HTTP bodies or exception text."""
    if not isinstance(exc, Problem):
        return {"error_code": "WRITE_UNKNOWN"}
    return {k: exc.details[k] for k in ("error_code", "cause_code", "http_status", "retry_after", "attempts")
            if k in exc.details}


def report(exc):
    if isinstance(exc, Problem):
        info = dict(exc.details)
        message = str(exc)
    elif type(exc) is ValueError:
        info = dict(error_code="VALIDATION_FAILED", phase="validate")
        message = str(exc)
        if message.startswith(("invalid literal", "could not convert", "invalid header", "Invalid header")):
            message = "Invalid response or field format. Verify the target."
    else:
        # Never include raw responses, local paths or codec errors in diagnostic output.
        info = dict(error_code="LOCAL_IO" if isinstance(exc, OSError) else "INVALID_RESPONSE", phase="read")
        message = ("Local file operation failed." if isinstance(exc, OSError)
                   else "Invalid response or record format. Verify the target.")
    print(json.dumps(dict(ok=False, message=message, **info), ensure_ascii=False, allow_nan=False), file=sys.stderr)
