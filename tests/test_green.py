"""Intent: ZEUS-534's build contract, "use the exact tested commit and complete Git history to move green
forward without force". Real git on disposable bare remotes; ssh and gh are stand-ins (tests/fixtures.py)."""
import os
import subprocess
import unittest
from pathlib import Path

from tests.fixtures import Repos, git
from zeus_ci import main_ci


class GreenTests(Repos):
    def test_green_is_created_then_fast_forwarded(self):
        first, second, third = self.commits
        main_ci.advance_green(first)
        self.assertEqual(self.remote_ref('refs/heads/green'), first)
        main_ci.advance_green(third)
        self.assertEqual(self.remote_ref('refs/heads/green'), third)

    def test_green_is_left_alone_when_at_or_past_the_commit(self):
        first, second, third = self.commits
        main_ci.advance_green(third)
        self.assertIn('left alone', main_ci.advance_green(second))
        self.assertIn('left alone', main_ci.advance_green(third))
        self.assertEqual(self.remote_ref('refs/heads/green'), third)

    def test_diverged_green_is_refused_and_not_forced(self):
        first, second, third = self.commits
        git(self.work, 'checkout', '-q', '-b', 'side', first)
        side = self.commit('side')
        self.push_ref(side, 'refs/heads/green')
        git(self.work, 'checkout', '-q', 'main')
        with self.assertRaisesRegex(SystemExit, 'is not an ancestor of'):
            main_ci.advance_green(third)
        self.assertEqual(self.remote_ref('refs/heads/green'), side)

    def test_an_abbreviated_commit_is_refused(self):
        with self.assertRaisesRegex(SystemExit, 'full 40-character'):
            main_ci.advance_green(self.commits[2][:12])
        self.assertIsNone(self.remote_ref('refs/heads/green'))

    def test_a_shallow_checkout_is_refused_and_green_does_not_move(self):
        shallow = self.root / 'shallow'
        git(self.root, 'clone', '-q', '--depth', '1', f'file://{self.remote}', str(shallow))
        os.chdir(shallow)
        with self.assertRaisesRegex(SystemExit, 'shallow'):
            main_ci.advance_green(self.commits[2])
        self.assertIsNone(self.remote_ref('refs/heads/green'))

    def test_green_can_be_a_scratch_branch_for_a_proof_run(self):
        main_ci.advance_green(self.commits[2], green='tmp/green-proof')
        self.assertEqual(self.remote_ref('refs/heads/tmp/green-proof'), self.commits[2])
        self.assertIsNone(self.remote_ref('refs/heads/green'))


class GreenOverSshTests(Repos):
    """The command runs as a workflow's settle step runs it: python -m zeus_ci with the key in the environment."""

    def settle(self, sha=None, **env):
        sha = sha or self.commits[2]
        return self.cli('settle', '--result', 'success', '--sha', sha, '--run-url', 'https://example.test/run/1',
                        **env)

    def test_green_is_pushed_over_ssh_to_the_caller_repository_with_only_the_deploy_key(self):
        self.checkout(self.commits[2])
        step = self.settle()
        self.assertEqual(step.returncode, 0, step.stderr)
        self.assertEqual(self.remote_ref('refs/heads/green'), self.commits[2])
        calls = self.ssh_calls()
        self.assertEqual({c['host'] for c in calls}, {'git@github.com'})
        self.assertEqual({c['command'][1] for c in calls}, {'ApolixBV/demo.git'})
        self.assertIn('git-receive-pack', [c['command'][0] for c in calls])
        for call in calls:
            self.assertEqual(call['key'], self.private_key)
            self.assertEqual(call['key_mode'], 0o600)
            self.assertEqual(call['options']['-F'], '/dev/null')
            self.assertEqual(call['options']['IdentitiesOnly'], 'yes')
            self.assertEqual(call['options']['IdentityAgent'], 'none')
            self.assertEqual(call['options']['GlobalKnownHostsFile'], '/dev/null')
            self.assertEqual(call['options']['StrictHostKeyChecking'], 'yes')
            self.assertTrue(call['known_hosts'].startswith('github.com ssh-ed25519 '))

    def test_the_key_file_stays_in_runner_temp_and_is_deleted_after_the_push(self):
        self.checkout(self.commits[2])
        self.assertEqual(self.settle().returncode, 0)
        key = Path(self.ssh_calls()[0]['options']['-i'])
        self.assertEqual(key.parent.parent, self.runner_temp)
        self.assertFalse(key.parent.exists())
        self.assertEqual(list(self.runner_temp.iterdir()), [])

    def test_a_missing_secret_fails_the_step_and_leaves_green_alone(self):
        self.checkout(self.commits[2])
        for value in ('', '  \n'):
            with self.subTest(secret=repr(value)):
                step = self.settle(GREEN_DEPLOY_KEY=value)
                self.assertNotEqual(step.returncode, 0)
                self.assertIn('GREEN_DEPLOY_KEY', step.stderr)
                self.assertEqual(self.ssh_calls(), [])
                self.assertIsNone(self.remote_ref('refs/heads/green'))

    def test_a_checkout_that_is_not_the_tested_commit_is_refused(self):
        # main moved on after the suite started: the checkout is newer than the commit the suite proved.
        self.checkout(self.commits[2])
        step = self.settle(sha=self.commits[1])
        self.assertNotEqual(step.returncode, 0)
        self.assertIn('not the tested commit', step.stderr)
        self.assertIsNone(self.remote_ref('refs/heads/green'))

    def test_a_rejected_push_puts_the_hosts_reason_in_the_step_log(self):
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\necho "error: GH006: Protected branch update failed for refs/heads/green." >&2\nexit 1\n')
        hook.chmod(0o755)
        self.checkout(self.commits[2])
        step = self.settle()
        self.assertNotEqual(step.returncode, 0)
        self.assertIn('GH006: Protected branch update failed for refs/heads/green.', step.stderr)


if __name__ == '__main__':
    unittest.main()
