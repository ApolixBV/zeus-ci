"""Intent: ZEUS-534's build contract for promotion: the full SHA on green with a successful push-to-main suite, an
X.Y.Z version, an atomic stable and tag push, no existing tag moved, a repeat that changes nothing, and a
destination taken from the caller repository. Disposable refs only; no real repository is promoted."""
import json
import os
import unittest

from tests.fixtures import Repos, git
from zeus_ci import promote

SUITE = 'main-suite.yml'


class PromoteTests(Repos):
    def setUp(self):
        super().setUp()
        self.first, self.second, self.third = self.commits
        self.push_ref(self.third, 'refs/heads/green')
        self.mark_suite_passed(*self.commits)

    def promote(self, commit=None, version='1.2.3', **kwargs):
        return promote.promote(commit or self.second, version, str(self.remote), SUITE, **kwargs)

    def refs(self):
        return {ref: self.remote_ref(ref) for ref in ('refs/heads/stable', 'refs/tags/zeus-v1.2.3',
                                                      'refs/tags/zeus-v1.2.4', 'refs/heads/green', 'refs/heads/main')}

    def assertRefused(self, pattern, **kwargs):
        before = self.refs()
        with self.assertRaisesRegex(SystemExit, pattern):
            self.promote(**kwargs)
        self.assertEqual(self.refs(), before)

    def set_state(self, **changes):
        state = self.gh_state()
        state.update(changes)
        self.state.write_text(json.dumps(state))

    def test_a_commit_on_green_is_promoted_with_its_tag_in_one_push(self):
        out = self.promote()
        self.assertEqual(out, f'stable created at {self.second[:12]}; tag zeus-v1.2.3 created')
        self.assertEqual(self.remote_ref('refs/heads/stable'), self.second)
        self.assertEqual(self.remote_ref('refs/tags/zeus-v1.2.3'), self.second)

    def test_the_push_is_atomic(self):
        # A hook that rejects the tag must also keep stable from moving.
        # An update hook judges each ref alone, so only --atomic keeps the accepted branch from moving.
        hook = self.remote / 'hooks' / 'update'
        hook.write_text('#!/bin/sh\ncase "$1" in refs/tags/*) exit 1;; esac\n')
        hook.chmod(0o755)
        self.assertRefused('failed with exit status')
        self.assertIsNone(self.remote_ref('refs/heads/stable'))

    def test_repeating_the_same_promotion_pushes_nothing(self):
        self.promote()
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        out = self.promote()
        self.assertEqual(out, f'stable already at {self.second[:12]}; tag zeus-v1.2.3 already there')

    def test_stable_moves_forward_to_a_later_commit_with_a_new_tag(self):
        self.promote()
        self.promote(self.third, '1.2.4')
        self.assertEqual(self.remote_ref('refs/heads/stable'), self.third)
        self.assertEqual(self.remote_ref('refs/tags/zeus-v1.2.4'), self.third)
        self.assertEqual(self.remote_ref('refs/tags/zeus-v1.2.3'), self.second)

    def test_versions_that_are_not_x_y_z_are_refused(self):
        for version in ('1.2', 'v1.2.3', '1.2.3-rc1', '1.2.3 ', '01.2.x', ''):
            with self.subTest(version=version):
                self.assertRefused('is not X.Y.Z', version=version)

    def test_only_a_full_lowercase_commit_id_is_accepted(self):
        for commit in (self.second[:12], self.second.upper(), 'main', 'HEAD'):
            with self.subTest(commit=commit):
                self.assertRefused('full 40-character', commit=commit)

    def test_a_commit_that_is_not_on_green_is_refused(self):
        git(self.work, 'checkout', '-q', '-b', 'side', self.first)
        side = self.commit('side')
        self.push_ref(side, 'refs/heads/side')
        self.mark_suite_passed(side)
        self.assertRefused('is not on green', commit=side)
        self.assertRefused('is not a commit of this repository', commit='1' * 40)

    def test_a_commit_ahead_of_green_is_refused(self):
        fourth = self.commit('d')
        self.push_ref(fourth, 'refs/heads/main')
        self.mark_suite_passed(fourth)
        self.assertRefused('is not on green', commit=fourth)

    def test_no_green_branch_means_nothing_is_promotable(self):
        git(self.work, 'push', '-q', 'origin', '--delete', 'green')
        self.assertRefused('does not exist')

    def test_a_commit_without_a_successful_push_suite_is_refused(self):
        self.set_state(passed=[s for s in self.commits if s != self.second])
        self.assertRefused('no successful push run')

    def test_a_suite_answer_that_cannot_be_read_refuses(self):
        self.set_state(api_error=True)
        self.assertRefused('could not read the runs')

    def test_the_suite_is_asked_about_the_callers_repository_with_the_workflow_token(self):
        self.promote()
        call = next(c for c in self.gh_state()['calls'] if c[0] == 'api')
        self.assertIn('repos/ApolixBV/demo/actions/workflows/main-suite.yml/runs', call)
        self.assertEqual(set(self.gh_state()['tokens']), {'workflow-token'})

    def test_an_existing_tag_on_another_commit_is_never_moved(self):
        self.push_ref(self.first, 'refs/tags/zeus-v1.2.3')
        self.assertRefused('a tag is never moved')
        self.assertEqual(self.remote_ref('refs/tags/zeus-v1.2.3'), self.first)

    def test_stable_ahead_of_or_diverged_from_the_commit_is_refused(self):
        self.push_ref(self.third, 'refs/heads/stable')
        self.assertRefused('is ahead of')
        git(self.work, 'checkout', '-q', '-b', 'side', self.first)
        side = self.commit('side')
        git(self.work, 'push', '-q', '--force', 'origin', f'{side}:refs/heads/stable')
        git(self.work, 'checkout', '-q', 'main')
        self.assertRefused('is not an ancestor')

    def test_a_shallow_checkout_is_refused(self):
        shallow = self.root / 'shallow'
        git(self.root, 'clone', '-q', '--depth', '1', f'file://{self.remote}', str(shallow))
        os.chdir(shallow)
        self.assertRefused('shallow')

    def test_the_cli_pushes_over_the_deploy_key_to_the_caller_repository_only(self):
        step = self.cli('promote', '--commit', self.second, '--version-number', '1.2.3', '--suite-workflow', SUITE)
        self.assertEqual(step.returncode, 0, step.stderr)
        self.assertEqual(self.remote_ref('refs/tags/zeus-v1.2.3'), self.second)
        self.assertEqual({c['command'][1] for c in self.ssh_calls()}, {'ApolixBV/demo.git'})
        self.assertEqual({c['key'] for c in self.ssh_calls()}, {self.private_key})

    def test_the_cli_refuses_without_the_deploy_key(self):
        step = self.cli('promote', '--commit', self.second, '--version-number', '1.2.3', '--suite-workflow', SUITE,
                        GREEN_DEPLOY_KEY='')
        self.assertNotEqual(step.returncode, 0)
        self.assertIn('GREEN_DEPLOY_KEY', step.stderr)
        self.assertIsNone(self.remote_ref('refs/heads/stable'))

    def test_a_custom_tag_prefix_names_the_tag(self):
        self.promote(tag_prefix='app-v')
        self.assertEqual(self.remote_ref('refs/tags/app-v1.2.3'), self.second)


if __name__ == '__main__':
    unittest.main()
