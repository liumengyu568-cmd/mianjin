"""Safe local text writes compatible with protected macOS directories."""

from __future__ import annotations

import os
from pathlib import Path


def safe_write_text(path: Path, content: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding=encoding)
    try:
        temporary.replace(path)
        return path
    except PermissionError as replace_error:
        try:
            with path.open("w", encoding=encoding) as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
        except OSError:
            raise replace_error
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return path
