# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Best-practice checks and CLI for paas-charm 2.x 12-factor charms and rocks.

Required checks fail the run. Recommended checks are reported as warnings and only fail the run
with ``--strict``.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from paas_charm_v2.check import (
    analyse_custom_relations,
    check_charm_base,
    check_custom_relations,
    check_paas_charm_pin,
    check_paas_config_files,
    check_rock_base,
    locked_paas_charm_versions,
    paas_charm_specifier,
)
from paas_charm_v2.paas_config import check_env_templates
from paas_charm_v2.project import CharmProject, Project, RockProject, discover
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from twelvefactor_v2_best_practices.env_remap import (
    Remap,
    find_charm_remaps,
    find_rock_environment_remaps,
    find_shell_remaps,
    suggest,
)

REQUIRED = "required"
RECOMMENDED = "recommended"

CHECKS: dict[str, tuple[str, str]] = {
    "charm-base": (REQUIRED, "Charm on Ubuntu 26.04 LTS"),
    "rock-base": (REQUIRED, "Rock on Ubuntu 26.04 LTS"),
    "paas-charm-pin": (REQUIRED, "paas-charm pinned to 2.x only"),
    "custom-relations": (REQUIRED, "Relations follow the CustomRelation contract"),
    "paas-config": (REQUIRED, "paas-config.yaml"),
    "env-remap": (REQUIRED, "Environment remapping in paas-config.yaml"),
    "env-templates": (REQUIRED, "Environment templates in paas-config.yaml"),
    "custom-relation-practices": (RECOMMENDED, "CustomRelation practices"),
    "relation-optionality": (RECOMMENDED, "Explicit relation optionality"),
    "charm-metadata": (RECOMMENDED, "Charm metadata"),
    "charm-config": (RECOMMENDED, "Charm config options"),
    "rock-metadata": (RECOMMENDED, "Rock metadata"),
    "dashboards": (RECOMMENDED, "Grafana dashboards"),
}

CHARM_METADATA_KEYS = ("name", "title", "summary", "description")
CHARM_LINK_KEYS = ("documentation", "issues", "source", "contact")
ROCK_METADATA_KEYS = ("name", "version", "summary", "description", "platforms")
SECRET_LIKE_OPTION = re.compile(r"(password|passwd|token|secret|api[-_]?key|private[-_]?key)")


@dataclass(frozen=True)
class CheckResult:
    """Result of one check."""

    slug: str
    severity: str
    name: str
    findings: tuple[str, ...]
    skip_reason: str | None = None


@dataclass(frozen=True)
class Report:
    """Best-practice report for one repository."""

    root: Path
    framework: str | None
    checks: tuple[CheckResult, ...]

    def findings(self, severity: str) -> list[str]:
        """Return the findings of every check with ``severity``."""
        return [f for c in self.checks if c.severity == severity for f in c.findings]


