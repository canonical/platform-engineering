# Copyright 2026 Canonical Ltd.
# See LICENSE file for licensing details.

"""Schema validation for the charm-owned ``paas-config.yaml`` file.

The schema mirrors the ``paas-charm`` 2.0 reference documentation: top-level
``port``, ``metrics-port``, ``metrics-path``, ``framework_logging_format``,
``prometheus``, ``relations``, ``config`` and (since 2.0b4) ``env`` keys.
"""

import re
from collections.abc import Mapping
from typing import Any

import jinja2
from jinja2 import nodes

TOP_LEVEL_KEYS = frozenset(
    {
        "port",
        "metrics-port",
        "metrics-path",
        "framework_logging_format",
        "prometheus",
        "config",
        "relations",
        "env",
    }
)

# Template fields exposed by built-in relations in paas-charm 2.0b4, mirroring
# ``paas_charm.template_context.template_endpoints``. Relations wrapped from an interface library
# expose that library's model fields, which cannot be checked statically.
DATABASE_FIELDS = frozenset(
    {
        "uris",
        "connect_string",
        "scheme",
        "netloc",
        "path",
        "params",
        "query",
        "fragment",
        "username",
        "password",
        "hostname",
        "port",
        "name",
    }
)
BUILT_IN_TEMPLATE_FIELDS: dict[str, frozenset[str]] = {
    "postgresql": DATABASE_FIELDS,
    "mysql": DATABASE_FIELDS,
    "mongodb": DATABASE_FIELDS,
    "rabbitmq": (DATABASE_FIELDS - {"name"}) | {"hostnames", "vhost", "connect_strings"},
    "valkey": (DATABASE_FIELDS - {"name"})
    | {"mode", "version", "read_only_endpoints", "sentinel_endpoints"},
    "s3": frozenset(
        {
            "access_key",
            "secret_key",
            "region",
            "storage_class",
            "bucket",
            "endpoint",
            "path",
            "tls_ca_chain",
            "attributes",
        }
    ),
    "tracing": frozenset({"endpoint", "service_name"}),
    "ingress": frozenset({"url"}),
    "peers": frozenset({"fqdns"}),
}
OAUTH_TEMPLATE_FIELDS = frozenset(
    {
        "client_id",
        "client_secret",
        "issuer_url",
        "authorization_endpoint",
        "token_endpoint",
        "userinfo_endpoint",
        "jwks_endpoint",
        "scopes",
        "provider_name",
        "redirect_path",
        "redirect_uri",
        "user_name_attribute",
    }
)
INTERFACE_BACKED_TEMPLATE_ENDPOINTS = frozenset({"openfga", "smtp", "saml", "http-proxy"})
APP_TEMPLATE_FIELDS = frozenset({"name", "base_url", "port"})

# Structured framework logging is only implemented for the Gunicorn/Uvicorn frameworks.
STRUCTURED_LOGGING_FRAMEWORKS = frozenset({"flask", "django", "fastapi"})

_METRICS_PATH = re.compile(r"^/[A-Za-z0-9\-._~!$&'()*+,;=:@%/]*$")


def _check_port(key: str, value: Any) -> list[str]:
    """Return violations for a port field."""
    if not isinstance(value, int) or isinstance(value, bool):
        return [f"paas-config.yaml: {key} must be an integer"]
    if not 1 <= value <= 65535:
        return [f"paas-config.yaml: {key} must be between 1 and 65535"]
    return []


def _check_prometheus(section: Any) -> list[str]:
    """Return violations for the ``prometheus`` section."""
    if not isinstance(section, dict):
        return ["paas-config.yaml: prometheus must be a mapping"]
    unknown = set(section) - {"scrape_configs"}
    violations = [
        f"paas-config.yaml: unknown prometheus field: {name}" for name in sorted(unknown)
    ]
    jobs = section.get("scrape_configs")
    if jobs is None:
        return violations
    if not isinstance(jobs, list):
        return [*violations, "paas-config.yaml: prometheus.scrape_configs must be a list"]
    seen: set[str] = set()
    for index, job in enumerate(jobs):
        where = f"prometheus.scrape_configs[{index}]"
        if not isinstance(job, dict):
            violations.append(f"paas-config.yaml: {where} must be a mapping")
            continue
        job_name = job.get("job_name")
        if not isinstance(job_name, str) or not job_name:
            violations.append(f"paas-config.yaml: {where}.job_name is required")
        elif job_name in seen:
            violations.append(f"paas-config.yaml: duplicate scrape job_name: {job_name}")
        else:
            seen.add(job_name)
        static_configs = job.get("static_configs")
        if not isinstance(static_configs, list) or not static_configs:
            violations.append(f"paas-config.yaml: {where}.static_configs is required")
            continue
        for static_index, static in enumerate(static_configs):
            static_where = f"{where}.static_configs[{static_index}]"
            if not isinstance(static, dict):
                violations.append(f"paas-config.yaml: {static_where} must be a mapping")
                continue
            targets = static.get("targets")
            if not isinstance(targets, list) or not targets:
                violations.append(f"paas-config.yaml: {static_where}.targets is required")
    return violations


