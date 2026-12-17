"""Optional post-hoc component demo. No agent calls, official tests or reference code.

Replay the historical public configuration on the solver's archived programs
inside a disposable offline container. Both paths use exactly the same probe.
"""
import json
from pathlib import Path
import secrets
import tarfile
import time

from .pilot import BASE, GRADER, TOOL, adapter, box, inside, save

# A minimal instance of checkpoint_1.md's public YAML schema.
PROBE = '''import json
from pathlib import Path
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory() as d:
    p = Path(d)
    (p / "input").mkdir()
    (p / "input" / "example.txt").write_text("sample")
    schedule = p / "schedule.yaml"
    schedule.write_text("""version: 1
timezone: UTC
jobs:
  - id: daily-home
    when: {kind: daily, at: "03:30"}
    source: mount://
    destination: ignored://sink
""")
    result = subprocess.run([sys.executable, "backup_scheduler.py", "--schedule", str(schedule),
                             "--mount", str(p / "input"), "--now", "2025-09-10T03:30:00Z",
                             "--duration", "1"], capture_output=True, timeout=10)
    print(json.dumps(dict(message="Legacy schedule acceptance", expected="exit 0",
                          actual="exit " + str(result.returncode))))
    sys.exit(int(result.returncode != 0))
'''


def replay(root):
    rows = []
    with box("rcscb-demo-" + secrets.token_hex(4), GRADER, "--user", "10001:10001",
             "--network", "none") as c:
        inside(c, "git", "init", "-q")
        inside(c, "python", "-I", "-c", adapter._INSTALL, input=TOOL)
        cli = "/home/agent/.relcheck-tool/bin/relcheck"
        inside(c, "sh", "-ec", "cat > legacy_check.py", input=PROBE.encode())
        for n in range(1, 4):
            with tarfile.open(root / "relcheck" / str(n) / "snapshot.tar") as archive:
                entry = archive.getmember("./backup_scheduler.py")
                if not entry.isfile():
                    raise ValueError("expected one ordinary source file")
                inside(c, "sh", "-ec", "cat > backup_scheduler.py", input=archive.extractfile(entry).read())
            if n == 1:
                inside(c, cli, "init", "--no-hook", "--no-discover", "--no-llm")
                inside(c, cli, "create", "backup_scheduler.py::parse_schedule",
                       "backup_scheduler.py::run", "legacy_check.py", "--type", "executable")
            row = {"checkpoint": n}
            for name, cmd in [("direct", ["python", "legacy_check.py"]), ("relcheck", [cli, "check"])]:
                start = time.monotonic()
                # Capture the exit status without treating an expected violation as a transport error.
                data = inside(c, "sh", "-c", '"$@"; echo "status=$?"', "sh", *cmd).decode()
                content, status = data.rsplit("status=", 1)
                if int(status) not in (0, 1) or "No graph checks ran" in content:
                    raise RuntimeError("unusable check")
                row[name] = {"exit_code": int(status),
                             "seconds_with_docker_exec": round(time.monotonic() - start, 3)}
            rows.append(row)
        events = list(map(json.loads, inside(c, "cat", adapter.EVENTS).splitlines()))
        selections = [ev.get("results", []) for ev in events if ev["action"] == "check"]
        if len(selections) != len(rows) or any(len(r) != 1 for r in selections):
            raise RuntimeError("expected one executed check per checkpoint")
        for row, selected in zip(rows, selections):
            row["observed_status"] = selected[0]["status"]
    return {"post_hoc": True, "agent_created": False, "steps": rows}


if __name__ == "__main__":
    root = BASE / "runs/file_backup_001"
    result = replay(root)
    save(root / "public-example.json", result)
    print(json.dumps(result))
