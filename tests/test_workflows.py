"""Intent: ZEUS-534's build contract for the workflows: generic workflow_call entry points; named secrets only,
never `secrets: inherit`; code a caller supplies kept out of jobs that hold a secret; every action pinned; and
"use the matching verified tool package" from the exact release tag. The bootstrap step is run for real with a
stand-in gh, so what it refuses is exercised, not read."""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

from tests.fixtures import ROOT
from zeus_ci import __version__

WORKFLOWS = ROOT / '.github' / 'workflows'
ENTRY_POINTS = ('gate', 'main', 'promote', 'feedback', 'probe')
SECRET_JOBS = {('main', 'settle'), ('promote', 'promote')}


def load(name):
    return yaml.safe_load((WORKFLOWS / f'{name}.yml').read_text())


def steps(name, job):
    return load(name)['jobs'][job]['steps']


def bootstrap(name):
    return next(s for j in load(name)['jobs'].values() for s in j['steps'] if s.get('name') == 'Install zeus-ci')


class StructureTests(unittest.TestCase):
    def test_every_entry_point_is_only_a_reusable_workflow(self):
        for name in ENTRY_POINTS:
            with self.subTest(name):
                self.assertEqual(list(load(name)[True]), ['workflow_call'])

    def test_no_workflow_passes_secrets_inherit_or_reads_a_secret_outside_its_deploy_key_step(self):
        for path in glob.glob(str(WORKFLOWS / '*.yml')):
            text = Path(path).read_text()
            self.assertNotIn('secrets: inherit', text, path)
        holders = [(name, job_name, step['name']) for name in ENTRY_POINTS
                   for job_name, job in load(name)['jobs'].items() for step in job['steps']
                   if 'secrets.' in json.dumps(step)]
        self.assertEqual(holders, [('main', 'settle', 'Settle the result'), ('promote', 'promote', 'Promote')])
        named = {secret for path in glob.glob(str(WORKFLOWS / '*.yml'))
                 for secret in re.findall(r'secrets\.(\w+)', Path(path).read_text())}
        self.assertEqual(named, {'GREEN_DEPLOY_KEY'})
        for name, job_name, step_name in holders:
            step = next(s for s in steps(name, job_name) if s.get('name') == step_name)
            self.assertEqual(step['env']['GREEN_DEPLOY_KEY'], '${{ secrets.GREEN_DEPLOY_KEY }}')

    def test_caller_supplied_commands_never_run_in_a_job_that_holds_a_secret(self):
        for name in ENTRY_POINTS:
            for job_name, job in load(name)['jobs'].items():
                text = json.dumps(job)
                if (name, job_name) in SECRET_JOBS:
                    self.assertNotIn('inputs.suite-command', text, (name, job_name))
                    self.assertNotIn('inputs.setup-command', text, (name, job_name))
        self.assertIn('inputs.suite-command', json.dumps(load('main')['jobs']['suite']))

    def test_inputs_and_event_data_reach_shell_only_through_the_environment(self):
        for name in ENTRY_POINTS:
            for job in load(name)['jobs'].values():
                for step in job['steps']:
                    self.assertNotRegex(step.get('run', ''), r'\$\{\{\s*(inputs|github\.event|secrets)',
                                        f'{name}: {step.get("name")}')

    def test_every_action_is_pinned_to_a_full_commit(self):
        for name in ENTRY_POINTS:
            for job in load(name)['jobs'].values():
                for step in job['steps']:
                    if 'uses' in step:
                        self.assertRegex(step['uses'], r'@[0-9a-f]{40}$', f'{name}: {step["uses"]}')

    def test_no_entry_point_grants_more_than_it_needs(self):
        writes = {(n, j): job.get('permissions') for n in ENTRY_POINTS for j, job in load(n)['jobs'].items()}
        self.assertEqual(writes[('main', 'settle')], {'contents': 'read', 'issues': 'write'})
        for key, perms in writes.items():
            if key != ('main', 'settle'):
                self.assertNotIn('write', json.dumps(perms), key)
        for name in ENTRY_POINTS:
            self.assertNotIn('write', json.dumps(load(name).get('permissions')), name)

    def test_the_suite_job_checks_out_the_tested_commit_with_complete_history(self):
        checkout = next(s for s in steps('main', 'suite') if 'checkout' in s.get('uses', ''))
        self.assertEqual(checkout['with'], {'ref': '${{ github.sha }}', 'fetch-depth': 0})

    def test_the_version_is_the_same_in_the_package_and_every_workflow(self):
        for name in ENTRY_POINTS:
            if name != 'gate':
                self.assertEqual(load(name)['env']['ZEUS_CI_VERSION'], __version__, name)
        self.assertRegex(__version__, r'^\d+\.\d+\.\d+$')

    def test_the_install_step_is_identical_wherever_it_is_used(self):
        users = [n for n in ENTRY_POINTS if n != 'gate']
        reference = bootstrap('probe')
        for name in users:
            if name != 'probe':
                self.assertEqual(bootstrap(name), reference, name)


