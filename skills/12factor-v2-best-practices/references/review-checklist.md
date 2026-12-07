# Review checklist

Items the validator cannot decide. Work through them after running it and add each finding to
the report.

## Environment variables

- [ ] Search application code for fallbacks between a generated name and the app's own name,
      for example `os.getenv("FLASK_LOG_LEVEL") or os.getenv("LOG_LEVEL")` or
      `process.env.APP_BASE_URL ?? process.env.SITE_URL`. Replace with one `env` entry or
      `config.options` mapping and make the app read one name.
- [ ] For each `env-remap` finding with a generic `<app|config|relations>.<field>` suggestion,
      pick the field from the
      [field table](../../12factor-v2-upgrade/references/paas_config_recipes.md#environment-variable-templates).
      If none exists, keep the code and record why.
- [ ] Check scripts that remap variables through indirection the validator misses: `envsubst`,
      `sed` over config templates, `printenv | ...`, or Python/Go start-up code that copies
      variables. Configuration files rendered from variables can often read the variable directly.
- [ ] After moving remaps, confirm no script, Dockerfile-style `ENV`, or rock part still
      references the deleted script.

## Version adoption

- [ ] Compare the locked `paas-charm` with the features it now provides, re-locking first: the
      lock can be older than the pin allows. Any charm or rock code that reproduces
      `paas-config.yaml`, `config.options`, `CustomRelation`, `cos_custom/` or `env` templates is
      a candidate for deletion after the re-lock.
- [ ] After a bump, re-run the validator and the charm's unit tests; a newer release can change
      statuses, events or defaults.

## Relations

- [ ] For each `requires` endpoint, confirm from the application whether it starts without the
      relation, and that `optional` matches. Ask the user when unclear.
- [ ] Confirm each `CustomRelation.gen_environment()` returns only variables the application
      reads, and returns `{}` rather than partial data; readiness belongs in `ensure_ready()`.
- [ ] Confirm side-effect relations (no environment) leave `ensure_ready()` as the default so
      they never block the workload.
- [ ] If `custom_relations` is built dynamically, check each registered class by hand against
      the contract table in `best-practices.md`.

## Templates

- [ ] Every `env` template points at data the application actually needs under that name, and
      has a `default(...)` only when the app copes with the default.
- [ ] Templates that reference a built-in relation list only documented fields; for `smtp`,
      `saml`, `openfga` and `http-proxy` the fields come from their interface libraries, so check
      the library's data model by hand.
- [ ] A template that overwrites a variable `paas-charm` generates is deliberate.

## Observability

- [ ] The application serves metrics on the `metrics-port` and `metrics-path` set in
      `paas-config.yaml`; find the route or exporter in the application code.
- [ ] If the application exports its own metrics, a dashboard in `grafana_dashboards/`
      shows them, and every dashboard queries metrics that exist.
- [ ] The application logs to stdout or stderr, not only to files, so the `logging` relation
      receives them.
