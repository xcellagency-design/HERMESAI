"""Record the host and tool versions. Reads no secrets and prints no environment variables."""
import os
import platform
import shutil
import subprocess
import sys


def _out(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()[0]
    except Exception:
        return "not available"


def inspect():
    mem = {}
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                key, value = line.split(":")
                mem[key] = int(value.split()[0]) // 1024
    except OSError:
        pass
    ollama = shutil.which("ollama")
    return {
        "os": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": sys.version.split()[0],
        "cpus": os.cpu_count(),
        "ram_total_mb": mem.get("MemTotal"),
        "ram_available_mb": mem.get("MemAvailable"),
        "node": _out(["node", "--version"]),
        "git": _out(["git", "--version"]),
        "docker_cli": bool(shutil.which("docker")),
        "ollama": _out([ollama, "--version"]) if ollama else "not installed",
        "local_models": _out([ollama, "list"]) if ollama else "none (Ollama not installed)",
        "runtime_context_limit": "not measured (no local model loaded)",
    }
