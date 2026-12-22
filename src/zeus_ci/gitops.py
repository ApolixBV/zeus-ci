"""Git and process helpers shared by the green, main-red and promote steps."""
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import tempfile

FULL_SHA = re.compile(r'^[0-9a-f]{40}$')
REPOSITORY = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
# GitHub's published ed25519 host key (ssh_keys in https://api.github.com/meta). Pinned, so a runner's first SSH
# connection cannot be answered by another host.
GITHUB_HOST_KEY = 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl'


def run(args, check=True):
    done = subprocess.run(args, capture_output=True, text=True)
    if check and done.returncode:
        # Output is captured to read stdout, so the tool's own error has to be passed on here: an exit status
        # alone does not say why a push was rejected or a gh call was refused.
        error = done.stderr.strip() or '(no error output)'
        raise SystemExit(f'{shlex.join(args)} failed with exit status {done.returncode}:\n{error}')
    return done


def is_ancestor(older, newer):
    return run(['git', 'merge-base', '--is-ancestor', older, newer], check=False).returncode == 0


def require_full_sha(value, what='Commit'):
    if not FULL_SHA.match(value):
        raise SystemExit(f'{what} {value!r} is not a full 40-character lowercase commit id.')


def require_full_history():
    """Ancestry decisions on a shallow clone are wrong in both directions, so they are refused outright."""
    if run(['git', 'rev-parse', '--is-shallow-repository']).stdout.strip() != 'false':
        raise SystemExit('This checkout is shallow, so branch decisions would rest on partial history; '
                         'check out with fetch-depth: 0.')


def require_tested_commit(sha):
    """The checkout must be the commit whose suite ran, not whatever main has moved to since."""
    require_full_sha(sha, 'Tested commit')
    head = run(['git', 'rev-parse', 'HEAD']).stdout.strip()
    if head != sha:
        raise SystemExit(f'The checkout is at {head[:12]}, not the tested commit {sha[:12]}; refusing to continue.')


def remote_ref(remote, ref):
    """Commit that ref points to on the remote (an annotated tag peeled), or None when it does not exist."""
    lines = run(['git', 'ls-remote', remote, ref, f'{ref}^{{}}']).stdout.splitlines()
    found = {}
    for line in lines:
        sha, _, name = line.partition('\t')
        found[name] = sha
    return found.get(f'{ref}^{{}}') or found.get(ref)


def fetch_ref(remote, ref):
    run(['git', 'fetch', '--quiet', remote, ref])
    return run(['git', 'rev-parse', 'FETCH_HEAD']).stdout.strip()


def caller_remote(repository=None):
    """The SSH remote of the repository that called the workflow. Never taken from a workflow input."""
    repository = repository or os.environ.get('GITHUB_REPOSITORY', '')
    if not REPOSITORY.match(repository):
        raise SystemExit('GITHUB_REPOSITORY is not set to owner/name; pass --remote.')
    return f'git@github.com:{repository}.git'


def require_deploy_key():
    private_key = os.environ.get('GREEN_DEPLOY_KEY', '').strip()
    if not private_key:
        raise SystemExit('The Actions secret GREEN_DEPLOY_KEY is empty or not set, so no branch can move.')
    return private_key


@contextlib.contextmanager
def deploy_key(private_key):
    """While the block runs, git's SSH connections use this private key alone; the key file is deleted after.

    The workflow's own GITHUB_TOKEN cannot move a branch across a commit that edits .github/workflows, so
    branches are pushed over SSH with a write deploy key instead. The key goes under RUNNER_TEMP, which the
    runner empties after the job, never into the checkout.
    """
    folder = tempfile.mkdtemp(prefix='green-key-', dir=os.environ.get('RUNNER_TEMP') or None)
    previous = os.environ.get('GIT_SSH_COMMAND')
    try:
        key = os.path.join(folder, 'id')
        with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as handle:
            handle.write(private_key.strip() + '\n')
        hosts = os.path.join(folder, 'known_hosts')
        with open(hosts, 'w') as handle:
            handle.write(GITHUB_HOST_KEY + '\n')
        # -F /dev/null and IdentityAgent=none keep a runner's own SSH config and agent keys out of the push, and
        # GlobalKnownHostsFile=/dev/null keeps its system-wide known_hosts out, so only the pinned key is trusted.
        # ssh splits UserKnownHostsFile at spaces, so its path is quoted inside the option as well.
        os.environ['GIT_SSH_COMMAND'] = shlex.join([
            'ssh', '-F', '/dev/null', '-i', key, '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
            '-o', f'UserKnownHostsFile="{hosts}"', '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes'])
        yield
    finally:
        if previous is None:
            os.environ.pop('GIT_SSH_COMMAND', None)
        else:
            os.environ['GIT_SSH_COMMAND'] = previous
        shutil.rmtree(folder, ignore_errors=True)
