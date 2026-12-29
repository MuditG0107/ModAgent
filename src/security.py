import os
from pathlib import Path
import shutil
import subprocess
import sys

APP_ROOT = Path(__file__).resolve().parent.parent
APP_DATA_DIR = APP_ROOT / "app_data"
CUSTOM_BOTS_DIR = APP_DATA_DIR / "custom_bots"
JOBS_DIR = APP_DATA_DIR / "jobs"
SETTINGS_PATH = APP_DATA_DIR / "settings.json"
DB_PATH = APP_DATA_DIR / "modagent.db"

_INVALID_RUN_CHARS = set('/\\:*?"<>|\x00')


def validate_run_name(run_name: str) -> str:
    clean = (run_name or "").strip()
    if not clean or clean in {".", ".."}:
        raise PermissionError("Run folder name cannot be empty or relative.")
    if any(ch in _INVALID_RUN_CHARS for ch in clean):
        raise PermissionError(f"Run folder name contains forbidden characters: {run_name}")
    if clean.endswith("."):
        raise PermissionError("Run folder name cannot end with a dot.")
    return clean


class PathGuard:
    def __init__(
        self,
        mod_dir: Path | str | None = None,
        run_name: str | None = None,
        app_data_dir: Path = APP_DATA_DIR,
    ) -> None:
        self.app_data_dir = Path(app_data_dir).resolve()
        self.mod_dir: Path | None = None
        self.run_dir: Path | None = None
        if mod_dir is not None:
            resolved_mod = Path(mod_dir).resolve()
            if not resolved_mod.exists() or not resolved_mod.is_dir():
                raise PermissionError(f"Module directory does not exist: {mod_dir}")
            self.mod_dir = resolved_mod
        if run_name is not None:
            if self.mod_dir is None:
                raise PermissionError("Cannot set run_dir without an active mod_dir.")
            clean_name = validate_run_name(run_name)
            candidate = (self.mod_dir / clean_name).resolve()
            if not candidate.is_relative_to(self.mod_dir) or candidate == self.mod_dir:
                raise PermissionError(f"Run directory escapes module root: {run_name}")
            self.run_dir = candidate

    def assert_read(self, path: Path | str) -> Path:
        if self.mod_dir is None:
            raise PermissionError("No active module directory for read access.")
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.mod_dir):
            raise PermissionError(f"Read access denied outside module directory: {resolved}")
        return resolved

    def assert_write_output(self, path: Path | str) -> Path:
        if self.run_dir is None:
            raise PermissionError("No active run output directory for write access.")
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.run_dir):
            raise PermissionError(f"Write access denied outside run output directory: {resolved}")
        return resolved

    def assert_app_data(self, path: Path | str) -> Path:
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.app_data_dir):
            raise PermissionError(f"Access denied outside app_data directory: {resolved}")
        return resolved

    def assert_write(self, path: Path | str) -> Path:
        resolved = Path(path).resolve()
        if self.run_dir is not None and resolved.is_relative_to(self.run_dir):
            return resolved
        if self.mod_dir is not None and resolved.is_relative_to(self.mod_dir):
            raise PermissionError(f"Write access denied to read-only module file: {resolved}")
        if resolved.is_relative_to(self.app_data_dir):
            return resolved
        raise PermissionError(f"Write access denied: {resolved}")

    def assert_open_output_folder(self, path: Path | str) -> Path:
        resolved = self.assert_write_output(path)
        if not resolved.exists() or not resolved.is_dir():
            raise PermissionError(f"Output directory does not exist: {resolved}")
        return resolved

    def ensure_run_dir(self) -> Path:
        target = self.assert_write_output(self.run_dir)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def read_text(self, path: Path | str, encoding: str = "utf-8") -> str:
        safe = self.assert_read(path)
        return safe.read_text(encoding=encoding, errors="replace")

    def write_text(self, path: Path | str, content: str, encoding: str = "utf-8") -> Path:
        safe = self.assert_write(path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_text(content, encoding=encoding)
        return safe

    def write_bytes(self, path: Path | str, data: bytes) -> Path:
        safe = self.assert_write(path)
        safe.parent.mkdir(parents=True, exist_ok=True)
        safe.write_bytes(data)
        return safe

    def copy_to_output(self, src: Path | str, dst: Path | str) -> Path:
        safe_src = self.assert_read(src)
        safe_dst = self.assert_write_output(dst)
        safe_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(safe_src, safe_dst)
        return safe_dst

    def release(self) -> None:
        self.mod_dir = None
        self.run_dir = None


def open_path_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
