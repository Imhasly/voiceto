"""Logging setup: rotating file (1 MB x 3) plus an optional console handler.

Transcript text is never logged by this module; see `app.py` and `log_transcripts`.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

_NOISY = ("huggingface_hub", "urllib3", "filelock", "comtypes", "PIL", "onnx_asr")


def setup_logging(log_file: Path, *, debug: bool = False, console: bool | None = None) -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s")

    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    if console is None:
        console = debug
    # pythonw.exe has no console: sys.stderr is None there.
    if console and sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(fmt)
        root.addHandler(stream_handler)

    for name in _NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)
