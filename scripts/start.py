"""Start local host processes, and stop only our own children on exit."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import dotenv_values

config = dotenv_values(".env")
children = []
python = [sys.executable, "-m"]


def ready(url):
    try:
        return httpx.get(url, trust_env=False, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def start(label, url, cmd, **environment):
    if not ready(url):
        child = subprocess.Popen(cmd, env={**os.environ, **environment})
        children.append(child)
        for _ in range(60):
            if child.poll() is not None:
                raise SystemExit(f"{label} exited with code {child.returncode}")
            if ready(url):
                break
            time.sleep(0.5)
        else:
            raise SystemExit(f"{label} did not become ready")
    print(label, "ready", flush=True)


def main():
    if len(config.get("RUNNER_TOKEN") or "") < 32:
        raise SystemExit("Run make workflows once before starting.")
    local = Path.home() / ".local/share/stock-intelligence/ollama/ollama"
    binary = shutil.which("ollama") or str(local)
    start(
        "Ollama",
        "http://127.0.0.1:11434/api/tags",
        [binary, "serve"],
        OLLAMA_HOST="127.0.0.1:11434",
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_MAX_LOADED_MODELS="1",
        OLLAMA_CONTEXT_LENGTH=config.get("OLLAMA_CONTEXT_WINDOW", "2048"),
        OLLAMA_NO_CLOUD="1",
    )
    model = config.get("OLLAMA_MODEL", "qwen2.5:3b")
    available = httpx.get("http://127.0.0.1:11434/api/tags", trust_env=False).json()["models"]
    if not any(m["name"] == model for m in available):
        print(f"Reports require a one-time download. Run ollama pull {model}.")
    start(
        "Workflow runner",
        "http://127.0.0.1:8765/health",
        [*python, "stock_intelligence.jobs", "serve"],
    )
    start(
        "Streamlit",
        "http://127.0.0.1:8501/_stcore/health",
        [*python, "streamlit", "run", "dashboard.py", "--server.port", "8501"],
    )
    print("Open http://127.0.0.1:8501", flush=True)
    if children:
        print("Keep this terminal open. Ctrl+C stops the host services started here.", flush=True)
    while children:
        if any(child.poll() is not None for child in children):
            raise SystemExit("A local service stopped unexpectedly.")
        time.sleep(3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
