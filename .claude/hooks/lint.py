import json
import subprocess
import sys
from pathlib import Path

path = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
if not path.endswith(".py") or not Path(path).exists():
    sys.exit(0)

result = subprocess.run(["ruff", "check", "--fix", "--quiet", path], capture_output=True, text=True)
if result.returncode != 0:
    print(result.stdout + result.stderr, file=sys.stderr)
    sys.exit(2)
