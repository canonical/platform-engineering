# `paas-config.yaml` recipes

`paas-config.yaml` is a charm-owned, **build-time** file that sits next to
`charmcraft.yaml`. It is not `juju config`: its values are packaged into the charm and can only
be changed by repacking. On Ubuntu 26.04 LTS the framework extension stages it automatically —
no `dump` part is needed.

`paas-charm` treats every key as optional, but this migration always sets `port`,
`metrics-port` and `metrics-path` explicitly (the framework defaults below when not overridden),
and the validator requires them. Other omitted keys use the framework default. Invalid content fails the hook at
runtime, so validate before packing.

## Schema

```yaml
port: 8080                        # application server port
metrics-port: 9102                # port the workload serves metrics on
metrics-path: /metrics            # slash-prefixed HTTP path
framework_logging_format: json    # Flask, Django, FastAPI only
prometheus:
  scrape_configs:
    - job_name: unique-name       # required, unique
      metrics_path: /metrics      # optional, default /metrics
      static_configs:             # required
        - targets: ["*:8081"]     # required
          labels:
            role: worker
config:
  options:
    log-level:
      env-var: LOG_LEVEL
    credentials:
      secret-env-vars:
        username: SERVICE_USERNAME
        password: SERVICE_PASSWORD
env:                              # 2.0b4 and later
  DATABASE_URL: "{{ relations.postgresql.connect_string }}"
```

## Framework defaults

| Framework | Port | Metrics port | Metrics path | Port variable |
| --- | --- | --- | --- | --- |
| Flask | 8000 | 9102 | `/metrics` | configured in Gunicorn |
| Django | 8000 | 9102 | `/metrics` | configured in Gunicorn |
| FastAPI | 8000 | 8000 | `/metrics` | `UVICORN_PORT` |
| ExpressJS | 8080 | 9464 | `/metrics` | `PORT` |
| Go | 8080 | 8080 | `/metrics` | `PORT` |
| Spring Boot | 8080 | 8080 | `/actuator/prometheus` | `SERVER_PORT` |

Ports must be between 1 and 65535. `metrics-path` must be a slash-prefixed RFC 3986 HTTP path;
Charmcraft validates it at build time.

The resolved `metrics-port` and `metrics-path` are always passed to the workload and published
as the framework Prometheus scrape job. Flask and Django receive framework-prefixed
`METRICS_PORT`/`METRICS_PATH`; FastAPI, ExpressJS and Go receive them unprefixed; Spring Boot
receives native `management.*` properties. The workload must actually serve that endpoint.

For Flask and Django, `metrics-port` does not move the statsd exporter port.

## Replacing retired config options

`app-port`, `webserver-port`, `metrics-port` and `metrics-path` no longer exist as Juju config
options for FastAPI, Go, ExpressJS and Spring Boot. If the 1.x deployment set any of them, the
value moves into `paas-config.yaml`:

```yaml
# was: juju config myapp app-port=9000 metrics-path=/internal/metrics
port: 9000
metrics-path: /internal/metrics
```

Warn the user that the setting is now build-time and that operators who relied on `juju config`
lose that control.

## Extra Prometheus jobs

Jobs under `prometheus.scrape_configs` are appended to the framework job, not replacing it.
They only publish targets to Prometheus: they do not configure a listener or probe the endpoint.

```yaml
prometheus:
  scrape_configs:
    - job_name: worker-metrics
      metrics_path: /metrics
      static_configs:
        - targets: ["*:8081"]          # every unit
          labels:
            role: worker
    - job_name: scheduler-metrics
      static_configs:
        - targets: ["@scheduler:8082"] # unit 0 only
```

`*` expands to all units; `@scheduler` targets unit 0, which is where a Celery beat or similar
singleton runs. Use this to replace bespoke `prometheus_scrape` wiring in `src/charm.py`.

## Structured logging

```yaml
framework_logging_format: json
```