class GateTests(unittest.TestCase):
    """Intent: ZEUS-534: "reuse the pinned no-mistakes action without checking out PR code in the attestation job"."""

    PINNED = 'kunchenguid/no-mistakes/.github/actions/require-no-mistakes@5732d1ed88a1572fa6115d6ede5d69bfec097946'

    def test_the_gate_runs_only_the_pinned_action_and_checks_nothing_out(self):
        gate = load('gate')
        self.assertEqual(list(gate['jobs']), ['check'])
        uses = [step['uses'].split(' ')[0] for step in gate['jobs']['check']['steps']]
        self.assertEqual(uses, [self.PINNED])
        self.assertNotIn('run', gate['jobs']['check']['steps'][0])
        self.assertEqual(gate['permissions'], {'contents': 'read', 'pull-requests': 'read'})


class CallerFilesTests(unittest.TestCase):
    """Intent: a caller's checkout must never stand in for the verified wheel or the standard library."""

    def test_every_zeus_ci_call_starts_from_an_empty_folder_after_the_install_step(self):
        calls = 0
        for name in ENTRY_POINTS:
            for job in load(name)['jobs'].values():
                for step in job['steps']:
                    script = step.get('run', '')
                    if step.get('name') == 'Install zeus-ci' or 'python3 -m zeus_ci' not in script:
                        continue
                    calls += 1
                    self.assertRegex(script, r'(?s)rm -rf "\$run_dir"\s+mkdir -p "\$run_dir"\s+cd "\$run_dir"\s+'
                                             r'(?:python3 -m zeus_ci)', f'{name}: {step.get("name")}')
        self.assertEqual(calls, 4)

    def test_the_install_step_checks_the_version_from_the_wheel_folder(self):
        self.assertIn('(cd "$dir" && PYTHONPATH="$dir/$wheel" python3 -m zeus_ci --version)', bootstrap('probe')['run'])

    def test_settle_and_promote_are_pointed_at_the_checkout_by_option(self):
        self.assertIn('--repo "$GITHUB_WORKSPACE" settle', steps('main', 'settle')[-1]['run'])
        self.assertIn('--repo "$GITHUB_WORKSPACE" promote', steps('promote', 'promote')[-1]['run'])

    def test_entering_the_checkout_drops_the_start_folder_from_the_import_path(self):
        with tempfile.TemporaryDirectory() as checkout:
            Path(checkout, 'late_import.py').write_text('raise SystemExit("caller file imported")')
            code = ('import sys, os\nsys.path.insert(0, "")\nfrom zeus_ci import cli\n'
                    f'cli.enter_repo({checkout!r})\n'
                    'try:\n    import late_import\nexcept ImportError:\n    print("not importable")\n')
            done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                                  env=dict(os.environ, PYTHONPATH=str(ROOT / 'src')), cwd=checkout)
        self.assertEqual(done.stdout.strip(), 'not importable', done.stderr)


class RunnerAndBranchInputTests(unittest.TestCase):
    def test_the_settle_job_has_its_own_runner_that_falls_back_to_the_suite_runner(self):
        main = load('main')
        self.assertEqual(main['jobs']['settle']['runs-on'], '${{ fromJSON(inputs.settle-runs-on || inputs.runs-on) }}')
        self.assertEqual(main['jobs']['suite']['runs-on'], '${{ fromJSON(inputs.runs-on) }}')
        self.assertEqual(main[True]['workflow_call']['inputs']['settle-runs-on']['default'], '')

    def test_promote_exposes_every_branch_the_command_takes(self):
        inputs = load('promote')[True]['workflow_call']['inputs']
        self.assertEqual({k: inputs[k]['default'] for k in ('stable-branch', 'green-branch', 'main-branch')},
                         {'stable-branch': 'stable', 'green-branch': 'green', 'main-branch': 'main'})
        script = steps('promote', 'promote')[-1]['run']
        for flag, name in (('--stable', 'STABLE_BRANCH'), ('--green', 'GREEN_BRANCH'), ('--main', 'MAIN_BRANCH')):
            self.assertIn(f'{flag} "${name}"', script)


