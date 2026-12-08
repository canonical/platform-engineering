# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Tests for the 12-factor paas-charm 2.x best-practice checker."""

from pathlib import Path

import pytest
from paas_charm_v2.project import discover
from twelvefactor_v2_best_practices.check import (
    RECOMMENDED,
    REQUIRED,
    build_report,
    main,
)

CHARMCRAFT = """\
name: flask-k8s
type: charm
title: Flask app
summary: A Flask app.
description: A Flask app charm.
links:
  documentation: https://example.com/docs
  issues: https://example.com/issues
  source: https://example.com/source
  contact: team@example.com
base: ubuntu@26.04
extensions:
  - flask-framework
platforms:
  amd64:
config:
  options:
    app-secret-key:
      type: secret
      description: Secret key.
    log-level:
      type: string
      description: Log level.
    credentials:
      type: secret
      description: API credentials.
containers:
  app:
    resource: app-image
peers:
  peers:
    interface: peers
requires:
  postgresql:
    interface: postgresql_client
    optional: false
resources:
  app-image:
    type: oci-image
parts:
  charm:
    source: .
    plugin: uv
    build-snaps:
      - astral-uv
"""

PYPROJECT = """\
[project]
name = "flask-k8s"
version = "0.1.0"
requires-python = ">=3.14"
dependencies = ["paas-charm>=2.0b1,<3"]
"""

PAAS_CONFIG = """\
port: 8000
metrics-port: 9102
metrics-path: /metrics
"""

ROCKCRAFT = """\
name: flask-app
version: "0.1"
summary: A Flask app.
description: A Flask app rock.
base: ubuntu@26.04
platforms:
  amd64:
extensions:
  - flask-framework
"""


def write_project(
    root: Path,
    charmcraft: str = CHARMCRAFT,
    paas_config: str = PAAS_CONFIG,
    rockcraft: str = ROCKCRAFT,
    pyproject: str = PYPROJECT,
    **files: str,
) -> Path:
    """Create a compliant charm and rock, then write extra files relative to ``root``."""
    charm = root / "charm"
    (charm / "grafana_dashboards").mkdir(parents=True)
    (charm / "charmcraft.yaml").write_text(charmcraft)
    (charm / "pyproject.toml").write_text(pyproject)
    (charm / "uv.lock").write_text("")
    (charm / "paas-config.yaml").write_text(paas_config)
    (charm / "grafana_dashboards" / "app.json").write_text("{}")
    (root / "rockcraft.yaml").write_text(rockcraft)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def findings(root: Path, slug: str) -> list[str]:
    """Return the findings of one check."""
    report = build_report(discover(root))
    return [f for c in report.checks if c.slug == slug for f in c.findings]


def test_compliant_project_has_no_findings(tmp_path: Path) -> None:
    report = build_report(discover(write_project(tmp_path)))
    assert report.findings(REQUIRED) == []
    assert report.findings(RECOMMENDED) == []


def test_old_base_and_pin_are_required_findings(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        charmcraft=CHARMCRAFT.replace("ubuntu@26.04", "ubuntu@24.04"),
        rockcraft=ROCKCRAFT.replace("ubuntu@26.04", "ubuntu@24.04"),
    )
    assert findings(tmp_path, "charm-base")
    assert findings(tmp_path, "rock-base")


def test_hand_coded_relation_is_reported(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        charmcraft=CHARMCRAFT.replace(
            "resources:\n", "  billing:\n    interface: billing\n    optional: true\nresources:\n"
        ),
        **{
            "charm/src/charm.py": (
                "self.framework.observe(self.on.billing_relation_changed, self._on_billing)\n"
            )
        },
    )
    result = "\n".join(findings(tmp_path, "custom-relations"))
    assert "observes billing_relation_changed directly" in result
    assert "requires.billing is not a built-in relation" in result


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        (
            "entrypoint.sh",
            'export DATABASE_URL="$POSTGRESQL_DB_CONNECT_STRING"\nexec gunicorn app:app\n',
            'env: {DATABASE_URL: "{{ relations.postgresql.connect_string }}"}',
        ),
        (
            "bin/start.sh",
            "LOG_LEVEL=${FLASK_LOG_LEVEL:-info} exec flask run\n",
            "env: {LOG_LEVEL: \"{{ config['log-level'] | default('info') }}\"}",
        ),
        (
            "start.sh",
            "export LOG_LEVEL=$FLASK_LOG_LEVEL\n",
            "config.options: {log-level: {env-var: LOG_LEVEL}}",
        ),
        (
            "start.sh",
            "export PUBLIC_URL=${FLASK_BASE_URL}\n",
            'env: {PUBLIC_URL: "{{ app.base_url }}"}',
        ),
        (
            "start.sh",
            "export AWS_ACCESS_KEY_ID=$S3_ACCESS_KEY\n",
            'env: {AWS_ACCESS_KEY_ID: "{{ relations.s3.access_key }}"}',
        ),
        (
            "start.sh",
            "export API_KEY=$FLASK_CREDENTIALS\n",
            "config.options: {credentials: {secret-env-vars: {<key>: API_KEY}}}",
        ),
    ],
)
def test_shell_remaps_are_reported(tmp_path: Path, name: str, content: str, expected: str) -> None:
    write_project(tmp_path, **{f"charm/{name}": content})
    result = findings(tmp_path, "env-remap")
    assert len(result) == 1
    assert expected in result[0]
    assert result[0].startswith(f"charm/{name}:")


