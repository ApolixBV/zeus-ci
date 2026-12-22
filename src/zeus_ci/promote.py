"""Promote step: move a repository's stable branch forward to a green commit and tag it.

stable only ever moves forward and only to a commit that is on green and whose main suite passed; a tag that
exists on another commit is never moved. Green contains commits whose suite failed before a later fix; no
Preview install ran them, so they never reach Stable. `git`, `ssh` and `gh` come from the runner.

The suite run is read with gh and the workflow token (GH_TOKEN, permission actions: read) for GITHUB_REPOSITORY.
"""
import json
import os
import re

from zeus_ci import gitops
from zeus_ci.gitops import run

VERSION = re.compile(r'^\d+\.\d+\.\d+$')
TAG_PREFIX = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]*$')
BRANCH = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_./-]*$')


def suite_passed(repository, workflow, commit, main='main'):
    """True when GitHub holds a successful run of the workflow for exactly this commit from a push to main.

    A gh failure or an answer that cannot be read refuses: a promotion never rests on a guess.
    """
    done = run(['gh', 'api', '-X', 'GET', f'repos/{repository}/actions/workflows/{workflow}/runs',
                '-f', f'head_sha={commit}', '-f', 'event=push', '-f', f'branch={main}', '-f', 'status=success',
                '-f', 'per_page=1'], check=False)
    try:
        if done.returncode:
            raise ValueError(done.stderr.strip() or f'gh exit status {done.returncode}')
        runs = json.loads(done.stdout)['workflow_runs']
        return any(r.get('head_sha') == commit and r.get('conclusion') == 'success' for r in runs)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise SystemExit(f'{repository}: could not read the runs of {workflow} for {commit[:12]}: {error}; '
                         'refusing to promote.') from error


def plan_promotion(commit, version, remote, suite_workflow, tag_prefix='zeus-v', stable='stable', green='green',
                   main='main'):
    """Check every refusal first and return what to push, so a refused promotion leaves no ref changed.

    Returns (branch_action, tag_action); the branch is 'create', 'forward' or 'equal', the tag 'create' or 'equal'.
    """
    if not VERSION.match(version):
        raise SystemExit(f'Version {version!r} is not X.Y.Z.')
    gitops.require_full_sha(commit)
    for value in (stable, green, main):
        if not BRANCH.match(value) or '..' in value:
            raise SystemExit(f'Branch name {value!r} is not allowed.')
    if not TAG_PREFIX.match(tag_prefix):
        raise SystemExit(f'Tag prefix {tag_prefix!r} is not allowed.')
    gitops.require_full_history()
    if gitops.remote_ref(remote, f'refs/heads/{green}') is None:
        raise SystemExit(f'The branch {green} does not exist, so no commit is on green; refusing to promote.')
    green_tip = gitops.fetch_ref(remote, f'refs/heads/{green}')
    if run(['git', 'cat-file', '-e', f'{commit}^{{commit}}'], check=False).returncode:
        raise SystemExit(f'{commit[:12]} is not a commit of this repository; refusing to promote it.')
    if commit != green_tip and not gitops.is_ancestor(commit, green_tip):
        raise SystemExit(f'{commit[:12]} is not on {green} (tip {green_tip[:12]}); refusing to promote it.')
    repository = os.environ.get('GITHUB_REPOSITORY', '')
    if not (gitops.REPOSITORY.match(repository) and os.environ.get('GH_TOKEN')):
        raise SystemExit('GITHUB_REPOSITORY and GH_TOKEN are needed to read the main suite run; refusing to promote.')
    if not suite_passed(repository, suite_workflow, commit, main):
        raise SystemExit(f'The main suite ({suite_workflow}) has no successful push run on {commit[:12]}; '
                         'refusing to promote it.')

    tag_ref = f'refs/tags/{tag_prefix}{version}'
    tagged = gitops.remote_ref(remote, tag_ref)
    if tagged is not None and tagged != commit:
        raise SystemExit(f'Tag {tag_prefix}{version} already points at {tagged[:12]}, not {commit[:12]}; '
                         'a tag is never moved.')

    branch = 'create'
    if gitops.remote_ref(remote, f'refs/heads/{stable}') is not None:
        current = gitops.fetch_ref(remote, f'refs/heads/{stable}')
        if current == commit:
            branch = 'equal'
        elif gitops.is_ancestor(commit, current):
            raise SystemExit(f'{stable} at {current[:12]} is ahead of {commit[:12]}; refusing to move it back.')
        elif not gitops.is_ancestor(current, commit):
            raise SystemExit(f'{stable} at {current[:12]} is not an ancestor of {commit[:12]}; refusing to move it.')
        else:
            branch = 'forward'
    return branch, ('equal' if tagged is not None else 'create')


def promote(commit, version, remote, suite_workflow, tag_prefix='zeus-v', stable='stable', green='green',
            main='main'):
    """Move stable to commit (forward only) and tag it; returns a one-line outcome."""
    branch, tag = plan_promotion(commit, version, remote, suite_workflow, tag_prefix, stable, green, main)
    refspecs = []
    if branch != 'equal':
        refspecs.append(f'{commit}:refs/heads/{stable}')
    if tag == 'create':
        refspecs.append(f'{commit}:refs/tags/{tag_prefix}{version}')
    if refspecs:
        # One atomic push, so stable never moves without its tag. The host rejects a branch push that is not a
        # fast-forward, so a race cannot move stable back.
        run(['git', 'push', '--quiet', '--atomic', remote, *refspecs])
    names = {'create': 'created', 'forward': 'moved forward', 'equal': 'already'}
    return (f'{stable} {names[branch]} at {commit[:12]}; tag {tag_prefix}{version} '
            f'{"already there" if tag == "equal" else "created"}')