def _relative(path: Path, root: Path) -> str:
    """Return ``path`` relative to ``root`` when possible."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _owning_charm(project: Project, path: Path) -> CharmProject | None:
    """Return the charm whose directory contains ``path``, preferring the closest one."""
    candidates = [charm for charm in project.charms if path.is_relative_to(charm.directory)]
    return max(candidates, key=lambda charm: len(charm.directory.parts), default=None)


def check_env_remap(project: Project) -> list[str]:
    """Return remapping code that paas-config.yaml ``config.options`` or ``env`` replaces."""
    remaps: list[Remap] = find_shell_remaps(project)
    for rock in project.rocks:
        remaps += find_rock_environment_remaps(rock, project.root)
    for item in project.charms:
        remaps += find_charm_remaps(item, project.root)
    findings = []
    for remap in remaps:
        what = (
            f"remaps {remap.source} to {remap.destination}"
            if remap.source and remap.destination
            else "overrides environment generation"
        )
        charm = _owning_charm(project, remap.path)
        findings.append(
            f"{remap.location}: {what}; replace it in paas-config.yaml with "
            f"{suggest(remap, charm)} and delete the remapping code"
        )
    return findings


# The paas-charm release that introduced ``env`` templates.
ENV_MIN_VERSION = "2.0b4"
# Representative releases at or above ENV_MIN_VERSION; a pin holding the feature admits one.
ENV_CANDIDATES = (ENV_MIN_VERSION, "2.0", "2.1", "2.9.9", "3.0a1")


def _admits_env_templates(specifier: str) -> bool:
    """True if the specifier can resolve to a paas-charm release that supports ``env``."""
    try:
        parsed = SpecifierSet(specifier)
    except InvalidSpecifier:
        return False
    return any(parsed.contains(c, prereleases=True) for c in ENV_CANDIDATES)


def check_env_templates_check(charm: CharmProject, root: Path) -> list[str]:
    """Return violations for the charm's ``env`` templates and their version support."""
    config = charm.paas_config or {}
    env = config.get("env")
    if env is None:
        return []
    prefix = _relative(charm.directory, root)
    where = "paas-config.yaml" if prefix in ("", ".") else f"{prefix}/paas-config.yaml"
    findings: list[str] = []
    if not env:
        findings.append(f"{where}: env is empty; remove it")
    specifier = paas_charm_specifier(charm)
    if specifier is not None and not _admits_env_templates(str(specifier)):
        findings.append(
            f"{where}: uses env templates, which need paas-charm>={ENV_MIN_VERSION}; "
            f"the pin {str(specifier)!r} cannot resolve to it"
        )
    for version in locked_paas_charm_versions(charm):
        try:
            too_old = Version(version) < Version(ENV_MIN_VERSION)
        except InvalidVersion:
            too_old = True
        if too_old:
            findings.append(
                f"{where}: uses env templates, which need paas-charm>={ENV_MIN_VERSION}; "
                f"uv.lock pins {version!r}, run `uv lock`"
            )
    options = (charm.charmcraft.get("config") or {}).get("options") or {}
    option_types = {
        str(name): (body or {}).get("type") if isinstance(body, dict) else None
        for name, body in options.items()
    }
    endpoints = {
        str(name)
        for section in ("requires", "provides", "peers")
        for name in (charm.charmcraft.get(section) or {})
    } | {"ingress", "peers"}
    findings += [
        f"{prefix}/{violation}" if prefix not in ("", ".") else violation
        for violation in check_env_templates(env, option_types, endpoints, charm.oauth_endpoints)
    ]
    return findings


def check_relation_optionality(charm: CharmProject, root: Path) -> list[str]:
    """Return ``requires`` endpoints that do not set ``optional`` explicitly."""
    where = _relative(charm.directory / "charmcraft.yaml", root)
    return [
        f"{where}: requires.{name} does not set optional; state whether the app runs without it"
        for name, body in (charm.charmcraft.get("requires") or {}).items()
        if not isinstance(body, dict) or "optional" not in body
    ]


def check_charm_metadata(charm: CharmProject, root: Path) -> list[str]:
    """Return missing charm metadata fields and links."""
    where = _relative(charm.directory / "charmcraft.yaml", root)
    findings = [
        f"{where}: missing {key}" for key in CHARM_METADATA_KEYS if not charm.charmcraft.get(key)
    ]
    links = charm.charmcraft.get("links") or {}
    findings += [f"{where}: missing links.{key}" for key in CHARM_LINK_KEYS if not links.get(key)]
    return findings


def check_charm_config(charm: CharmProject, root: Path) -> list[str]:
    """Return config options without descriptions or with secrets in plain options."""
    where = _relative(charm.directory / "charmcraft.yaml", root)
    findings = []
    options: dict[str, Any] = (charm.charmcraft.get("config") or {}).get("options") or {}
    for name, body in options.items():
        body = body if isinstance(body, dict) else {}
        if not body.get("description"):
            findings.append(f"{where}: config option {name!r} has no description")
        if body.get("type") == "string" and SECRET_LIKE_OPTION.search(str(name)):
            findings.append(
                f"{where}: config option {name!r} looks like a credential; use type: secret"
            )
    return findings


def check_rock_metadata(rock: RockProject, root: Path) -> list[str]:
    """Return missing rock metadata fields."""
    where = _relative(rock.directory / "rockcraft.yaml", root)
    return [f"{where}: missing {key}" for key in ROCK_METADATA_KEYS if not rock.rockcraft.get(key)]


