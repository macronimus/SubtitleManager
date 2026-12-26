"""Isolate application runtime files when tests import backend modules."""

import os
import sys
from pathlib import Path


def configure_test_runtime() -> None:
    workspace_root = Path(__file__).resolve().parents[1]
    if str(workspace_root) not in sys.path:
        sys.path.insert(0, str(workspace_root))
    runtime_root = workspace_root / "cache" / "test-unittest-runtime"
    for variable, directory in (
        ("CONFIG_DIR", "config"),
        ("CACHE_DIR", "cache"),
        ("LOGS_DIR", "logs"),
    ):
        path = runtime_root / directory
        path.mkdir(parents=True, exist_ok=True)
        os.environ[variable] = str(path)
