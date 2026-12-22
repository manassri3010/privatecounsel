"""scripts/preflight.sh (#95), run against fake nvidia-smi, docker, df and ss so it needs no GPU server."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / "scripts" / "preflight.sh"
SECRET = "a" * 64

FAKES = {
    "nvidia-smi": 'echo "${FAKE_GPU-NVIDIA L4, 23034, 580.65.06}"',
    "docker": r'''
case "$*" in
  "info") [ -z "$FAKE_NO_DAEMON" ] ;;
  "info --format {{json .Runtimes}}") echo "${FAKE_RUNTIMES-{\"nvidia\":{},\"runc\":{}}}" ;;
  "info --format {{json .CDISpecDirs}}") echo '["/etc/cdi"]' ;;
  "info --format {{.DockerRootDir}}") echo / ;;
  "version --format {{.Server.Version}}") echo 29.1.0 ;;
  "compose version --short") echo "${FAKE_COMPOSE-2.40.0}" ;;
  "compose ps --status running --services") echo "${FAKE_RUNNING-}" ;;
esac''',
    "df": 'printf "Filesystem 1024-blocks Used Available Capacity Mounted\\n/dev/sda1 1 1 %s 1%% /\\n" "${FAKE_FREE_KB-104857600}"',
    "ss": 'echo "${FAKE_LISTEN-}"',
}


@pytest.fixture
def run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in FAKES.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)

    def run(env_lines=None, **fakes):
        env_file = tmp_path / "test.env"
        lines = env_lines if env_lines is not None else [
            "LLM_BASE_URL=http://vllm:8000/v1", "LLM_MODEL=Qwen/Qwen3-8B-AWQ",
            f"VLLM_API_KEY={SECRET}", f"POSTGRES_PASSWORD={SECRET}", "VLLM_TAG=v0.32.0"]
        env_file.write_text("\n".join(lines) + "\n")
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "ENV_FILE": str(env_file),
               **{f"FAKE_{k.upper()}": v for k, v in fakes.items()}}
        return subprocess.run(["bash", str(PREFLIGHT)], capture_output=True, text=True, env=env)
    return run


def failures(r):
    return [line.strip() for line in r.stdout.splitlines() if line.strip().startswith("FAIL")]


def test_a_ready_server_passes(run):
    r = run()
    assert r.returncode == 0, r.stdout
    assert failures(r) == []
    assert "Ready: docker compose --profile gpu up -d" in r.stdout


def test_an_old_driver_needs_the_cu129_image(run):
    r = run(gpu="NVIDIA L4, 23034, 570.133.20")
    assert r.returncode == 1
    assert "VLLM_TAG=v0.32.0-cu129" in r.stdout
    lines = ["LLM_BASE_URL=http://vllm:8000/v1", "LLM_MODEL=Qwen/Qwen3-8B-AWQ", f"VLLM_API_KEY={SECRET}",
             f"POSTGRES_PASSWORD={SECRET}", "VLLM_TAG=v0.32.0-cu129"]
    assert run(lines, gpu="NVIDIA L4, 23034, 570.133.20").returncode == 0


def test_a_small_gpu_fails(run):
    assert any("16384 MiB" in f for f in failures(run(gpu="NVIDIA T4, 16384, 580.65.06")))


@pytest.mark.parametrize("fakes, expected", [
    ({"no_daemon": "1"}, "Docker daemon isn't reachable"),
    ({"compose": "2.17.2"}, "older than 2.20"),
    ({"runtimes": '{"runc":{}}'}, "no NVIDIA runtime"),
    ({"free_kb": str(10 * 1024 * 1024)}, "under 50 GB"),
    ({"listen": "LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:*"}, "port 8080 is already in use"),
])
def test_each_problem_is_reported(run, fakes, expected):
    r = run(**fakes)
    assert r.returncode == 1
    assert any(expected in f for f in failures(r)), r.stdout


def test_the_port_is_fine_when_this_stack_holds_it(run):
    assert run(listen="LISTEN 0 4096 0.0.0.0:8080 0.0.0.0:*", running="db\napi").returncode == 0


@pytest.mark.parametrize("value", ["", "change-me"])
def test_placeholder_secrets_fail(run, value):
    lines = ["LLM_BASE_URL=http://vllm:8000/v1", "LLM_MODEL=Qwen/Qwen3-8B-AWQ", f"VLLM_API_KEY={value}",
             f"POSTGRES_PASSWORD={SECRET}"]
    r = run(lines)
    assert r.returncode == 1
    assert any("VLLM_API_KEY is empty or still 'change-me'" in f for f in failures(r))


def test_secrets_are_never_printed(run):
    r = run()
    assert SECRET not in r.stdout + r.stderr


def test_a_missing_env_file_fails(run, tmp_path):
    env = {"PATH": os.environ["PATH"], "ENV_FILE": str(tmp_path / "nope.env")}
    r = subprocess.run(["bash", str(PREFLIGHT)], capture_output=True, text=True, env=env)
    assert r.returncode == 1
    assert "nope.env not found" in r.stdout


def test_the_install_guide_only_names_scripts_and_docs_that_exist():
    import re
    guide = (ROOT / "docs" / "install.md").read_text()
    for script in set(re.findall(r"scripts/[\w.-]+\.sh", guide)):
        assert (ROOT / script).is_file(), script
    for link in set(re.findall(r"\]\(([\w.-]+\.md)\)", guide)):
        assert (ROOT / "docs" / link).is_file(), link