def _check_config(section: Any, declared_options: Mapping[str, str | None] | None) -> list[str]:
    """Return violations for the ``config.options`` environment variable mappings.

    ``declared_options`` maps each option declared in ``charmcraft.yaml`` to its type. When it
    is None, the option names and types are not checked.
    """
    if not isinstance(section, dict):
        return ["paas-config.yaml: config must be a mapping"]
    unknown = set(section) - {"options"}
    violations = [f"paas-config.yaml: unknown config field: {name}" for name in sorted(unknown)]
    options = section.get("options")
    if options is None:
        return violations
    if not isinstance(options, dict):
        return [*violations, "paas-config.yaml: config.options must be a mapping"]
    destinations: dict[str, str] = {}
    for name, mapping in options.items():
        where = f"config.options.{name}"
        if declared_options is not None and str(name) not in declared_options:
            violations.append(
                f"paas-config.yaml: {where} does not match a config option declared in "
                "charmcraft.yaml"
            )
        if not isinstance(mapping, dict):
            violations.append(f"paas-config.yaml: {where} must be a mapping")
            continue
        fields = set(mapping) & {"env-var", "secret-env-vars"}
        if len(fields) != 1 or set(mapping) - fields:
            violations.append(
                f"paas-config.yaml: {where} must use exactly one of env-var or secret-env-vars"
            )
            continue
        option_type = (declared_options or {}).get(str(name))
        if "env-var" in mapping and option_type == "secret":
            violations.append(
                f"paas-config.yaml: {where} is a secret option; map it with secret-env-vars"
            )
        elif "secret-env-vars" in mapping and option_type not in (None, "secret"):
            violations.append(
                f"paas-config.yaml: {where} is a {option_type} option; map it with env-var"
            )
        if "env-var" in mapping:
            targets = {str(name): mapping["env-var"]}
        else:
            if not isinstance(mapping["secret-env-vars"], dict):
                violations.append(f"paas-config.yaml: {where}.secret-env-vars must be a mapping")
                continue
            targets = {f"{name}.{key}": value for key, value in mapping["secret-env-vars"].items()}
        for source, destination in targets.items():
            if not isinstance(destination, str) or not destination or "=" in destination:
                violations.append(
                    f"paas-config.yaml: config.options.{source} maps to an invalid environment "
                    "variable name"
                )
                continue
            if destination in destinations:
                violations.append(
                    f"paas-config.yaml: duplicate environment variable destination "
                    f"{destination} ({destinations[destination]} and {source})"
                )
            else:
                destinations[destination] = source
    return violations


def _check_relations(section: Any, oauth_endpoints: set[str] | None) -> list[str]:
    """Validate the static OAuth settings supported since 2.0b3."""
    if not isinstance(section, dict):
        return ["paas-config.yaml: relations must be a mapping"]
    violations = []
    for endpoint, settings in section.items():
        where = f"paas-config.yaml: relations.{endpoint}"
        if oauth_endpoints is not None and endpoint not in oauth_endpoints:
            violations.append(f"{where} must name a requires endpoint with interface oauth")
        if not isinstance(settings, dict):
            violations.append(f"{where} must be a mapping")
            continue
        for key in settings.keys() - {"redirect-path", "scopes"}:
            violations.append(f"{where}: unknown field {key!r}")
        if "redirect-path" in settings:
            path = settings["redirect-path"]
            if not isinstance(path, str) or not path:
                violations.append(f"{where}.redirect-path must be a non-empty string")
        if "scopes" in settings:
            scopes = settings["scopes"]
            if (
                not isinstance(scopes, list)
                or "openid" not in scopes
                or any(not isinstance(s, str) or not s or re.search(r"\s", s) for s in scopes)
            ):
                violations.append(
                    f"{where}.scopes must list non-empty strings without whitespace, "
                    "including openid"
                )
    return violations


# Templates are only parsed for validation, never rendered.
_JINJA = jinja2.Environment(autoescape=True)


def _template_path(node: nodes.Expr) -> tuple[str, ...]:
    """Return the static lookup path of a template expression."""
    if isinstance(node, nodes.Name):
        return (node.name,)
    if isinstance(node, nodes.Getattr):
        return (*_template_path(node.node), node.attr)
    if (
        isinstance(node, nodes.Getitem)
        and isinstance(node.arg, nodes.Const)
        and isinstance(node.arg.value, str)
    ):
        return (*_template_path(node.node), node.arg.value)
    raise ValueError("expected a static field lookup using dot notation or quoted keys")