def test_rockcraft_service_environment_remap(tmp_path: Path) -> None:
    rockcraft = ROCKCRAFT + (
        "services:\n  worker:\n    override: replace\n    command: celery worker\n"
        "    environment:\n      BROKER_URL: ${RABBITMQ_CONNECT_STRING}\n"
    )
    write_project(tmp_path, rockcraft=rockcraft)
    result = "\n".join(findings(tmp_path, "env-remap"))
    assert "services.worker.environment.BROKER_URL" in result
    assert "RABBITMQ_CONNECT_STRING to BROKER_URL" in result


def test_rockcraft_command_remap(tmp_path: Path) -> None:
    rockcraft = ROCKCRAFT + (
        "services:\n  web:\n    override: replace\n"
        "    command: bash -c 'export DB=$POSTGRESQL_DB_HOSTNAME; exec app'\n"
    )
    write_project(tmp_path, rockcraft=rockcraft)
    result = "\n".join(findings(tmp_path, "env-remap"))
    assert "relations.postgresql.hostname" in result


def test_charm_environment_override_is_reported(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        **{
            "charm/src/charm.py": (
                "class Charm:\n"
                "    def _gen_environment(self):\n"
                "        env = super()._gen_environment()\n"
                '        env["DATABASE_URL"] = env["POSTGRESQL_DB_CONNECT_STRING"]\n'
                "        return env\n"
            )
        },
    )
    result = "\n".join(findings(tmp_path, "env-remap"))
    assert "charm/src/charm.py:2: overrides environment generation" in result
    assert "charm/src/charm.py:4: remaps POSTGRESQL_DB_CONNECT_STRING to DATABASE_URL" in result


def test_same_name_and_unrelated_assignments_are_ignored(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        **{
            "charm/a.sh": 'export FLASK_DEBUG="$FLASK_DEBUG"\nexport HOME=$HOME_DIR\n',
            "charm/src/charm.py": (
                'env["X"] = "static"\n'
                "class Billing(CustomRelation):\n"
                "    def gen_environment(self):\n"
                "        return {}\n"
            ),
        },
    )
    assert findings(tmp_path, "env-remap") == []


def test_invalid_env_template_is_reported_once(tmp_path: Path) -> None:
    write_project(tmp_path, paas_config=PAAS_CONFIG + 'env:\n  X: "{{ relations.redis.url }}"\n')
    assert findings(tmp_path, "paas-config") == []
    assert any(
        "env.X: relations.redis.url: unknown relation endpoint" in f
        for f in findings(tmp_path, "env-templates")
    )


def test_env_templates_need_two_b_zero_b_four(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        paas_config=PAAS_CONFIG + "env:\n  LOG: \"{{ config['log-level'] }}\"\n",
        pyproject=PYPROJECT.replace("paas-charm>=2.0b1,<3", "paas-charm==2.0b1"),
    )
    result = "\n".join(findings(tmp_path, "env-templates"))
    assert "need paas-charm>=2.0b4" in result


def test_env_templates_skip_when_absent(tmp_path: Path) -> None:
    write_project(tmp_path)
    assert findings(tmp_path, "env-templates") == []


def test_empty_env_is_reported(tmp_path: Path) -> None:
    write_project(tmp_path, paas_config=PAAS_CONFIG + "env: {}\n")
    assert "env is empty" in findings(tmp_path, "env-templates")[0]


