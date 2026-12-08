# 12-factor paas-charm 2.x best practices

Each rule lists its validator check, why it matters and how to fix it.

## Contents

- [Run on Ubuntu 26.04 LTS](#run-on-ubuntu-2604-lts)
- [Pin paas-charm to 2.x](#pin-paas-charm-to-2x)
- [Implement relations as CustomRelation](#implement-relations-as-customrelation)
- [Prefer the newest paas-charm](#prefer-the-newest-paas-charm)
- [Keep env templates valid](#keep-env-templates-valid)
- [Move env remapping into paas-config.yaml](#move-env-remapping-into-paas-configyaml)
- [Fallbacks when a newer release is unavailable](#fallbacks-when-a-newer-release-is-unavailable)
- [Declare relation optionality](#declare-relation-optionality)
- [Complete charm and rock metadata](#complete-charm-and-rock-metadata)
- [Describe config options and keep credentials secret](#describe-config-options-and-keep-credentials-secret)
- [Keep Grafana dashboards valid](#keep-grafana-dashboards-valid)

## Run on Ubuntu 26.04 LTS

Checks: `charm-base`, `rock-base` (required).

`paas-charm` 2.x only runs on Ubuntu 26.04 LTS. The charm declares `base: ubuntu@26.04`; the
rock declares `base: ubuntu@26.04`, or `base: bare` with `build-base: ubuntu@26.04`. A repository
on an older base needs the `12factor-v2-upgrade` skill, not this one.

## Pin paas-charm to 2.x

Check: `paas-charm-pin` (required).

Pin `paas-charm` so it resolves to 2.x only: 1.x and 3.x must be excluded. `>=2,<3`,
`>=2.0b3,<3`, `==2.*` and `==2.0.1` all pass; `>=2` alone, `>=1,<3`, `<3` and `>=3,<4` fail.
Set `requires-python = ">=3.14"` and lock with `uv lock`.

## Prefer the newest paas-charm

Checks: `paas-charm-pin` (required), `env-templates` (required).

Before writing charm or rock code to replace a missing feature, check whether a newer
`paas-charm` has it. The charm's `pyproject.toml` pin and `uv.lock` show what it ships; a pin
that already allows the newer release only needs `uv lock`.

| Feature | Since | Use instead of |
| --- | --- | --- |
| `paas-config.yaml`, `config.options`, `CustomRelation`, `cos_custom/` | 2.0 | charm code that rewires ports, environment, relations or COS files |
| OAuth `redirect-path` and `scopes` under `relations.<endpoint>` | 2.0b3 | `<endpoint>-redirect-path` and `<endpoint>-scopes` options |
| `env` templates | 2.0b4 | wrapper scripts, `services.*.environment` copies, `_gen_environment` overrides |

To adopt one, re-lock first:

```shell
uv lock --upgrade-package paas-charm
```

The lock can hold an older release even when the pin already admits a newer one, so re-locking
is often enough. Raise the pin (`>=2.0b4,<3` for `env`) only when the pin itself blocks the
release, then re-lock again. Re-run the validator afterwards. If neither works, fall back to
[the options below](#fallbacks-when-a-newer-release-is-unavailable) and say so in the report.
Never reimplement a feature `paas-charm` provides: delete the charm code that does.

## Keep env templates valid

Check: `env-templates` (required).

`env` templates need 2.0b4 or later, so a repository that uses `env` must allow it: both the pin
and `uv.lock` must reach 2.0b4. The check also parses every template and rejects what
`paas-charm` would reject at startup: dynamic lookups, filters other than `default('text')`,
unknown namespaces, undeclared options or endpoints, unknown fields of built-in relations, and
indexing a non-secret option. Fields of `smtp`, `saml`, `openfga` and `http-proxy` come from their
interface libraries and are only checked by hand (see the review checklist).

## Implement relations as CustomRelation

Checks: `custom-relations` (required), `custom-relation-practices` (recommended).

Every `requires` endpoint that `paas-charm` does not handle itself is a
`paas_charm.relations.CustomRelation` subclass, so `paas-charm` decides readiness, status,
environment and restarts consistently. The framework instantiates each registered class as
`cls(charm)` inside `PaasCharm.__init__`, injects `context` and the required flag, and calls
`setup(on_change=...)`. The contract follows from that:

| Rule | Why | Level |
| --- | --- | --- |
| List classes, not instances, in the charm's `custom_relations` | Anything else raises `CustomRelationError` | required |
| Register every `CustomRelation` | An unregistered class is never set up | required |
| Set `relation_name` to a string literal or a module-level string constant, unique, not a built-in endpoint | `ops.Object` is keyed on it; built-ins are already handled | required |
| Declare the endpoint under `requires` with an explicit `optional` | Undeclared aborts the charm; `optional` defaults to `false` | required |
| Do not override `__init__`; put logic in `setup()` | `context` is injected after construction | required |
| Implement `setup(self, on_change)` | It is abstract | required |
| Build `RelationDataError` and `InvalidRelationDataError` with `relation=` | The constructor raises `ValueError` without it | required |
| Raise only those two from `ensure_ready()` | They block the unit; anything else fails the hook | required |
| Do not read `self.charm.<attr>` set after `super().__init__()` | Relations are set up before the charm's `__init__` body runs | required |
| Observe relation events only inside a `CustomRelation` | Hand-coded handlers bypass readiness and reconcile | required |
| Wire events to `on_change` with `self._framework_observe` | Otherwise relation changes never reconcile the workload | recommended |
| Return `{}` from `gen_environment()` instead of raising | It is called even when the relation is not ready | recommended |
| Return `dict[str, str]` with names the app reads | Pebble environments are strings; avoid overwriting `paas-charm` variables | recommended |
| Override `ensure_ready()` in relations that emit environment | Missing data then blocks with a clear status | recommended |
| Import types from `paas_charm.relations` | It is the stable public surface | recommended |

See the [custom relation migration](../../12factor-v2-upgrade/references/custom_relation_migration.md)
for a complete example.

## Move env remapping into paas-config.yaml

Check: `env-remap` (required).

`paas-charm` generates workload variables from config options (`FLASK_*`, `DJANGO_*`, `APP_*`)
and relations (`POSTGRESQL_DB_*`, `S3_*`, `SMTP_*`, ...). Applications often expect other names,
and charms used to bridge them with wrapper scripts, rock `services.*.environment` entries or
charm code. Since 2.0b4, `paas-config.yaml` does this natively, so the charm stays declarative
and the rock runs the application directly.

| Source | Use |
| --- | --- |
| A config option or secret, renamed as is | `config.options.<option>: {env-var: NAME}` or `{secret-env-vars: {<key>: NAME}}` |
| Relation data, `app` fields, several values, literal text | `env: {NAME: "{{ ... }}"}` |
| A fallback such as `${A:-x}` | `\| default('x')` in the template |

Before:

```shell
#!/bin/bash
# rock/start.sh
export DATABASE_URL="$POSTGRESQL_DB_CONNECT_STRING"
export SITE_URL="${APP_BASE_URL:-http://localhost:8080}"
export SMTP_SERVER="$SMTP_HOST"
exec /usr/bin/app
```

```yaml
# rockcraft.yaml
services:
  app:
    command: /bin/start.sh
```

After:

```yaml
# paas-config.yaml
env:
  DATABASE_URL: "{{ relations.postgresql.connect_string }}"
  SITE_URL: "{{ app.base_url | default('http://localhost:8080') }}"
  SMTP_SERVER: "{{ relations.smtp.host }}"
```

Delete `start.sh`, its part or `override-build` lines that install it, and restore the service
`command` to the application (or drop the service override if the extension's default works).

Charm code before:

```python
def _gen_environment(self) -> dict[str, str]:
    env = super()._gen_environment()
    env["DATABASE_URL"] = env["POSTGRESQL_DB_CONNECT_STRING"]
    return env
```

After: delete the override and add the same `env` entry. Rules for templates:

- Only static lookups (`{{ relations['http-proxy'].https_proxy }}`) and `default('text')`.
- Namespaces: `app` (`name`, `base_url`, `port`), `config` (options by exact name; `secret`
  options take one content key) and `relations.<endpoint>.<field>`.
- A reference with no value and no default leaves the variable unset; generated variables stay
  set alongside the new name.

The full field table is in the
[`paas-config.yaml` recipes](../../12factor-v2-upgrade/references/paas_config_recipes.md#environment-variable-templates).
Keep remapping that templates cannot express (conditionals, computed values, file contents) and
record why. A wrapper often mixes both: hockeypuck's wrapper copies `PGPASSWORD`, which moves,
and exports a database query result, which stays, so the script shrinks but is not deleted.

## Fallbacks when a newer release is unavailable

Try [re-locking, then the pin bump](#prefer-the-newest-paas-charm) first. Use these only when
neither resolves a `paas-charm` new enough for the feature, or when the user declines the
change. Record which case applies.

- A plain rename of a config option or secret moves to `config.options` (available since 2.0).
- Read the generated variable directly when the program accepts it. `psql` and most database
  clients take a URL, so a script that builds `PGPASSWORD`, `-h`, `-U` and `-d` from separate
  variables becomes one call:

  ```shell
  # before
  export PGPASSWORD="${POSTGRESQL_DB_PASSWORD}"
  psql -d "${POSTGRESQL_DB_NAME}" -h "${POSTGRESQL_DB_HOSTNAME}" -U "${POSTGRESQL_DB_USERNAME}" -c "..."
  # after
  psql "${POSTGRESQL_DB_CONNECT_STRING}" -c "..."
  ```

- Otherwise keep the remap, report it, and move it to `env` once a `paas-charm` with `env` is
  pinned. Add it to the follow-ups rather than leaving it undocumented.

Keep the fallback out of the charm's long-term code: it is a stopgap until the bump, not a
design.

## Declare relation optionality

Check: `relation-optionality` (recommended).

`optional` in `charmcraft.yaml` is the single source of truth for whether the app starts
without a relation, and it defaults to `false`. Set it explicitly on every `requires` endpoint
so readers and Juju agree. Ask the user when the application's behaviour is unclear.

## Complete charm and rock metadata

Checks: `charm-metadata`, `rock-metadata` (recommended).

Charmhub and the rock registry show `title`, `summary`, `description` and `links`. Set
`name`, `title`, `summary`, `description` and `links.documentation`, `links.issues`,
`links.source`, `links.contact` in `charmcraft.yaml`, and `name`, `version`, `summary`,
`description`, `platforms` in `rockcraft.yaml`.

## Describe config options and keep credentials secret

Check: `charm-config` (recommended).

Every option needs a `description`, because `juju config` and Charmhub show it. Options
holding passwords, tokens or keys use `type: secret` so the value lives in a Juju secret and
not in plain model config; map them with `secret-env-vars`.

## Keep Grafana dashboards valid

Check: `dashboards` (recommended).

`paas-charm` ships a dashboard for each framework and merges any JSON files in the charm's
`grafana_dashboards/` directory into it. Dashboards there must be valid JSON. Add one only when
the application exports its own metrics beyond the framework's.
