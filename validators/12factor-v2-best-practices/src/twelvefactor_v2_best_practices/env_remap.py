# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Find code that remaps paas-charm generated environment variables.

Since paas-charm 2.0b4, ``paas-config.yaml`` renames config options with ``config.options`` and
builds any other variable with ``env`` templates, so wrapper scripts, rock service environments
and charm code that copy generated variables into new names are no longer needed.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from paas_charm_v2.project import SKIPPED_DIRECTORIES, CharmProject, Project, RockProject

DATABASES = ("postgresql", "mysql", "mongodb")
# Relations whose generated variables are ``<PREFIX><FIELD>`` with a lowercase template field.
RELATION_FIELD_PREFIXES = {
    "VALKEY_DB_": "valkey",
    "RABBITMQ_": "rabbitmq",
    "S3_": "s3",
    "SMTP_": "smtp",
    "SAML_": "saml",
    "OPENFGA_": "openfga",
}
DATABASE_FIELDS = (
    "CONNECT_STRING",
    "SCHEME",
    "NETLOC",
    "PATH",
    "PARAMS",
    "QUERY",
    "FRAGMENT",
    "USERNAME",
    "PASSWORD",
    "HOSTNAME",
    "PORT",
    "NAME",
)
FRAMEWORK_PREFIXES = ("FLASK_", "DJANGO_", "APP_")
RELATION_PREFIXES = (
    "POSTGRESQL_DB_",
    "MYSQL_DB_",
    "MONGODB_DB_",
    "VALKEY_DB_",
    "REDIS_DB_",
    "RABBITMQ_",
    "S3_",
    "SAML_",
    "SMTP_",
    "OTEL_",
    "OPENFGA_",
)
GENERATED_PREFIXES = FRAMEWORK_PREFIXES + RELATION_PREFIXES

_GENERATED = "(?:" + "|".join(GENERATED_PREFIXES) + ")[A-Z0-9_]+"
_SHELL_ASSIGNMENT = re.compile(
    r"(?:^|[\s;&|(])(?:export\s+)?(?P<dest>[A-Za-z_][A-Za-z0-9_]*)="
    r"[\"']?\$\{?(?P<src>" + _GENERATED + r")(?::?-(?P<default>[^}\"']*))?\}?"
)
_ENV_REFERENCE = re.compile(r"\$\{?(?P<src>" + _GENERATED + r")(?::?-(?P<default>[^}\"']*))?\}?")
_PYTHON_ASSIGNMENT = re.compile(
    r"\[\s*[\"'](?P<dest>[A-Za-z_][A-Za-z0-9_]*)[\"']\s*\]\s*=\s*(?P<rhs>.+)$"
)
_PYTHON_SOURCE = re.compile(r"[\"'](?P<src>" + _GENERATED + r")[\"']")
# CustomRelation subclasses legitimately define gen_environment; only the charm hook counts.
_ENV_OVERRIDE = re.compile(r"def\s+_gen_environment\s*\(")


@dataclass(frozen=True)
class Remap:
    """One place where a generated environment variable is copied into another name."""

    path: Path
    location: str
    destination: str | None
    source: str | None
    default: str | None = None