def parse_env_template(source: str) -> list[tuple[str, ...]]:
    """Return the static lookup paths referenced by an ``env`` template.

    Raises:
        ValueError: If the template uses syntax that paas-charm 2.0b4 rejects.
    """
    if "\0" in source:
        raise ValueError("template cannot contain NUL")
    try:
        tree = _JINJA.parse(source)
    except jinja2.TemplateSyntaxError as exc:
        raise ValueError(exc.message or "invalid Jinja syntax") from exc
    paths: list[tuple[str, ...]] = []
    for output in tree.body:
        if not isinstance(output, nodes.Output):
            raise ValueError("only Jinja output expressions are supported")
        for node in output.nodes:
            if isinstance(node, nodes.TemplateData):
                continue
            if isinstance(node, nodes.Filter):
                if not (
                    node.name == "default"
                    and node.node is not None
                    and len(node.args) == 1
                    and isinstance(node.args[0], nodes.Const)
                    and isinstance(node.args[0].value, str)
                    and not (node.kwargs or node.dyn_args or node.dyn_kwargs)
                ):
                    raise ValueError("expected default('literal string') after a field lookup")
                node = node.node
            paths.append(_template_path(node))
    return paths


def _env_reference_error(
    path: tuple[str, ...],
    declared_options: Mapping[str, str | None] | None,
    endpoints: Mapping[str, frozenset[str] | None] | None,
) -> str | None:
    """Return why a template reference is invalid, or None.

    ``endpoints`` maps every endpoint available to templates to its known fields, or None when
    they come from an interface library. A declared endpoint with no fields is a relation whose
    data paas-charm does not expose to templates.
    """
    match path:
        case ("app", field):
            return None if field in APP_TEMPLATE_FIELDS else "unknown application field"
        case ("config", option, *keys):
            if declared_options is None:
                return None
            if option not in declared_options:
                return f"unknown charm configuration option {option!r}"
            if declared_options[option] == "secret":
                return None if len(keys) == 1 else "secret options require one content key"
            return "only secret options can be indexed" if keys else None
        case ("relations", endpoint, field):
            if endpoints is None:
                return None
            if endpoint not in endpoints:
                return "unknown relation endpoint"
            fields = endpoints[endpoint]
            if fields is None:
                return None
            if not fields:
                return "relation does not expose template fields"
            if field not in fields:
                return "unknown built-in relation field"
            return None
        case _:
            return "unknown namespace; use app, config or relations"


def check_env_templates(
    section: Any,
    declared_options: Mapping[str, str | None] | None = None,
    endpoints: Mapping[str, frozenset[str] | None] | None = None,
) -> list[str]:
    """Return violations for the ``env`` templates added in paas-charm 2.0b4."""
    return _check_env(section, declared_options, endpoints)


def _check_env(
    section: Any,
    declared_options: Mapping[str, str | None] | None,
    endpoints: Mapping[str, frozenset[str] | None] | None,
) -> list[str]:
    """Return violations for the ``env`` templates added in paas-charm 2.0b4."""
    if not isinstance(section, dict):
        return ["paas-config.yaml: env must be a mapping"]
    violations: list[str] = []
    for name, template in section.items():
        where = f"paas-config.yaml: env.{name}"
        if not isinstance(name, str) or not name or "=" in name or "\0" in name:
            violations.append(f"paas-config.yaml: env has an invalid variable name {name!r}")
            continue
        if not isinstance(template, str):
            violations.append(f"{where} must be a string; quote values that start with {{{{")
            continue
        try:
            paths = parse_env_template(template)
        except ValueError as exc:
            violations.append(f"{where}: {exc}")
            continue
        for path in paths:
            error = _env_reference_error(path, declared_options, endpoints)
            if error:
                violations.append(f"{where}: {'.'.join(path)}: {error}")
    return violations


def check_paas_config(
    config: dict[str, Any],
    framework: str | None = None,
    declared_options: Mapping[str, str | None] | None = None,
    oauth_endpoints: set[str] | None = None,
    endpoints: Mapping[str, frozenset[str] | None] | None = None,
    validate_env: bool = True,
) -> list[str]:
    """Return violations for a parsed ``paas-config.yaml`` document.

    ``validate_env`` is False when the caller reports ``env`` findings separately.
    """
    violations = [
        f"paas-config.yaml: unknown top-level field: {name}"
        for name in sorted(set(config) - TOP_LEVEL_KEYS)
    ]
    for key in ("port", "metrics-port"):
        if key in config:
            violations += _check_port(key, config[key])
    if "metrics-path" in config:
        path = config["metrics-path"]
        if not isinstance(path, str) or not _METRICS_PATH.match(path):
            violations.append("paas-config.yaml: metrics-path must be a slash-prefixed HTTP path")
    if "framework_logging_format" in config:
        value = config["framework_logging_format"]
        if value != "json":
            violations.append("paas-config.yaml: framework_logging_format must be json")
        elif framework is not None and framework not in STRUCTURED_LOGGING_FRAMEWORKS:
            violations.append(
                f"paas-config.yaml: framework_logging_format: json is not supported for "
                f"the {framework} framework"
            )
    if "prometheus" in config:
        violations += _check_prometheus(config["prometheus"])
    if "config" in config:
        violations += _check_config(config["config"], declared_options)
    if "relations" in config:
        violations += _check_relations(config["relations"], oauth_endpoints)
    if validate_env and "env" in config:
        violations += _check_env(config["env"], declared_options, endpoints)
    return violations
