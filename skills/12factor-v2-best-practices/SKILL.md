---
name: 12factor-v2-best-practices
description: >
  Audits a Canonical 12-factor app repository on paas-charm 2.x against Platform Engineering
  best practices and fixes what it finds: Ubuntu 26.04 LTS charm and rock bases, a 2.x-only
  paas-charm pin, every author-owned relation implemented as a paas_charm CustomRelation that
  follows its contract, valid paas-config.yaml env templates, and environment variable
  remapping moved out of wrapper scripts, rock services and charm code into config.options
  mappings and env templates. Also reports relation optionality, charm and rock metadata,
  config option hygiene and Grafana dashboards.
  WHEN: check 12-factor charm best practices, audit paas-charm charm, review flask charm,
  review django charm, check charm uses 26.04 base, check paas-charm 2 pin, find relations
  not using CustomRelation, check CustomRelation contract, validate paas-config env templates,
  remove env remapping script, replace entrypoint export with paas-config env, move env vars
  to paas-config.yaml, run 12factor-v2-best-practices validator.
license: Apache-2.0
metadata:
  author: Canonical Platform Engineering
  version: "0.1.0"
  summary: Audits a paas-charm 2.x 12-factor charm and rock against best practices and moves env remapping into paas-config.yaml.
  tags:
    - 12-factor
    - paas-charm
    - charm
    - rock
    - best-practices
---

# 12-factor paas-charm 2.x best practices

## Overview

Audit a 12-factor app repository that already runs on `paas-charm` 2.x, report what breaks
Platform Engineering practice, and fix it with the user's agreement. The
[`12factor-v2-best-practices` validator](../../validators/12factor-v2-best-practices/README.md)
is the definition of done for the required checks; the
[review checklist](references/review-checklist.md) covers what a script cannot judge.

The rules, their reasons and the fix for each are in
[`references/best-practices.md`](references/best-practices.md).

To apply this skill across many repositories, launch the CharmKeeper recipe
[`charmkeeper.yaml`](charmkeeper.yaml) next to this file.

## Before starting

1. Confirm the repository is a 12-factor app: a `charmcraft.yaml` using a `*-framework`
   extension (`django`, `expressjs`, `fastapi`, `flask`, `go`, `spring-boot`). Otherwise stop.
2. If the charm or rock is not on `ubuntu@26.04`, or `paas-charm` is 1.x, stop and use the
   `12factor-v2-upgrade` skill: that is a migration, not a best-practice fix.
3. Determine the `paas-charm` version the charm ships from its `pyproject.toml` pin and
   `uv.lock`. Prefer the newest 2.x release: when a fix needs a newer version than the lock
   holds (`env` needs 2.0b4), re-lock first with `uv lock --upgrade-package paas-charm`. Raise
   the pin only when it blocks the release. Only when neither resolves do you use
   [the fallbacks](references/best-practices.md#fallbacks-when-a-newer-release-is-unavailable).

## Workflow

### Step 1: Run the validator

```shell
uvx --from "git+https://github.com/canonical/platform-engineering@12factor-v2-best-practices/v<version>#subdirectory=validators/12factor-v2-best-practices" \
  12factor-v2-best-practices . --verbose
```

`✗` marks required findings (exit code 1). `!` marks recommended findings, which only fail
with `--strict`.

### Step 2: Review what the validator cannot see

Work through [`references/review-checklist.md`](references/review-checklist.md): application
code that falls back between variables, remaps the suggestions could not resolve, whether each
relation is really optional, and whether the dashboards and metrics match the app.

### Step 3: Report and agree

Present findings grouped as:

- **Required**: base, `paas-charm` pin (2.x only), custom relations, `paas-config.yaml`,
  `env` templates, env remapping.
- **Recommended**: relation optionality, metadata, config options, dashboards.

For each, show the file, the problem and the proposed change. Ask which to apply. Never
invent relation optionality, metadata text or dashboards: ask the user for the values.

### Step 4: Fix

Apply the agreed fixes, keeping the repository's style:

- **Env remapping**: follow
  [moving remaps into `paas-config.yaml`](references/best-practices.md#move-env-remapping-into-paas-configyaml).
  Add the `config.options` or `env` entry the validator suggests, delete the remapping line,
  delete a wrapper script left with nothing but `exec`, and point the rock service `command`
  back at the application. When you add `env`, make sure the pin reaches 2.0b4 (`>=2,<3`
  already does; `==2.0b1` does not) and run `uv lock` in the charm directory.
- **Pin**: any specifier that resolves to 2.x only is fine (`>=2,<3`, `==2.*`, `==2.0.1`).
  Only change a pin that admits 1.x or 3.x, or one that blocks a release a fix needs. When the
  lock is merely older than the pin allows, re-lock instead of editing the pin:
  `uv lock --upgrade-package paas-charm`.
- **Superseded code**: when a fix replaces charm code with a `paas-charm` feature, delete the
  old code rather than leaving both.
- **Custom relations**: move hand-coded relation handling into a
  `paas_charm.relations.CustomRelation` subclass, as in the 12factor-v2-upgrade
  [custom relation migration](../12factor-v2-upgrade/references/custom_relation_migration.md),
  and fix contract findings with the
  [contract table](references/best-practices.md#implement-relations-as-customrelation).
- **Recommended findings**: apply the values the user gave.

### Step 5: Validate

Re-run the validator until no required findings remain, then run the repository's unit tests.
List any remaining recommended findings and checklist items as follow-ups.

## Report

End with:

- the validator result before and after;
- every remap moved, as `source → paas-config.yaml entry`, and every script deleted;
- remaps kept on purpose and why (logic `env` templates cannot express, or the bump could not
  resolve);
- the `paas-charm` version before and after, and which feature each re-lock or bump unlocked;
- follow-ups the user must decide.