def _relative(path: Path, root: Path) -> str:
    """Return ``path`` relative to ``root`` when possible."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _line(text: str, index: int) -> int:
    """Return the 1-based line number of ``index`` in ``text``."""
    return text.count("\n", 0, index) + 1


def _shell_files(root: Path) -> list[Path]:
    """Return shell scripts under ``root``, skipping build and VCS directories."""
    return [
        path
        for path in sorted(root.rglob("*.sh"))
        if path.is_file()
        and not any(part in SKIPPED_DIRECTORIES for part in path.relative_to(root).parts)
    ]


def _scan_shell(path: Path, text: str, where: str) -> list[Remap]:
    """Return remaps in shell text."""
    remaps = []
    for match in _SHELL_ASSIGNMENT.finditer(text):
        if match["dest"] == match["src"]:
            continue
        remaps.append(
            Remap(
                path=path,
                location=f"{where}:{_line(text, match.start('dest'))}",
                destination=match["dest"],
                source=match["src"],
                default=match["default"],
            )
        )
    return remaps


def find_shell_remaps(project: Project) -> list[Remap]:
    """Return remaps in shell scripts and in ``rockcraft.yaml`` commands."""
    remaps: list[Remap] = []
    for path in _shell_files(project.root):
        text = path.read_text(encoding="utf-8", errors="replace")
        remaps += _scan_shell(path, text, _relative(path, project.root))
    for rock in project.rocks:
        path = rock.directory / "rockcraft.yaml"
        remaps += _scan_shell(
            path,
            path.read_text(encoding="utf-8", errors="replace"),
            _relative(path, project.root),
        )
    return remaps


def find_rock_environment_remaps(rock: RockProject, root: Path) -> list[Remap]:
    """Return ``services.*.environment`` entries that copy a generated variable."""
    where = _relative(rock.directory / "rockcraft.yaml", root)
    remaps = []
    services: dict[str, Any] = rock.rockcraft.get("services") or {}
    for service, body in services.items():
        environment = (body or {}).get("environment") or {}
        if not isinstance(environment, dict):
            continue
        for name, value in environment.items():
            match = _ENV_REFERENCE.search(str(value))
            if match and match["src"] != name:
                remaps.append(
                    Remap(
                        path=rock.directory / "rockcraft.yaml",
                        location=f"{where}: services.{service}.environment.{name}",
                        destination=str(name),
                        source=match["src"],
                        default=match["default"],
                    )
                )
    return remaps


def find_charm_remaps(charm: CharmProject, root: Path) -> list[Remap]:
    """Return charm code that overrides or edits the generated environment."""
    remaps = []
    for source in charm.charm_sources:
        text = source.read_text(encoding="utf-8", errors="replace")
        where = _relative(source, root)
        for match in _ENV_OVERRIDE.finditer(text):
            remaps.append(
                Remap(
                    path=source,
                    location=f"{where}:{_line(text, match.start())}",
                    destination=None,
                    source=None,
                )
            )
        for match in re.finditer(r"^.*$", text, re.MULTILINE):
            assignment = _PYTHON_ASSIGNMENT.search(match.group())
            if assignment is None:
                continue
            origin = _PYTHON_SOURCE.search(assignment["rhs"])
            if origin is None or origin["src"] == assignment["dest"]:
                continue
            remaps.append(
                Remap(
                    path=source,
                    location=f"{where}:{_line(text, match.start())}",
                    destination=assignment["dest"],
                    source=origin["src"],
                )
            )
    return remaps


def _normalise(name: str) -> str:
    """Return a config option name compared without case, dashes or underscores."""
    return name.lower().replace("-", "_")


def suggest(remap: Remap, charm: CharmProject | None) -> str:
    """Return the ``paas-config.yaml`` entry that replaces ``remap``."""
    if remap.source is None or remap.destination is None:
        return "config.options or env entries for each variable the override adds"
    source = remap.source
    dest = remap.destination
    fallback = f" | default('{remap.default}')" if remap.default else ""
    for database in DATABASES:
        prefix = f"{database.upper()}_DB_"
        field = source.removeprefix(prefix)
        if source.startswith(prefix) and field in DATABASE_FIELDS:
            return f'env: {{{dest}: "{{{{ relations.{database}.{field.lower()}{fallback} }}}}"}}'
    for prefix, endpoint in RELATION_FIELD_PREFIXES.items():
        if source.startswith(prefix):
            field = source.removeprefix(prefix).lower()
            return f'env: {{{dest}: "{{{{ relations.{endpoint}.{field}{fallback} }}}}"}}'
    for prefix in FRAMEWORK_PREFIXES:
        if not source.startswith(prefix):
            continue
        rest = source.removeprefix(prefix)
        if rest == "BASE_URL":
            return f'env: {{{dest}: "{{{{ app.base_url{fallback} }}}}"}}'
        if rest == "PORT":
            return f'env: {{{dest}: "{{{{ app.port{fallback} }}}}"}}'
        options: dict[str, Any] = (
            ((charm.charmcraft.get("config") or {}).get("options") or {}) if charm else {}
        )
        for option, body in options.items():
            if _normalise(str(option)) != rest.lower():
                continue
            if isinstance(body, dict) and body.get("type") == "secret":
                return (
                    f"config.options: {{{option}: {{secret-env-vars: {{<key>: {dest}}}}}}} "
                    f"or env: {{{dest}: \"{{{{ config['{option}'].<key> }}}}\"}}"
                )
            if fallback:
                return f"env: {{{dest}: \"{{{{ config['{option}']{fallback} }}}}\"}}"
            return f"config.options: {{{option}: {{env-var: {dest}}}}}"
    return (
        f'env: {{{dest}: "{{{{ <app|config|relations>.<field>{fallback} }}}}"}} '
        f"built from the data behind {source}"
    )
