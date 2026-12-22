# zeus-ci

Shared, code-only CI for the Zeus repositories: reusable GitHub Actions workflows and one Python package
(`zeus_ci`, standard library only) holding the decisions they share. It contains no private data, configuration,
prompts, feedback or credentials. Each caller keeps its own workflow files, event filters, test commands, runner
labels, concurrency, exemptions and secrets.

## Entry points

Call them from a workflow with `uses: ApolixBV/zeus-ci/.github/workflows/<name>.yml@vX.Y.Z`. Always pin an exact
release tag; the workflow downloads the package of its own version, from the release of the same tag, and
refuses it unless the checksum and the build attestation verify.

| Workflow | What it decides | Secrets |
| --- | --- | --- |
| `gate.yml` | A pull request was raised through no-mistakes (pinned upstream action; no PR code is checked out). Needs `pull-requests: read`. | none |
| `main.yml` | Runs the caller's suite on a push to main, then moves `green` to the exact tested commit on a pass (fast-forward only, complete history), or opens and updates the one `main-red` issue on a failure. Cancelled, skipped and stale runs change nothing. | `GREEN_DEPLOY_KEY` (settle job only) |
| `promote.yml` | Moves `stable` forward (branch names are inputs: `stable-branch`, `green-branch`, `main-branch`) to a full SHA that is on `green` with a successful push-to-main suite, and tags `<prefix>X.Y.Z`, in one atomic push. Never moves a tag; a repeat is a no-op. The destination is the calling repository. | `GREEN_DEPLOY_KEY` |
| `feedback.yml` | Whether a feedback issue may be triaged (label, write access, safe body, the caller's own switch) and its branch name. Writes nothing. | none |
| `probe.yml` | Downloads, verifies and runs the package. Proves a caller can reach this repository. | none |

Runner choice is an explicit `runs-on` input holding JSON text (`"ubuntu-latest"` or `["self-hosted","mac-local"]`).
`main.yml` also takes `settle-runs-on` for the settle job that holds the deploy key; empty means the suite's runner, and a caller that keeps the key off a shared machine passes a hosted label. A caller passes its own value, for example `${{ vars.CI_RUNS_ON || '"ubuntu-latest"' }}`. The caller's job must grant
the permissions the called workflow asks for (`main.yml`: `contents: read`, `issues: write`; `promote.yml`:
`contents: read`, `actions: read`). Pass secrets by name, never `secrets: inherit`.

A caller keeps the concurrency group of its main suite with `cancel-in-progress: false`, and its own `promote.yml`
with a `workflow_dispatch` trigger whose inputs are `commit` and `version`.

Check names change when a job moves into a reusable workflow (`<caller job> / <job name>`). Before replacing a
required check, read the check-run name on a real run and keep a local job with the old name until the new one can
replace it.

## Package

`python3 -m zeus_ci` offers `settle`, `promote`, `feedback-select`, `runner` and `doctor`; see `--help`.

## Releases

A tag `vX.Y.Z` runs `release.yml`: it checks the tag against `zeus_ci.__version__` and the `ZEUS_CI_VERSION`
constant in each workflow, runs the tests, builds the wheel and source archive, writes `SHA256SUMS`, signs a build
attestation and publishes the release. A tag is never moved or reused; a fix is the next version. The repository
has "Immutable releases" on and a ruleset that blocks moving or deleting `v*` tags. `ci.yml` builds the package the
release way on every pull request, so a broken build fails there and not on the tag.

To change a version, edit `src/zeus_ci/__init__.py` and `ZEUS_CI_VERSION` in `main.yml`, `promote.yml`,
`feedback.yml` and `probe.yml` together; `tests/test_workflows.py` fails when they differ.

## Tests

```
pip install pyyaml
python3 -m unittest discover -s tests -t .
```

The tests use real git on disposable bare repositories. Only GitHub is a stand-in: `gh` and `ssh` scripts on `PATH`.
No test touches a real repository.
