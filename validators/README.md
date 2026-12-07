# Validators

`uvx`-callable scripts that check whether a repository complies with a practice.
Validators are versioned and the first version does not have to be complete.

This folder is a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/).
Each validator is a member with its own `pyproject.toml`, console script and tests:

```text
validators/
  pyproject.toml          # workspace root (dev tools only)
  <name>/
    pyproject.toml
    src/<package>/
    tests/
```

To add a validator, create the folder and add it to `members` in `validators/pyproject.toml`.

| Validator | Description |
| --- | --- |
| [`12factor-v2-best-practices`](12factor-v2-best-practices/) | `paas-charm` 2.x 12-factor charms and rocks against Platform Engineering best practices |
| [`paas-charm-v2`](paas-charm-v2/) | 12-factor charms and rocks against the `paas-charm` 2.0 contract |
| [`terraform-compliance`](terraform-compliance/) | Terraform modules against CC008 |
| [`validate-jira-sync-config`](validate-jira-sync-config/) | gh-jira-sync-bot config against the Platform Engineering charm template conventions |