Supported for Flask (Gunicorn), Django (Gunicorn) and FastAPI (Uvicorn) only. Requesting it for
Go, ExpressJS or Spring Boot fails validation. Output follows OTEL semantic conventions.

## Environment variable mappings

For retired OAuth options, use `relations` instead (see below).

`config.options` renames the environment variables generated from charm configuration options
and secrets. It does not declare options or set values.

Rules:

- Each entry uses exactly **one** of `env-var` (plain option) or `secret-env-vars` (option with
  `type: secret`).
- Source names must match options declared in `charmcraft.yaml` or `config.yaml` exactly.
  `foo-bar` and `foo_bar` are treated identically and are rejected as ambiguous.
- Framework options with environment output can be mapped (`app-secret-key`, `flask-debug`).
  Options that only configure files or arguments cannot (`webserver-workers`).
- Keys that only exist in `paas-config.yaml`, such as `port`, are not config options and cannot
  be mapping sources.
- Destinations are used verbatim: no prefixing, no case changes. They must be non-empty and
  contain no `=` or NUL. Duplicate destinations are rejected, even when a source is unset.
- Mappings **replace** the default name; they are not aliases. In Flask,
  `log-level: {env-var: LOG_LEVEL}` emits `LOG_LEVEL` instead of `FLASK_LOG_LEVEL`.
- Defaults are mapped too: a `log-level` default of `info` emits `LOG_LEVEL=info` with no
  operator action.
- An option with no value adds no variable and leaves an existing destination untouched. Empty
  strings, `false` and `0` count as values.

Use this during the upgrade to keep a workload's existing variable names rather than rewriting
the application. For the secret key:

```yaml
config:
  options:
    app-secret-key:
      secret-env-vars:
        value: SESSION_SECRET
```

`app-secret-key` requires exactly one secret content entry named `value`. If a secret validates
but lacks a mapped key, the charm skips the entry and logs a warning naming the option, key and
destination — never the value.

Without a mapping, a user-defined option cannot replace a framework field of the same name: a
`application-root` option does not override Flask's `flask-application-root` unless mapped
explicitly.

## Environment variable templates

Since 2.0b4, `env` builds workload environment variables from relation data, charm configuration
and application settings. It replaces wrapper scripts, `services.*.environment` copies and charm
code that remapped the generated variables. Each key is used verbatim as the variable name; each
value is a template:

```yaml
env:
  DATABASE_URL: "{{ relations.postgresql.connect_string }}"
  MAIL_SERVER: "{{ relations.smtp.host }}:{{ relations.smtp.port }}"
  AUTH_ISSUER: "{{ relations.oidc.issuer_url }}"
  PUBLIC_URL: "{{ app.base_url }}"
  LOG_LEVEL: "{{ config['log-level'] | default('info') }}"
  API_TOKEN: "{{ config.credentials.token }}"
  PRICE_LABEL: costs $5
```

Syntax:

- Only output expressions with static dotted paths or quoted keys, such as
  `{{ relations['http-proxy'].https_proxy }}`. Quote YAML values that start with `{{`.
- The only filter is `default('text')`, used when the field or its parent is absent. Empty
  strings, zero and false are values.
- Text outside expressions is literal, including `$`. Calls, control statements, dynamic keys
  and other filters are rejected.

Namespaces:

| Namespace | Fields |
| --- | --- |
| `app` | `name`, `base_url`, `port` |
| `config` | Options by exact name; `secret` options take one content key (`config.creds.token`) |
| `relations` | Fields of the relation with that endpoint name, see below |

