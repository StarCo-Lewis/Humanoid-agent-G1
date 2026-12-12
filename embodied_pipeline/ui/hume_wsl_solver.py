"""Use the Linux build of Fast Downward from the native Windows field console."""
import json
import os
from pathlib import Path
import subprocess
import sys


class WslFastDownwardSolver:
    def __init__(self, hume_root, executable):
        self.hume_root = hume_root
        self.executable = str(executable)

    def solve(self, domain, problem, *, optimal=False):
        from .field_backend import wsl_path

        distro = os.environ.get("FIELD_WSL_DISTRO", "").strip()
        worker = wsl_path(Path(__file__).resolve())
        command = ["wsl.exe"] + (["-d", distro] if distro else []) + ["--exec", "/usr/bin/python3", "-B",
                   worker, wsl_path(self.hume_root), self.executable]
        payload = json.dumps({"domain": domain, "problem": problem, "optimal": optimal})
        try:
            response = subprocess.run(command, input=payload.encode("utf-8"), capture_output=True,
                                      timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("WSL Fast Downward did not return within 60 seconds") from exc
        if response.returncode:
            detail = response.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"WSL Fast Downward failed ({response.returncode}): {detail[-1500:]}")
        return json.loads(response.stdout)


if __name__ == "__main__":
    root, driver = sys.argv[1:]
    sys.path.insert(0, root)
    from hume.planning.solver import FastDownwardSolver

    data = json.load(sys.stdin)
    solver = FastDownwardSolver(executable=driver, fallback_to_satisficing=False)
    print(json.dumps(solver.solve(data["domain"], data["problem"], optimal=data["optimal"])))
