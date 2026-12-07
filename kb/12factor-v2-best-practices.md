---
title: Best practices for paas-charm 2.x 12-factor apps
owner: Platform Engineering
---

A 12-factor app on `paas-charm` 2.x has a short list of things that must be true before it is
considered production-ready. The upgrade from 1.x is covered by
[Upgrading a 12-factor app from paas-charm 1.x to 2.0](12factor-v2-upgrade.md); this entry covers
what comes after.

The practice is applied by the [`12factor-v2-best-practices` skill](../skills/12factor-v2-best-practices/),
checked by the [`12factor-v2-best-practices` validator](../validators/12factor-v2-best-practices/README.md)
(`uvx`, versioned), and rolled out to repositories by
[its CharmKeeper recipe](../skills/12factor-v2-best-practices/charmkeeper.yaml). The reviewed rules,
with their reasons, live in the skill's
[best-practices reference](../skills/12factor-v2-best-practices/references/best-practices.md).

## Required

| Practice | Why |
| --- | --- |
| Charm and rock on `ubuntu@26.04` | `paas-charm` 2.x only runs on Ubuntu 26.04 LTS. |
| `paas-charm` pinned to 2.x only (`>=2,<3`, `==2.*`, …) | Keeps the charm off 1.x and off an incompatible 3.x. |
| Every author-owned relation is a registered `paas_charm.relations.CustomRelation` that follows the contract | Readiness, status, environment and restarts stay consistent with the framework. |
| `paas-config.yaml` beside `charmcraft.yaml` | Ports and metrics have one inspectable source; it is the supported home for `config.options`, `env`, `relations` and `prometheus`. |
| No environment remapping in scripts, rock services or charm code | `config.options` and `env` templates express it declaratively; the workload starts directly. |
| `env` templates are valid and the locked `paas-charm` supports them | An `env` template is checked by the charm at startup and blocks the unit when it is wrong. |

## Recommended

Relation optionality set explicitly, complete charm and rock metadata, described config options
with `type: secret` for credentials, and valid Grafana dashboards under `cos_custom/`.

## Promoting newer releases

Prefer a newer `paas-charm` over reimplementing what it provides. Re-lock first
(`uv lock --upgrade-package paas-charm`); raise the pin only when it blocks the release.
Features to adopt: `paas-config.yaml`, `config.options`, `CustomRelation` and `cos_custom/` since
2.0, OAuth settings under `relations.<endpoint>` since 2.0b3, and `env` templates since 2.0b4.

Run the validator on a repository with:

```shell
uvx --from "git+https://github.com/canonical/platform-engineering@12factor-v2-best-practices/v<version>#subdirectory=validators/12factor-v2-best-practices" \
  12factor-v2-best-practices /path/to/repo
```

Required findings exit `1`; recommended findings only fail with `--strict`.
