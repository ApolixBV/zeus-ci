"""Disposable git remotes and stand-ins for GitHub, shared by the tests.

Real git does every ref decision: the bare repositories are the remotes. Only GitHub is a stand-in: `gh` keeps
issues and suite runs in a JSON file, and `ssh` records how git called it and serves the named repository from a
local folder, so a push over the deploy key runs through real git.
"""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ['FAKE_GH_STATE']
state = json.load(open(path))
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
def issue(number):
    return next(i for i in state['issues'] if i['number'] == int(number))
state['calls'].append(a)
out = None
if a[:2] == ['label', 'create']:
    state['labels'].append(a[2])
elif a[:2] == ['issue', 'list']:
    wanted = opt('--state') or 'open'
    open_ = [i for i in state['issues'] if wanted in ('all', i['state']) and opt('--label') in i['labels']]
    out = json.dumps([{'number': i['number']} for i in open_][:1])
elif a[:2] == ['issue', 'view']:
    found = issue(a[2])
    out = json.dumps({'body': found['body'], 'comments': [{'body': c} for c in found['comments']]})
elif a[:2] == ['issue', 'create']:
    assert opt('--label') in state['labels'], 'label must exist before it is used'
    state['issues'].append({'number': len(state['issues']) + 1, 'state': 'open', 'labels': [opt('--label')],
                            'body': opt('--body'), 'comments': []})
elif a[:2] == ['issue', 'comment']:
    issue(a[2])['comments'].append(opt('--body'))
elif a[:2] == ['issue', 'close']:
    found = issue(a[2])
    found['state'] = 'closed'
    found['comments'].append(opt('--comment'))
elif a[0] == 'api':
    if state['api_error']:
        json.dump(state, open(path, 'w'))
        sys.exit('gh: HTTP 500')
    query = dict(item.split('=', 1) for flag, item in zip(a, a[1:]) if flag == '-f')
    state['tokens'].append(os.environ.get('GH_TOKEN'))
    workflow = a[3].split('/')[-2]
    exact = (query.get('event') == 'push' and query.get('branch') == 'main' and query.get('status') == 'success'
             and workflow == state['suite_workflow'] and query.get('head_sha') in state['passed'])
    runs = [{'head_sha': query['head_sha'], 'conclusion': 'success'}] if exact else []
    out = json.dumps({'workflow_runs': runs})
else:
    sys.exit('unexpected gh call: %r' % a)
json.dump(state, open(path, 'w'))
if out is not None:
    print(out)
'''

FAKE_SSH = r'''#!/usr/bin/env python3
import json, os, shlex, stat, sys
args, options = sys.argv[1:], {}
while args[0].startswith('-'):
    flag = args.pop(0)
    if flag in ('-F', '-i', '-o', '-p'):
        value = args.pop(0)
        if flag == '-o':
            name, _, value = value.partition('=')
            options[name] = value
        else:
            options[flag] = value
    else:
        options[flag] = True
host, command = args[0], ' '.join(args[1:])
key = options['-i']
with open(os.environ['FAKE_SSH_LOG'], 'a') as log:
    log.write(json.dumps({
        'host': host, 'command': shlex.split(command), 'options': options,
        'key': open(key).read(), 'key_mode': stat.S_IMODE(os.stat(key).st_mode),
        'known_hosts': open(options['UserKnownHostsFile'].strip('"')).read(),
    }) + '\n')
service, path = shlex.split(command)
os.execvp(service, [service, os.path.join(os.environ['FAKE_SSH_ROOT'], path)])
'''

IDENTITY = ['-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false']


def git(cwd, *args, **kwargs):
    out = subprocess.run(['git', *IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True, **kwargs)
    return out.stdout.strip()


def ref_of(repo, ref):
    out = subprocess.run(['git', 'rev-parse', '--verify', '-q', ref], cwd=repo, capture_output=True, text=True)
    return out.stdout.strip() or None


class Repos(unittest.TestCase):
    """A bare `github/ApolixBV/demo.git` remote, a full clone of it as `work`, and a stand-in gh and ssh on PATH."""

    repository = 'ApolixBV/demo'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.remote = root / 'github' / 'ApolixBV' / 'demo.git'
        self.work = root / 'work'
        self.runner_temp = root / 'runner-temp'
        self.runner_temp.mkdir()
        git(root, 'init', '--bare', '-q', '-b', 'main', str(self.remote))
        git(root, 'clone', '-q', str(self.remote), str(self.work))
        self.commits = [self.commit(name) for name in 'abc']
        git(self.work, 'push', '-q', 'origin', 'main')

        bin_dir = root / 'bin'
        bin_dir.mkdir()
        for name, text in (('gh', FAKE_GH), ('ssh', FAKE_SSH)):
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.state = root / 'gh.json'
        self.state.write_text(json.dumps({'labels': [], 'issues': [], 'calls': [], 'tokens': [], 'api_error': False,
                                          'suite_workflow': 'main-suite.yml', 'passed': []}))
        self.ssh_log = root / 'ssh.log'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'green-mover', '-f', str(root / 'key')],
                       check=True)
        self.private_key = (root / 'key').read_text()
        self.env = dict(os.environ, PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
                        FAKE_GH_STATE=str(self.state), FAKE_SSH_ROOT=str(root / 'github'),
                        FAKE_SSH_LOG=str(self.ssh_log), GITHUB_REPOSITORY=self.repository,
                        RUNNER_TEMP=str(self.runner_temp), GREEN_DEPLOY_KEY=self.private_key, GH_TOKEN='workflow-token',
                        GH_REPO=self.repository)
        self.env.pop('GIT_SSH_COMMAND', None)
        previous = dict(os.environ)
        os.environ.update(self.env)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(previous)))
        cwd = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, cwd)

    def commit(self, name, when=None):
        (self.work / f'{name}.txt').write_text(name)
        git(self.work, 'add', '.')
        env = dict(os.environ)
        if when is not None:
            env.update(GIT_COMMITTER_DATE=f'{when} +0000', GIT_AUTHOR_DATE=f'{when} +0000')
        subprocess.run(['git', *IDENTITY, 'commit', '-q', '-m', name], cwd=self.work, env=env, check=True)
        return git(self.work, 'rev-parse', 'HEAD')

    def push_ref(self, sha, ref):
        git(self.work, 'push', '-q', 'origin', f'{sha}:{ref}')

    def checkout(self, sha):
        git(self.work, 'checkout', '-q', '--detach', sha)

    def remote_ref(self, ref):
        return ref_of(self.remote, ref)

    def gh_state(self):
        return json.loads(self.state.read_text())

    def mark_suite_passed(self, *shas):
        state = self.gh_state()
        state['passed'] += list(shas)
        self.state.write_text(json.dumps(state))

    def ssh_calls(self):
        return [json.loads(line) for line in self.ssh_log.read_text().splitlines()] if self.ssh_log.exists() else []

    def cli(self, *args, **env):
        return subprocess.run([sys.executable, '-m', 'zeus_ci', *args], cwd=self.work,
                              env=dict(self.env, PYTHONPATH=str(ROOT / 'src'), **env), capture_output=True, text=True)


def shell_quote(path):
    return shlex.quote(str(path))
