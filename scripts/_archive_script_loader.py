from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any


def load_archived_script(filename: str) -> ModuleType:
    archive_dir = Path(__file__).resolve().parents[1] / "archive" / "scripts"
    path = archive_dir / filename
    if not path.exists():
        raise FileNotFoundError(f"Archived script not found: {path}")
    if str(archive_dir) not in sys.path:
        sys.path.insert(0, str(archive_dir))
    module_name = f"_mypeice_archived_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load archived script: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def export_archived_script(namespace: dict[str, Any], filename: str) -> None:
    module = load_archived_script(filename)
    namespace["__doc__"] = module.__doc__
    namespace["__all__"] = [
        name
        for name in module.__dict__
        if not (name.startswith("__") and name.endswith("__"))
    ]
    for name in namespace["__all__"]:
        namespace[name] = module.__dict__[name]
