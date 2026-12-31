"""The compose template renders valid compose YAML with and without its optional blocks.

The rendered file is what the deploy hands to ``docker compose`` on the production host, so a
broken guard or a misindented block has to fail here rather than mid-deploy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader
import yaml

TEMPLATES = Path(__file__).resolve().parents[2] / "devops" / "ansible" / "templates"
BASE_VARS = {
    "app_name": "progress",
    "registry_url": "192.168.5.200:5001",
    "image_name": "progress",
    "image_tag": "main",
    "container_user": "1000:1000",
    "host_port": "5053",
    "container_state_home": "/app/data",
    "cron": "30 8,22 * * *",
}
BUGSINK_HOST = "bugsink.lan.bytehome.fun:192.168.5.50"


def _render_service(**extra) -> dict[str, Any]:
    env = Environment(loader=FileSystemLoader(TEMPLATES), keep_trailing_newline=True)
    rendered = env.get_template("docker-compose.yml.j2").render({**BASE_VARS, **extra})
    return yaml.safe_load(rendered)["services"]["progress"]


def test_minimal_render_carries_no_optional_block():
    service = _render_service()

    assert "extra_hosts" not in service
    assert service["restart"] == "always"
    assert service["healthcheck"]["test"][1:] == ["curl", "-fsS", "http://localhost:5000/readyz"]


def test_extra_hosts_pins_lan_names_into_the_container():
    service = _render_service(progress_extra_hosts=[BUGSINK_HOST])

    assert service["extra_hosts"] == [BUGSINK_HOST]


def test_observability_blocks_compose_with_extra_hosts():
    service = _render_service(
        env="staging",
        progress_otlp_endpoint="http://192.168.5.57:4318",
        progress_otlp_token="secret",
        bugsink_dsn="http://key@bugsink.lan.bytehome.fun:8770/1",
        kuma_push_url="http://kuma.example/push",
        progress_extra_hosts=[BUGSINK_HOST],
    )

    environment = service["environment"]
    assert "PROGRESS_OBSERVABILITY__BUGSINK__DSN=http://key@bugsink.lan.bytehome.fun:8770/1" in environment
    assert "OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=staging" in environment
    assert any(item.startswith("OTEL_EXPORTER_OTLP_ENDPOINT=") for item in environment)
    assert service["extra_hosts"] == [BUGSINK_HOST]