| Relation | Fields |
| --- | --- |
| `postgresql`, `mysql`, `mongodb` | `uris`, `connect_string`, `scheme`, `netloc`, `path`, `params`, `query`, `fragment`, `username`, `password`, `hostname`, `port`, `name` |
| `rabbitmq` | `hostname`, `hostnames` (JSON array), `port`, `username`, `password`, `vhost`, `connect_strings`, and the URL parts above except `name` |
| `valkey` | Relation data fields (`mode`, `version`, `read_only_endpoints`, `sentinel_endpoints`) and the URL parts above |
| OAuth endpoints | `client_id`, `client_secret`, `issuer_url`, `authorization_endpoint`, `token_endpoint`, `userinfo_endpoint`, `jwks_endpoint`, `scopes`, `provider_name`, `redirect_path`, `redirect_uri`, `user_name_attribute` |
| `tracing` | `endpoint`, `service_name` |
| `ingress` | `url` |
| `peers` | `fqdns` |
| `openfga`, `s3`, `saml`, `smtp`, `http-proxy` | Relation data fields by Python attribute name; collections render as JSON |

Templates apply after every other source, so they can replace any variable. A template whose
reference has no value and no default sets nothing and keeps any existing variable. The
generated variables stay set: `DATABASE_URL` does not remove `POSTGRESQL_DB_CONNECT_STRING`.
The charm validates templates at startup and fails the hook on unknown namespaces, endpoints,
options or built-in fields.

Moving a remap into `paas-config.yaml`:

| Before | After |
| --- | --- |
| `export DATABASE_URL="$POSTGRESQL_DB_CONNECT_STRING"` in an entrypoint | `env: {DATABASE_URL: "{{ relations.postgresql.connect_string }}"}` |
| `export LOG_LEVEL="${FLASK_LOG_LEVEL:-info}"` | `env: {LOG_LEVEL: "{{ config['log-level'] \| default('info') }}"}`, or `config.options: {log-level: {env-var: LOG_LEVEL}}` without the fallback |
| `services.web.environment: {BASE_URL: $APP_BASE_URL}` | `env: {BASE_URL: "{{ app.base_url }}"}` |
| Charm code setting `env["SMTP_URL"] = f"smtp://{host}:{port}"` | `env: {SMTP_URL: "smtp://{{ relations.smtp.host }}:{{ relations.smtp.port }}"}` |

After moving, delete the remapping lines. Delete a wrapper script that only remapped variables,
and point the rock service `command` back at the application. Keep logic that templates cannot
express (conditionals, computed values) and say why in the pull request.

## OAuth redirect path and scopes

In 2.0b3, OAuth settings are packaged per endpoint. Use the name from `requires` in
`charmcraft.yaml`, not the interface name. Only `interface: oauth` accepts these settings.
For example, for an endpoint named `staff-login`:

```yaml
relations:
  staff-login:
    redirect-path: /auth/callback
    scopes: [openid, email]
```

Use the application's callback path. Convert the old space-separated scopes into a YAML list
of non-empty strings without whitespace; include `openid`. Omit either field to use its
default (`/callback` or `[openid, profile, email]`), or omit the endpoint if both defaults fit.

Delete mappings for the old options and update consumers of their aliases. Once the client
is available, Flask gets `FLASK_STAFF_LOGIN_REDIRECT_PATH` and `FLASK_STAFF_LOGIN_SCOPES`
(space-separated). Django uses `DJANGO_`; ExpressJS, FastAPI and Go use `APP_`.
Spring Boot instead gets the full redirect URI and comma-separated scopes under
`spring.security.oauth2.client.registration.staff-login.redirect-uri` and `.scope`.
Test the registered callback and scopes with a client, and for optional OAuth verify the
workload can start with those settings absent.

## Precedence

Lowest to highest:

1. Charm configuration and framework-generated settings
2. Built-in relations and Prometheus metrics
3. Custom relations, in registration order
4. Explicit `config.options` mappings whose source has a value
5. `env` templates whose references resolve or have defaults (2.0b4)

The charm logs a warning when a relation or mapping replaces an existing variable, naming the
variable but never its value.

## Validation failures to expect

Invalid YAML, unknown fields, missing required fields in nested sections, invalid values,
unknown source options, mapping fields that do not match an option's declared type, duplicate
destinations, and ambiguous `foo-bar`/`foo_bar` source names. Validation runs when the charm
initializes to handle a hook, so a bad file puts the unit in error and needs a repack and a
`juju refresh`.
