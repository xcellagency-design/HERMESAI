"""Thin, read-only probe of the local Hermes install. Never edits Hermes or its default profile.

It runs the Hermes CLI one-shot with a separate HERMES_HOME, so existing profiles,
sessions and scheduled jobs are untouched. With no local model configured it
reports "blocked" instead of pretending a live result.
"""
import os
import subprocess

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def probe(data_dir, timeout=120):
    exe = os.path.join(REPO, "hermes")
    if not os.path.exists(exe):
        return {"status": "blocked", "reason": "Hermes entry point not found next to this project"}
    home = os.path.join(data_dir, "hermes-test-home")
    os.makedirs(home, exist_ok=True)
    env = dict(os.environ, HERMES_HOME=home)
    for key in list(env):  # fail closed: no cloud provider keys reach the probe
        if key.endswith("_API_KEY"):
            env.pop(key)
    try:
        version = subprocess.run([exe, "--version"], env=env, capture_output=True, text=True, timeout=timeout).stdout.splitlines()
        run = subprocess.run([exe, "-z", "Reply with the single word OK."], env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "blocked", "reason": f"Hermes could not be started: {exc}"}
    text = (run.stdout + run.stderr).strip()
    if "hermes setup" in text or "model.default" in text or run.returncode != 0:
        return {"status": "blocked", "version": version[:1],
                "reason": "Hermes starts but has no model provider configured in the test home; no local model is available"}
    return {"status": "live", "version": version[:1], "reply": text[-200:]}
