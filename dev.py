"""Run the Enono server and frontend together. Ctrl+C stops both.

    python dev.py
"""

import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "enono_web"
WINDOWS = sys.platform == "win32"
PYTHON = HERE / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")
VITE = WEB / "node_modules" / "vite" / "bin" / "vite.js"
PORTS = {8000: "server", 5173: "frontend"}
PAGE = "http://localhost:5173"


def is_open(port):
    try:
        with socket.create_connection(("localhost", port), timeout=1):
            return True
    except OSError:
        return False


def stop(process):
    if process.poll() is not None:
        return
    if WINDOWS:
        # Django's reloader runs the server in a child process, so end the whole tree.
        command = ["taskkill", "/T", "/F", "/PID", str(process.pid)]
        subprocess.run(command, capture_output=True)
    else:
        process.terminate()
    process.wait()


def main():
    if not PYTHON.exists():
        sys.exit("The Python packages aren't installed in .venv yet.")
    if not VITE.exists():
        sys.exit(f"The frontend isn't installed. Run npm install in {WEB}")
    for port, name in PORTS.items():
        if is_open(port):
            sys.exit(f"Port {port} is already in use, so the {name} can't start. Is Enono running?")

    processes = []
    try:
        processes.append(subprocess.Popen([PYTHON, "manage.py", "runserver", "8000"], cwd=HERE))
        # Vite is started through node because npm on Windows interrupts Ctrl+C with a question.
        processes.append(subprocess.Popen([shutil.which("node") or "node", VITE], cwd=WEB))
        opened = False
        while all(process.poll() is None for process in processes):
            if not opened and all(is_open(port) for port in PORTS):
                opened = True
                print(f"\nEnono is running at {PAGE}. Press Ctrl+C to stop.\n", flush=True)
                webbrowser.open(PAGE)
            time.sleep(0.5)
        print("\nOne of the two stopped, so the other is being stopped too.")
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        for process in processes:
            stop(process)


if __name__ == "__main__":
    main()
