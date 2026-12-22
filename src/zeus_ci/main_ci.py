"""Settle a main-branch suite run: move the green branch, and track a red main in one issue.

green is the newest main commit whose full suite passed; it only ever moves forward.
`git`, `ssh` and `gh` come from the runner.
"""
import json
import re
import time

from zeus_ci import gitops
from zeus_ci.gitops import run

RED_LABEL = 'main-red'
STALE_HOURS = 24
MAX_LISTED = 40
MAX_REASON = 600
RESULTS = ('success', 'failure', 'cancelled', 'skipped')
# Each issue body and comment names the commit it reports, so a later pass can tell a stale one from a recovery.
MARKER = re.compile(r'<!-- zeus-ci:main-red sha=([0-9a-f]{40}) -->')


def advance_green(sha, remote='origin', green='green'):
    """Fast-forward green to sha; never force. Returns a one-line outcome."""
    gitops.require_full_sha(sha, 'Tested commit')
    gitops.require_full_history()
    ref = f'refs/heads/{green}'
    if gitops.remote_ref(remote, ref) is not None:
        current = gitops.fetch_ref(remote, ref)
        if current == sha or gitops.is_ancestor(sha, current):
            return f'{green} at {current[:12]} is at or past {sha[:12]}; left alone'
        if not gitops.is_ancestor(current, sha):
            # A diverged green means someone rewrote it; fixing that is a person's call, not a force push.
            raise SystemExit(f'{green} at {current[:12]} is not an ancestor of {sha[:12]}; refusing to move it')
    # A plain push is rejected by the host unless it is a fast-forward, so a race cannot rewind green.
    run(['git', 'push', '--quiet', remote, f'{sha}:{ref}'])
    return f'{green} moved to {sha[:12]}'


def failing_tests(log):
    """Test ids from the FAIL and ERROR summary lines that unittest prints, in order and without repeats."""
    found = []
    for line in log.splitlines():
        match = re.match(r'^(?:\[worker \d+\]\s+)?(FAIL|ERROR): (.+)$', line.strip())
        if match and match.group(2) not in found:
            found.append(match.group(2))
    return found


def hours_ahead_of_green(sha, remote='origin', green='green', now=None):
    """Whole hours since the oldest main commit that green lacks was made; None when green does not exist yet."""
    ref = f'refs/heads/{green}'
    if gitops.remote_ref(remote, ref) is None:
        return None
    gitops.fetch_ref(remote, ref)
    made = run(['git', 'log', '--format=%ct', f'FETCH_HEAD..{sha}']).stdout.split()
    if not made:
        return None
    return int(((now if now is not None else time.time()) - int(made[-1])) // 3600)


def open_red_issue():
    out = run(['gh', 'issue', 'list', '--label', RED_LABEL, '--state', 'open', '--json', 'number', '--limit', '1'])
    found = json.loads(out.stdout)
    return found[0]['number'] if found else None


def recorded_failures(number):
    """Commits the open issue has been told about, oldest first; empty for an issue written before markers."""
    out = run(['gh', 'issue', 'view', str(number), '--json', 'body,comments'])
    data = json.loads(out.stdout)
    texts = [data.get('body') or ''] + [c.get('body') or '' for c in data.get('comments') or []]
    return [sha for text in texts for sha in MARKER.findall(text)]


def failure_body(sha, run_url, tests, hours):
    lines = [f'The main suite failed at {sha}.', '', f'Run: {run_url}', '']
    if tests:
        lines.append('Failing tests:')
        lines += [f'- `{t}`' for t in tests[:MAX_LISTED]]
        if len(tests) > MAX_LISTED:
            lines.append(f'- and {len(tests) - MAX_LISTED} more; see the run')
    else:
        lines.append('No failing test name was found in the log; the run shows what stopped.')
    if hours is not None and hours >= STALE_HOURS:
        lines += ['', f'Main has been ahead of green for {hours} hours.']
    lines += ['', f'<!-- zeus-ci:main-red sha={sha} -->']
    return '\n'.join(lines)


def post_red(body):
    """Open the one main-red issue with this body, or add it to the open one."""
    run(['gh', 'label', 'create', RED_LABEL, '--color', 'B60205', '--force',
         '--description', 'The main suite is failing; green has not moved'])
    number = open_red_issue()
    if number is None:
        run(['gh', 'issue', 'create', '--title', 'main suite is failing', '--label', RED_LABEL, '--body', body])
        return 'opened main-red issue'
    run(['gh', 'issue', 'comment', str(number), '--body', body])
    return f'updated main-red issue #{number}'


def report_failure(sha, run_url, log='', green='green', remote='origin', now=None):
    """Open the one main-red issue, or add this failure to the open one."""
    gitops.require_full_sha(sha, 'Tested commit')
    return post_red(failure_body(sha, run_url, failing_tests(log), hours_ahead_of_green(sha, remote, green, now)))


def report_green_failure(sha, run_url, green, reason):
    """The suite passed but green could not move: say so on the main-red issue, which stays open until a later pass."""
    detail = ' '.join(str(reason).split())[:MAX_REASON]
    body = '\n'.join([f'The main suite passed at {sha}, but the {green} branch could not be moved: {detail}', '',
                      f'Run: {run_url}', '', f'<!-- zeus-ci:main-red sha={sha} -->'])
    return post_red(body)


def report_pass(sha, run_url):
    """Close the main-red issue, unless it records a failure that this commit does not contain.

    A stale pass (an older commit that finished late) must not clear a failure on newer work, whatever order
    the failures were posted in, so the pass has to contain every commit the issue names.
    """
    number = open_red_issue()
    if number is None:
        return 'no main-red issue open'
    for failed in recorded_failures(number):
        known = run(['git', 'cat-file', '-e', f'{failed}^{{commit}}'], check=False).returncode == 0
        if not known or not (failed == sha or gitops.is_ancestor(failed, sha)):
            return (f'main-red issue #{number} stays open: it records a failure at {failed[:12]} '
                    f'that {sha[:12]} does not contain')
    run(['gh', 'issue', 'close', str(number), '--comment', f'The main suite passed at {sha}.\n\nRun: {run_url}'])
    return f'closed main-red issue #{number}'


def settle(result, sha, run_url, log_path=None, green='green', remote=None, report_remote='origin', now=None):
    """Act on the suite's result; returns the outcome lines.

    Only a success moves a branch or clears an issue. Cancelled and skipped runs prove nothing about the commit.
    """
    if result not in RESULTS:
        raise SystemExit(f'Suite result {result!r} is not one of {", ".join(RESULTS)}.')
    if result in ('cancelled', 'skipped'):
        return [f'suite {result} at {sha[:12]}; no branch or issue changed']
    gitops.require_tested_commit(sha)
    gitops.require_full_history()
    if result == 'failure':
        log = ''
        # The suite step may never have started (a failed setup step), so a missing log is an empty one.
        if log_path:
            try:
                with open(log_path, errors='replace') as handle:
                    log = handle.read()
            except OSError:
                log = ''
        return [report_failure(sha, run_url, log, green, report_remote, now)]
    try:
        with gitops.deploy_key(gitops.require_deploy_key()):
            moved = advance_green(sha, remote or gitops.caller_remote(), green)
    except SystemExit as refusal:
        # The run still fails, but a green that cannot move is also on the main-red issue, as the per-repository
        # workflows reported it before.
        report_green_failure(sha, run_url, green, refusal)
        raise
    return [moved, report_pass(sha, run_url)]
