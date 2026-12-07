# 12factor-v2-best-practices

Checks a 12-factor app repository on `paas-charm` 2.x against Platform Engineering best
practices. It reuses the `paas-charm-v2` checks for the base, the `paas-charm` pin, custom
relations and `paas-config.yaml`, and adds checks for environment variable remapping, which
`paas-config.yaml` handles natively since `paas-charm` 2.0b4.

Layout (`src/twelvefactor_v2_best_practices/`):

- `env_remap.py`: discovery of remapping code and the `paas-config.yaml` entry that replaces it.
- `check.py`: the checks and CLI.

## Usage

Requires Python >= 3.11.

```shell
uvx --from "git+https://github.com/canonical/platform-engineering@12factor-v2-best-practices/v<version>#subdirectory=validators/12factor-v2-best-practices" \
  12factor-v2-best-practices /path/to/repo
```

Exit codes: `0` no required findings, `1` required findings (or recommended findings with
`--strict`), `2` no directories given or bad arguments.
Flags: `--verbose`, `--strict`, `--check <slug>`, `--list-checks`.

## What it checks

| Slug | Severity | Checks |
| --- | --- | --- |
| `charm-base` | required | `charmcraft.yaml` declares `base: ubuntu@26.04` (from `paas-charm-v2`). |
| `rock-base` | required | `rockcraft.yaml` uses `base: ubuntu@26.04`, or `base: bare` with `build-base: ubuntu@26.04` (from `paas-charm-v2`). |
| `paas-charm-pin` | required | `paas-charm` is pinned to 2.x only and locked to a 2.x release, with `requires-python >= 3.14` (from `paas-charm-v2`). |
| `custom-relations` | required | Every non-built-in `requires` endpoint is a registered `paas_charm.relations.CustomRelation` that follows the contract: registration, `relation_name`, explicit `optional`, no `__init__` override, `setup` implemented, `relation=` on relation errors, `ensure_ready` raising only relation errors, no late charm attributes, no direct relation observers (from `paas-charm-v2`). |
| `paas-config` | required | `paas-config.yaml` exists and matches the schema (from `paas-charm-v2`); `env` templates are reported under `env-templates`. |
| `env-templates` | required | `env` is non-empty; templates use only static lookups and declared options; relation references use declared endpoints and known fields of built-in relations, and are rejected for custom relations, whose data paas-charm does not expose (the `paas-config` schema check reports them here rather than twice); and `paas-charm` can resolve to 2.0b4 or later, which introduced `env`. |
| `env-remap` | required | No shell script, `rockcraft.yaml` command, `services.*.environment` entry or charm code copies a generated variable (`FLASK_*`, `DJANGO_*`, `APP_*`, `POSTGRESQL_DB_*`, `MYSQL_DB_*`, `MONGODB_DB_*`, `VALKEY_DB_*`, `RABBITMQ_*`, `S3_*`, `SAML_*`, `SMTP_*`, `OTEL_*`, `OPENFGA_*`) into another name, and the charm does not override `_gen_environment`. Each finding suggests the `config.options` or `env` entry that replaces it. |
| `custom-relation-practices` | recommended | `setup` wires `on_change`; `gen_environment` does not raise, returns strings and does not overwrite generated variables; environment relations override `ensure_ready`; types come from `paas_charm.relations`; `custom_relations` is a literal list. |
| `relation-optionality` | recommended | Every `requires` endpoint sets `optional` explicitly. |
| `charm-metadata` | recommended | `name`, `title`, `summary`, `description` and `links.documentation`, `links.issues`, `links.source`, `links.contact` are set. |
| `charm-config` | recommended | Every config option has a description, and credential-like `string` options use `type: secret`. |
| `rock-metadata` | recommended | `name`, `version`, `summary`, `description` and `platforms` are set. |
| `dashboards` | recommended | Dashboards in `cos_custom/grafana_dashboards/` or `grafana_dashboards/` are valid JSON. `paas-charm` already ships a framework dashboard, so none are required. |

## Known deviations

- Remap detection is a heuristic over `*.sh` files, `rockcraft.yaml` text and `src/**/*.py` of
  the charm. Application code that falls back between variables is not detected; the skill's
  review checklist covers it.
- Suggestions map database fields, `*_BASE_URL`, `*_PORT` and framework-prefixed config options.
  Other sources get a generic `env` template to complete by hand.
- Charmcraft and Rockcraft are not invoked; only the project files are read.

## Development

```shell
uv run --project validators --all-packages pytest validators/12factor-v2-best-practices
```
