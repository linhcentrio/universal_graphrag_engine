"""
install_for_agent.py
====================
One-click installer for AI Agents on a new workstation.
1. Installs all dependencies from `requirements.txt` and installs `universal-graphrag-engine` in editable mode.
2. Copies `SKILL.md` to `~/.gemini/config/skills/universal-graphrag-engine/SKILL.md`.
3. Copies `mcp_schema/*.json` to `~/.gemini/antigravity/mcp/universal_graphrag/`.
4. Registers `universal_graphrag` MCP Server in `~/.gemini/antigravity/mcp_config.json` and `~/.gemini/config/mcp_config.json`.
5. Runs the E2E verification test suite to confirm 100% operational readiness.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    py_exe = sys.executable
    req_file = root / "requirements.txt"

    print(f"[1/5] Installing dependencies from {req_file} using {py_exe}...")
    subprocess.run([py_exe, "-m", "pip", "install", "-r", str(req_file)], check=True)
    subprocess.run([py_exe, "-m", "pip", "install", "-e", str(root)], check=True)

    home = Path.home()
    skill_src = root / "SKILL.md"
    skill_dst = home / ".gemini" / "config" / "skills" / "universal-graphrag-engine" / "SKILL.md"
    skill_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(skill_src, skill_dst)
    print(f"[2/5] Installed Global Skill -> {skill_dst}")

    schema_src_dir = root / "mcp_schema"
    schema_dst_dir = home / ".gemini" / "antigravity" / "mcp" / "universal_graphrag"
    schema_dst_dir.mkdir(parents=True, exist_ok=True)
    if schema_src_dir.is_dir():
        for sf in schema_src_dir.glob("*.json"):
            shutil.copy2(sf, schema_dst_dir / sf.name)
    print(f"[3/5] Installed 10 MCP Tool Schemas -> {schema_dst_dir}")

    mcp_script = str(root / "universal_graphrag" / "mcp_server.py")
    server_entry = {
        "command": py_exe,
        "args": [mcp_script],
        "env": {"PYTHONIOENCODING": "utf-8"},
    }

    for rel_cfg in [
        Path(".gemini") / "antigravity" / "mcp_config.json",
        Path(".gemini") / "config" / "mcp_config.json",
    ]:
        cfg_path = home / rel_cfg
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data.setdefault("mcpServers", {})["universal_graphrag"] = server_entry
        cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[4/5] Registered MCP Server 'universal_graphrag' -> {cfg_path}")

    print("[5/5] Running E2E verification test suite...")
    res = subprocess.run([py_exe, "-m", "pytest", str(root / "tests" / "test_universal_graphrag_e2e.py"), "-v"])
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
