from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    repository = Path(__file__).resolve().parents[1]
    wheels = sorted((repository / "dist").glob("ares-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"Expected exactly one ARES wheel in dist/, found {len(wheels)}")

    with tempfile.TemporaryDirectory(prefix="ares-wheel-smoke-") as temporary:
        environment = Path(temporary) / "venv"
        subprocess.run(
            [sys.executable, "-m", "venv", str(environment)],
            check=True,
        )
        if os.name == "nt":
            scripts = environment / "Scripts"
            python = scripts / "python.exe"
            executable = scripts / "ares.exe"
        else:
            scripts = environment / "bin"
            python = scripts / "python"
            executable = scripts / "ares"

        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "--disable-pip-version-check",
                "install",
                str(wheels[0]),
            ],
            check=True,
        )
        result = subprocess.run(
            [str(executable), "--help"],
            check=True,
            text=True,
            capture_output=True,
        )
        if "ARES - Autonomous Research & Ethical Security" not in result.stdout:
            raise SystemExit("Installed ARES CLI did not return the expected help output")

    print("Wheel installation and ARES CLI smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
