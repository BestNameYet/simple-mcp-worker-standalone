#!/usr/bin/env python3
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import uuid

DEFAULT_STATE_DIR = Path("/tmp/detached_bash_jobs")


def _build_command_string(argv: list[str]) -> str:
    if not argv:
        return ""
    if len(argv) == 1:
        return argv[0]
    return " ".join(shlex.quote(arg) for arg in argv)


def _runner_script(job_id: str, job_dir: Path) -> str:
    q_dir = repr(str(job_dir))
    q_id = repr(job_id)
    lines = [
        "#!/usr/bin/env python3",
        "from datetime import datetime, timezone",
        "import json",
        "import os",
        "from pathlib import Path",
        "import subprocess",
        "",
        "job_dir = Path(" + q_dir + ")",
        "job_id = " + q_id,
        "script_path = job_dir / \"command.sh\"",
        "stdout_path = job_dir / \"stdout.log\"",
        "stderr_path = job_dir / \"stderr.log\"",
        "exit_code_path = job_dir / \"exit_code.txt\"",
        "status_path = job_dir / \"status.json\"",
        "",
        "started_at = datetime.now(timezone.utc).isoformat()",
        "status_path.write_text(",
        "    json.dumps(",
        "        {",
        "            \"jobId\": job_id,",
        "            \"status\": \"running\",",
        "            \"runnerPid\": os.getpid(),",
        "            \"startedAt\": started_at,",
        "        },",
        "        indent=2,",
        "    ),",
        "    encoding=\"utf-8\",",
        ")",
        "",
        "with open(stdout_path, \"ab\", buffering=0) as out_f, open(stderr_path, \"ab\", buffering=0) as err_f:",
        "    proc = subprocess.run([\"bash\", str(script_path)], stdin=subprocess.DEVNULL, stdout=out_f, stderr=err_f)",
        "",
        "code = proc.returncode",
        "finished_at = datetime.now(timezone.utc).isoformat()",
        "exit_code_path.write_text(str(code) + chr(10), encoding=\"utf-8\")",
        "status_path.write_text(",
        "    json.dumps(",
        "        {",
        "            \"jobId\": job_id,",
        "            \"status\": \"completed\" if code == 0 else \"failed\",",
        "            \"runnerPid\": os.getpid(),",
        "            \"exitCode\": code,",
        "            \"startedAt\": started_at,",
        "            \"finishedAt\": finished_at,",
        "        },",
        "        indent=2,",
        "    ),",
        "    encoding=\"utf-8\",",
        ")",
    ]
    return chr(10).join(lines) + chr(10)


def launch_detached(command: str, state_dir: Path = DEFAULT_STATE_DIR) -> dict[str, object]:
    job_id = uuid.uuid4().hex[:12]
    job_dir = state_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    script_path = job_dir / "command.sh"
    stdout_path = job_dir / "stdout.log"
    stderr_path = job_dir / "stderr.log"
    exit_code_path = job_dir / "exit_code.txt"
    status_path = job_dir / "status.json"
    runner_path = job_dir / "_detached_runner.py"

    nl = chr(10)
    script_path.write_text(command if command.endswith(nl) else command + nl, encoding="utf-8")
    stdout_path.write_text("", encoding="utf-8")
    stderr_path.write_text("", encoding="utf-8")
    runner_path.write_text(_runner_script(job_id, job_dir), encoding="utf-8")
    os.chmod(runner_path, 0o700)

    status_path.write_text(
        json.dumps({"jobId": job_id, "status": "spawning", "runnerPid": None}, indent=2),
        encoding="utf-8",
    )

    proc = subprocess.Popen(
        [sys.executable, str(runner_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )

    return {
        "ok": True,
        "jobId": job_id,
        "runnerPid": proc.pid,
        "status": "spawned",
        "command": command,
        "jobDir": str(job_dir),
        "statusFile": str(status_path),
        "stdoutLog": str(stdout_path),
        "stderrLog": str(stderr_path),
        "exitCodeFile": str(exit_code_path),
    }


def main(argv: list[str] | None = None) -> int:
    raw_args = sys.argv[1:] if argv is None else argv
    command = _build_command_string(raw_args)
    if not command.strip():
        print(json.dumps({"ok": False, "error": "Usage: python3 detached.py <args...>"}, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(launch_detached(command), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
