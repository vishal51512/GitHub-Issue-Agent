"""Executed only inside the disposable runner."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

if Path("/sys/fs/cgroup/memory.max").read_text().strip() in ("max", "0") or Path(
    "/sys/fs/cgroup/cpu.max"
).read_text().startswith("max"):
    sys.exit("Missing resource limits")
for name, text in json.load(sys.stdin).items():
    p = Path(name)
    if p.is_absolute() or ".." in p.parts:
        sys.exit("Bad path")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
suite = {
    "pytest": ["python", "-m", "pytest", "-q"],
    "unittest": ["python", "-m", "unittest", "discover", "-v"],
}[sys.argv[1]]
for command in [
    ["ruff", "format", "--isolated", "--check", "."],
    ["ruff", "check", "--isolated", "."],
    suite,
]:
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run(
            command,
            stdout=out,
            stderr=err,
            timeout=25,
            env={"PATH": os.environ["PATH"], "HOME": "/tmp"},
        )
        out.seek(0)
        err.seek(0)
        stdout = out.read(4000).decode(errors="replace")
        stderr = err.read(4000).decode(errors="replace")
        print(command, stdout, flush=True)
        print(stderr, file=sys.stderr)
        if result.returncode or "Ran 0 tests" in stderr:
            sys.exit(result.returncode or 1)
