"""End-to-end evaluation runner: starts app/app.py, runs tools/runner.py and tools/score.py."""
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def wait_for_health(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Server did not become healthy at {url}")


def main():
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "app" / "app.py")],
        cwd=str(ROOT),
    )
    try:
        wait_for_health("http://127.0.0.1:8000/health", timeout=45.0)
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "runner.py"),
                "--url", "http://127.0.0.1:8000/ask",
                "--questions", str(ROOT / "scenarios" / "questions.jsonl"),
                "--out", str(ROOT / "answers.jsonl"),
            ],
            cwd=str(ROOT),
            check=True,
        )
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "score.py"),
                "--key", str(ROOT / "scenarios" / "key.jsonl"),
                "--answers", str(ROOT / "answers.jsonl"),
                "--scorecard", str(ROOT / "SCORECARD.md"),
            ],
            cwd=str(ROOT),
            check=True,
        )
        print((ROOT / "SCORECARD.md").read_text(encoding="utf-8"))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