class BootstrapTests(unittest.TestCase):
    """The install step, as written in the workflow, against a stand-in gh serving a release."""

    FAKE_GH = '''#!/usr/bin/env python3
import os, shutil, sys
a = sys.argv[1:]
with open(os.environ['FAKE_GH_LOG'], 'a') as log:
    log.write(' '.join(a) + '\\n')
if a[:2] == ['release', 'download']:
    tag, dest = a[2], a[a.index('--dir') + 1]
    if tag != os.environ['FAKE_RELEASE_TAG']:
        sys.exit('release not found')
    for name in os.listdir(os.environ['FAKE_RELEASE_DIR']):
        shutil.copy(os.path.join(os.environ['FAKE_RELEASE_DIR'], name), dest)
elif a[:2] == ['attestation', 'verify']:
    sys.exit(0 if os.environ.get('FAKE_ATTEST', 'ok') == 'ok' else 'attestation failed')
else:
    sys.exit('unexpected gh call')
'''

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.release = root / 'release'
        self.release.mkdir()
        self.wheel = self.release / f'zeus_ci-{__version__}-py3-none-any.whl'
        with zipfile.ZipFile(self.wheel, 'w') as archive:
            for path in (ROOT / 'src' / 'zeus_ci').glob('*.py'):
                archive.write(path, f'zeus_ci/{path.name}')
        self.write_sums()
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'gh').write_text(self.FAKE_GH)
        (bin_dir / 'gh').chmod(0o755)
        self.github_env = root / 'github_env'
        self.runner_temp = root / 'runner'
        self.runner_temp.mkdir()
        self.env = dict(os.environ, PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', ZEUS_CI_VERSION=__version__,
                        RUNNER_TEMP=str(self.runner_temp), GITHUB_ENV=str(self.github_env), GH_TOKEN='t',
                        FAKE_RELEASE_DIR=str(self.release), FAKE_RELEASE_TAG=f'v{__version__}',
                        FAKE_GH_LOG=str(root / 'gh.log'))
        self.env.pop('PYTHONPATH', None)

    def write_sums(self):
        digest = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        (self.release / 'SHA256SUMS').write_text(f'{digest}  {self.wheel.name}\n{"0" * 64}  other.tar.gz\n')

    def install(self, **env):
        script = bootstrap('probe')['run']
        return subprocess.run(['bash', '-c', script], env=dict(self.env, **env), capture_output=True, text=True)

    def installed_path(self):
        return self.github_env.read_text() if self.github_env.exists() else ''

    def test_a_release_whose_checksum_and_attestation_verify_is_put_on_pythonpath(self):
        step = self.install()
        self.assertEqual(step.returncode, 0, step.stderr)
        line = self.installed_path().strip()
        self.assertTrue(line.startswith('PYTHONPATH=') and line.endswith(self.wheel.name), line)
        run = subprocess.run([sys.executable, '-m', 'zeus_ci', '--version'], capture_output=True, text=True,
                             env=dict(os.environ, PYTHONPATH=line.split('=', 1)[1], PWD=self.tmp.name), cwd=self.tmp.name)
        self.assertEqual(run.stdout.strip(), __version__, run.stderr)
        verify = next(l for l in (self.root / 'gh.log').read_text().splitlines() if l.startswith('attestation'))
        self.assertIn('--signer-workflow ApolixBV/zeus-ci/.github/workflows/release.yml', verify)
        self.assertIn(f'--source-ref refs/tags/v{__version__}', verify)

    def test_a_wheel_that_does_not_match_the_checksum_is_refused(self):
        with zipfile.ZipFile(self.wheel, 'a') as archive:
            archive.writestr('zeus_ci/backdoor.py', 'raise SystemExit(0)')
        step = self.install()
        self.assertNotEqual(step.returncode, 0)
        self.assertEqual(self.installed_path(), '')

    def test_a_wheel_without_a_valid_attestation_is_refused(self):
        step = self.install(FAKE_ATTEST='bad')
        self.assertNotEqual(step.returncode, 0)
        self.assertIn('attestation failed', step.stderr)
        self.assertEqual(self.installed_path(), '')

    def test_a_release_that_is_not_published_is_refused(self):
        step = self.install(FAKE_RELEASE_TAG='v9.9.9')
        self.assertNotEqual(step.returncode, 0)
        self.assertEqual(self.installed_path(), '')

    def test_a_wheel_missing_from_the_checksum_file_is_refused(self):
        (self.release / 'SHA256SUMS').write_text(f'{"0" * 64}  other.tar.gz\n')
        step = self.install()
        self.assertNotEqual(step.returncode, 0)
        self.assertEqual(self.installed_path(), '')


if __name__ == '__main__':
    unittest.main()
