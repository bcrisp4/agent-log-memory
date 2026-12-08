# Repository setup

`scripts/setup-github.sh` applies the GitHub settings for this repository. Run it once after you create the repository, and again after you change it. A repository admin must run it.

```bash
scripts/setup-github.sh bcrisp4/claude-log-memory
```

## What the script sets

| Area | Setting |
| --- | --- |
| Merges | Squash merge only. GitHub deletes the branch after the merge. Auto-merge is on. |
| Security | Secret scanning, push protection, Dependabot alerts and security updates, private vulnerability reporting. |
| Labels | `skip-changelog` and `dependencies`. Dependabot adds both to its pull requests. |
| `main` ruleset | No direct pushes, force pushes or deletion. A pull request with resolved threads and these checks: `CI OK`, `Changelog updated`, `Dependency review`, and the three CodeQL `Analyze` jobs. CodeQL alerts of severity high or above block the merge. |
| Release tag ruleset | Only repository admins can create, move or delete `v*` tags. |

The `main` ruleset requires no approval, because a sole maintainer cannot approve their own pull request. If the project gets a second maintainer, set `required_approving_review_count` to 1 and add a `CODEOWNERS` file.

## Manual steps

The script cannot do these steps:

1. Install the [Codecov GitHub app](https://github.com/apps/codecov) for the repository. CI uploads coverage with OIDC, so the repository needs no Codecov token.
2. In Settings, Code security, set CodeQL to the advanced setup. The workflow in `.github/workflows/codeql.yml` then supplies the results.

## Checks that run

| Workflow | Starts on | Checks |
| --- | --- | --- |
| `ci.yml` | Pull requests, pushes to `main` | ruff, ty and pytest on Python 3.13 and 3.14 on Linux and macOS, coverage upload, `claude plugin validate` and `claude plugin test`, zizmor on the workflows. `CI OK` sums up the jobs. |
| `changelog.yml` | Pull requests to `main` | CHANGELOG.md changed, or the `skip-changelog` label is set. |
| `dependency-review.yml` | Pull requests to `main` | New dependencies have no known vulnerability of moderate severity or above, and no GPL-3.0 or AGPL-3.0 licence. |
| `codeql.yml` | Pull requests, pushes to `main`, weekly | CodeQL `security-and-quality` queries for Python, TypeScript and the workflows. |
| `release.yml` | `v*.*.*` tags | Read [releasing.md](releasing.md). |

Dependabot opens one grouped pull request each week for each ecosystem: uv, npm and GitHub Actions. It waits 7 days after a version is published before it proposes that version.
