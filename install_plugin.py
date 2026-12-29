import json
from pathlib import Path
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parent
SOURCE_PLUGIN = REPO_ROOT / "plugin"
TARGET_PLUGIN = Path.home() / ".gemini" / "config" / "plugins" / "modagent"


def install() -> Path:
    if not (SOURCE_PLUGIN / "app" / "modagent_app.html").exists():
        raise FileNotFoundError("Missing plugin/app/modagent_app.html. Run: node plugin_ui/build.mjs")

    TARGET_PLUGIN.mkdir(parents=True, exist_ok=True)
    for item in ("plugin.json", "assets", "skills", "app"):
        src = SOURCE_PLUGIN / item
        dst = TARGET_PLUGIN / item
        if dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    mcp_config = {
        "mcpServers": {
            "modagent_server": {
                "command": sys.executable,
                "args": [str((REPO_ROOT / "src" / "mcp_server.py").resolve())],
                "env": {
                    "PYTHONPATH": str(REPO_ROOT.resolve()),
                },
            }
        }
    }
    (TARGET_PLUGIN / "mcp_config.json").write_text(json.dumps(mcp_config, indent=2), encoding="utf-8")
    return TARGET_PLUGIN


if __name__ == "__main__":
    installed_to = install()
    print(f"Installed ModAgent plugin to: {installed_to}")