def test_recommended_findings(tmp_path: Path) -> None:
    charmcraft = (
        CHARMCRAFT.replace("title: Flask app\n", "")
        .replace("    optional: false\n", "")
        .replace("      description: Log level.\n", "")
        .replace("resources:\n", "  extra:\n    interface: extra\nresources:\n")
    )
    charmcraft = charmcraft.replace(
        "    log-level:\n", "    db-password:\n      type: string\n    log-level:\n"
    )
    rockcraft = ROCKCRAFT.replace('version: "0.1"\n', "")
    write_project(tmp_path, charmcraft=charmcraft, rockcraft=rockcraft)
    (tmp_path / "charm" / "grafana_dashboards" / "app.json").write_text("{")
    assert findings(tmp_path, "charm-metadata") == ["charm/charmcraft.yaml: missing title"]
    assert len(findings(tmp_path, "relation-optionality")) == 2
    config = "\n".join(findings(tmp_path, "charm-config"))
    assert "'log-level' has no description" in config
    assert "'db-password' looks like a credential" in config
    assert findings(tmp_path, "rock-metadata") == ["rockcraft.yaml: missing version"]
    assert "invalid JSON" in findings(tmp_path, "dashboards")[0]


def test_dashboards_are_found_in_cos_custom(tmp_path: Path) -> None:
    write_project(tmp_path)
    custom = tmp_path / "charm" / "cos_custom" / "grafana_dashboards"
    custom.mkdir(parents=True)
    (custom / "app.json").write_text("{")
    assert (
        "cos_custom/grafana_dashboards/app.json: invalid JSON"
        in findings(tmp_path, "dashboards")[0]
    )


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_project(tmp_path)
    assert main([str(tmp_path)]) == 0
    (tmp_path / "charm" / "grafana_dashboards" / "app.json").write_text("{")
    assert main([str(tmp_path)]) == 0
    assert main([str(tmp_path), "--strict"]) == 1
    (tmp_path / "run.sh").write_text("export DB=$MYSQL_DB_NAME\n")
    assert main([str(tmp_path)]) == 1
    assert main([str(tmp_path), "--check", "charm-base"]) == 0
    assert main([str(tmp_path), "--check", "nope"]) == 2
    assert main([]) == 2
    assert main(["--list-checks"]) == 0
    assert "env-remap (required)" in capsys.readouterr().out


def test_custom_relation_contract_and_practices(tmp_path: Path) -> None:
    charmcraft = CHARMCRAFT.replace(
        "resources:\n", "  billing:\n    interface: billing\nresources:\n"
    )
    source = (
        "class Billing(CustomRelation):\n"
        '    relation_name = "billing"\n'
        "    def setup(self, on_change):\n"
        "        pass\n"
        "    def gen_environment(self):\n"
        '        return {"BILLING_PORT": 8080}\n'
        "class Charm(paas_charm.flask.Charm):\n"
        "    custom_relations = [Billing]\n"
    )
    write_project(tmp_path, charmcraft=charmcraft, **{"charm/src/charm.py": source})
    contract = "\n".join(findings(tmp_path, "custom-relations"))
    assert "requires.billing has no explicit optional" in contract
    practices = "\n".join(findings(tmp_path, "custom-relation-practices"))
    assert "never calls on_change" in practices
    assert "non-string value 8080" in practices
    assert "does not override ensure_ready" in practices


def test_remap_suggestion_uses_the_owning_charm(tmp_path: Path) -> None:
    write_project(tmp_path)
    other = tmp_path / "other"
    (other / "src").mkdir(parents=True)
    (other / "charmcraft.yaml").write_text(
        CHARMCRAFT.replace("name: flask-k8s", "name: other-k8s").replace(
            "    log-level:\n      type: string\n      description: Log level.\n", ""
        )
    )
    (other / "paas-config.yaml").write_text(PAAS_CONFIG)
    (other / "start.sh").write_text("export LOG_LEVEL=$FLASK_LOG_LEVEL\n")
    (tmp_path / "charm" / "start.sh").write_text("export LEVEL=$FLASK_LOG_LEVEL\n")
    result = findings(tmp_path, "env-remap")
    by_location = {line.split(":", 1)[0]: line for line in result}
    assert "config.options: {log-level: {env-var: LEVEL}}" in by_location["charm/start.sh"]
    assert "config.options" not in by_location["other/start.sh"]
