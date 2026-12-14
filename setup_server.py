#!/usr/bin/env python3
"""One-time Windows setup helper for JSW PR-to-PO Control Tower.

Creates a project-local virtual environment, installs pinned-by-range
requirements, creates runtime folders and prepares .env from .env.example.
It never overwrites an existing .env and never provisions user accounts.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VENV_DIR = BASE_DIR / ".venv"
ENV_FILE = BASE_DIR / ".env"
ENV_EXAMPLE = BASE_DIR / ".env.example"


def run(command: list[str]) -> None:
    print("\n> " + " ".join(f'"{x}"' if " " in x else x for x in command))
    subprocess.run(command, cwd=BASE_DIR, check=True)


def main() -> int:
    if sys.version_info < (3, 11):
        print("ERROR: Python 3.11 or newer is required.", file=sys.stderr)
        return 2
    if not (BASE_DIR / "requirements.txt").is_file():
        print("ERROR: requirements.txt not found. Run this script from the complete project checkout.", file=sys.stderr)
        return 2

    if not VENV_DIR.exists():
        run([sys.executable, "-m", "venv", str(VENV_DIR)])
    else:
        print(f"Using existing virtual environment: {VENV_DIR}")

    python = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print("ERROR: virtual environment Python executable was not created.", file=sys.stderr)
        return 2

    run([str(python), "-m", "pip", "install", "--upgrade", "pip"])
    run([str(python), "-m", "pip", "install", "-r", str(BASE_DIR / "requirements.txt")])

    (BASE_DIR / "PO_Database").mkdir(exist_ok=True)
    (BASE_DIR / "logs").mkdir(exist_ok=True)
    (BASE_DIR / "backups").mkdir(exist_ok=True)

    if not ENV_FILE.exists():
        if not ENV_EXAMPLE.is_file():
            print("ERROR: .env.example is missing; cannot prepare environment file.", file=sys.stderr)
            return 2
        shutil.copyfile(ENV_EXAMPLE, ENV_FILE)
        print("Created .env from .env.example. Edit it with values approved by JSW IT.")
    else:
        print("Existing .env preserved; it was not overwritten.")

    print("\nSETUP COMPLETE")
    print("1. Review and edit .env.")
    print("2. Start once with: .venv\\Scripts\\python run_server.py")
    print("3. After the database is initialised, stop the server and provision the approved Super Admin once:")
    print("   .venv\\Scripts\\python provision_super_admin.py --email approved.admin@jsw.in")
    print("4. For normal operation, start only: .venv\\Scripts\\python run_server.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
