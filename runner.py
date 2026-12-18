"""Run untrusted classroom code inside short-lived, network-isolated Docker containers."""
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path


class RunnerError(Exception):
    pass


LANGUAGES = {
    "python": {
        "image": "python:3.12-alpine",
        "filename": "main.py",
        "command": "python -I /workspace/main.py",
    },
    "javascript": {
        "image": "node:22-alpine",
        "filename": "main.js",
        "command": "node /workspace/main.js",
    },
    "c": {
        "image": "gcc:14",
        "filename": "main.c",
        "command": "mkdir -p /tmp/build && gcc -O2 /workspace/main.c -o /tmp/build/program && /tmp/build/program",
    },
    "cpp": {
        "image": "gcc:14",
        "filename": "main.cpp",
        "command": "mkdir -p /tmp/build && g++ -std=c++17 -O2 /workspace/main.cpp -o /tmp/build/program && /tmp/build/program",
    },
    "java": {
        "image": "eclipse-temurin:21-jdk",
        "filename": "Main.java",
        "command": "mkdir -p /tmp/build && javac -J-Xmx128m -d /tmp/build /workspace/Main.java && java -Xmx128m -cp /tmp/build Main",
    },
}

TIME_LIMIT_SECONDS = 8
OUTPUT_LIMIT_BYTES = 16_000


def run_code(language, source, stdin=""):
    if not shutil.which("docker"):
        raise RunnerError(
            "Docker was not found. Install Docker Engine and make sure the account "
            "running CodeTogether can execute the docker command."
        )
    if language not in LANGUAGES:
        raise RunnerError("Unsupported language. Choose Python, JavaScript, C, C++, or Java.")

    spec = LANGUAGES[language]
    container_name = "codetogether-" + uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix="codetogether-") as temp_dir:
        source_path = Path(temp_dir) / spec["filename"]
        source_path.write_text(source, encoding="utf-8")
        os.chmod(temp_dir, 0o755)
        os.chmod(source_path, 0o644)

        # Pulling an image is a one-time setup step; keep it outside the run timeout.
        try:
            inspect = subprocess.run(
                ["docker", "image", "inspect", spec["image"]],
                capture_output=True, text=True, timeout=10, check=False,
            )
            if inspect.returncode != 0:
                pull = subprocess.run(
                    ["docker", "pull", spec["image"]],
                    capture_output=True, text=True, timeout=180, check=False,
                )
                if pull.returncode != 0:
                    detail = (pull.stderr or pull.stdout or "").strip()
                    raise RunnerError("Could not download Docker image: " + detail[:1200])
        except subprocess.TimeoutExpired as exc:
            raise RunnerError("Docker image setup timed out. Check your internet connection and retry.") from exc

        command = [
            "docker", "run", "--rm", "--init",
            "--name", container_name,
            "--network", "none",
            "--memory", "256m",
            "--memory-swap", "256m",
            "--cpus", "1",
            "--pids-limit", "64",
            "--ulimit", "nofile=64:64",
            "--ulimit", "fsize=2048:2048",
            "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "65534:65534",
            "--workdir", "/workspace",
            "--mount", f"type=bind,src={temp_dir},dst=/workspace,readonly",
            spec["image"],
            "sh", "-c", spec["command"],
        ]

        started = time.monotonic()
        try:
            completed = subprocess.run(
                command,
                input=stdin,
                text=True,
                capture_output=True,
                timeout=TIME_LIMIT_SECONDS + 2,
                check=False,
            )
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "kill", container_name],
                capture_output=True,
                timeout=3,
                check=False,
            )
            raise RunnerError(
                f"Execution exceeded the {TIME_LIMIT_SECONDS}-second time limit. "
                "The container was stopped."
            )
        except OSError as exc:
            raise RunnerError(f"Could not start Docker: {exc}") from exc
        finally:
            # Covers interrupted or failed Docker CLI sessions as well.
            subprocess.run(
                ["docker", "rm", "-f", container_name],
                capture_output=True,
                timeout=3,
                check=False,
            )

        elapsed_ms = round((time.monotonic() - started) * 1000)
        if completed.returncode == 125:
            detail = (completed.stderr or "").strip()
            if "pull access denied" in detail.lower() or "manifest unknown" in detail.lower():
                raise RunnerError("Could not download the language image. Check Docker image access.")
            if "cannot connect" in detail.lower() or "daemon" in detail.lower():
                raise RunnerError("Docker is installed but its daemon is not running.")
            raise RunnerError(detail[:2000] or "Docker could not start the execution container.")

        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        truncated = len(stdout.encode("utf-8", errors="replace")) + len(
            stderr.encode("utf-8", errors="replace")
        ) > OUTPUT_LIMIT_BYTES
        if truncated:
            stdout = stdout[:OUTPUT_LIMIT_BYTES]
            stderr = stderr[:OUTPUT_LIMIT_BYTES]

        return {
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": completed.returncode,
            "duration_ms": elapsed_ms,
            "timed_out": False,
            "truncated": truncated,
        }
