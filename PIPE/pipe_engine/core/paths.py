"""Locate portable runtime files independently of the working directory."""

from pathlib import Path
import sys


APP_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[2])


def workspace_path(workspace):
    return Path(workspace).expanduser().resolve() if workspace else APP_ROOT / "cache"