def check_dashboards(charm: CharmProject, root: Path) -> list[str]:
    """Return invalid Grafana dashboards shipped next to the framework's default one."""
    directories = (
        charm.directory / "cos_custom" / "grafana_dashboards",
        charm.directory / "grafana_dashboards",
    )
    dashboards = [
        path
        for directory in directories
        if directory.is_dir()
        for path in sorted(directory.glob("*.json"))
    ]
    findings = []
    for path in dashboards:
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            findings.append(f"{_relative(path, root)}: invalid JSON: {exc}")
    return findings


def build_report(project: Project) -> Report:
    """Run every check against a discovered project."""
    root = project.root
    results: list[CheckResult] = []

    def add(slug: str, findings: list[str], skip: str | None = None) -> None:
        severity, name = CHECKS[slug]
        results.append(CheckResult(slug, severity, name, tuple(findings), skip))

    def per_charm(slug: str, check: Any) -> None:
        if not project.charms:
            add(slug, [], "no charmcraft.yaml found")
            return
        add(slug, [f for c in project.charms for f in check(c, root)])

    def per_rock(slug: str, check: Any) -> None:
        if not project.rocks:
            add(slug, [], "no rockcraft.yaml found")
            return
        add(slug, [f for r in project.rocks for f in check(r, root)])

    per_charm("charm-base", check_charm_base)
    per_rock("rock-base", check_rock_base)
    per_charm("paas-charm-pin", check_paas_charm_pin)
    per_charm("custom-relations", check_custom_relations)
    if project.charms:
        add("paas-config", check_paas_config_files(project, validate_env=False))
    else:
        add("paas-config", [], "no charmcraft.yaml found")
    per_charm("env-templates", check_env_templates_check)
    add("env-remap", check_env_remap(project))
    per_charm("custom-relation-practices", lambda c, r: analyse_custom_relations(c, r).practices)
    per_charm("relation-optionality", check_relation_optionality)
    per_charm("charm-metadata", check_charm_metadata)
    per_charm("charm-config", check_charm_config)
    per_rock("rock-metadata", check_rock_metadata)
    per_charm("dashboards", check_dashboards)

    parse_errors = [e for item in (*project.charms, *project.rocks) for e in item.parse_errors]
    if parse_errors:
        results.insert(0, CheckResult("parse", REQUIRED, "Project files", tuple(parse_errors)))
    return Report(root=root, framework=project.framework, checks=tuple(results))


def format_report(report: Report, verbose: bool = False) -> str:
    """Render a report as human-readable text."""
    lines = [f"{report.root}", f"  framework: {report.framework or 'unknown'}"]
    for check in report.checks:
        if not check.findings:
            if verbose:
                state = f"skipped ({check.skip_reason})" if check.skip_reason else "ok"
                lines.append(f"  - {check.name}: {state}")
            continue
        mark = "✗" if check.severity == REQUIRED else "!"
        lines.append(f"  {mark} {check.name} [{check.slug}, {check.severity}]")
        lines.extend(f"      {finding}" for finding in check.findings)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Run the validator CLI."""
    parser = argparse.ArgumentParser(
        description="Check a paas-charm 2.x 12-factor repository against best practices."
    )
    parser.add_argument("paths", nargs="*", type=Path, help="repository or project directories")
    parser.add_argument("--verbose", action="store_true", help="show passing and skipped checks")
    parser.add_argument("--check", action="append", help="only run the named check (repeatable)")
    parser.add_argument("--list-checks", action="store_true", help="list check slugs and exit")
    parser.add_argument(
        "--strict", action="store_true", help="also fail on recommended-check findings"
    )
    args = parser.parse_args(argv)

    if args.list_checks:
        print("\n".join(f"{slug} ({severity})" for slug, (severity, _) in CHECKS.items()))
        return 0
    if not args.paths:
        parser.print_usage(sys.stderr)
        print("error: no directories given", file=sys.stderr)
        return 2
    if args.check:
        unknown = sorted(set(args.check) - set(CHECKS))
        if unknown:
            print(f"error: unknown check(s): {', '.join(unknown)}", file=sys.stderr)
            return 2

    failed = False
    for path in args.paths:
        report = build_report(discover(path.resolve()))
        if args.check:
            report = Report(
                root=report.root,
                framework=report.framework,
                checks=tuple(c for c in report.checks if c.slug in args.check),
            )
        print(format_report(report, verbose=args.verbose))
        failed = failed or bool(report.findings(REQUIRED))
        if args.strict:
            failed = failed or bool(report.findings(RECOMMENDED))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
