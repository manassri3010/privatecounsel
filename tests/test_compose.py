"""docker-compose.yml keeps vLLM off the network and won't start with placeholder secrets (#77)."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "check-secrets.sh"
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]


def check(**env):
    return subprocess.run(["sh", str(CHECK), *env], capture_output=True, text=True,
                          env={"PATH": os.environ["PATH"], **{k: v for k, v in env.items() if v is not None}})


def test_vllm_publishes_no_port():
    assert "ports" not in COMPOSE["vllm"]


def test_the_database_is_published_on_localhost_only():
    assert all(p.startswith("127.0.0.1:") for p in COMPOSE["db"]["ports"])


@pytest.mark.parametrize("service, checker, secret", [("vllm", "check-vllm-secrets", "VLLM_API_KEY"),
                                                      ("db", "check-db-secrets", "POSTGRES_PASSWORD")])
def test_each_service_waits_for_its_secret_check(service, checker, secret):
    assert COMPOSE[service]["depends_on"][checker] == {"condition": "service_completed_successfully"}
    assert COMPOSE[checker]["command"][-1] == secret
    assert COMPOSE[checker].get("profiles") == COMPOSE[service].get("profiles")  # starts whenever its service does


@pytest.mark.parametrize("value", ["change-me", "", None])
def test_a_placeholder_or_missing_secret_is_refused(value):
    r = check(VLLM_API_KEY=value)
    assert r.returncode == 1
    assert "VLLM_API_KEY" in r.stderr and "openssl rand" in r.stderr


def test_a_real_secret_passes_and_is_never_printed():
    secret = "3f9c1a7e0b2d4c6e8a1f3b5d7c9e0a2b"
    r = check(VLLM_API_KEY=secret, POSTGRES_PASSWORD=secret[::-1])
    assert r.returncode == 0
    assert secret not in r.stdout + r.stderr and secret[::-1] not in r.stdout + r.stderr


def test_one_bad_secret_among_several_is_refused_without_printing_the_good_one():
    r = check(VLLM_API_KEY="3f9c1a7e0b2d4c6e8a1f3b5d7c9e0a2b", POSTGRES_PASSWORD="change-me")
    assert r.returncode == 1
    assert "POSTGRES_PASSWORD" in r.stderr and "3f9c1a7e" not in r.stdout + r.stderr


@pytest.mark.parametrize("service", ["vllm", "db", "api"])
def test_long_running_services_have_a_healthcheck_and_restart(service):
    assert COMPOSE[service]["healthcheck"]["test"]
    assert COMPOSE[service]["restart"] == "unless-stopped"


def test_the_api_waits_for_a_healthy_database_but_not_for_vllm():
    assert COMPOSE["api"]["depends_on"] == {"db": {"condition": "service_healthy"}}


def test_the_secret_checks_run_once_and_are_not_restarted():
    assert all("restart" not in COMPOSE[s] for s in ("check-vllm-secrets", "check-db-secrets"))
