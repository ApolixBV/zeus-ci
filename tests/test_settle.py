"""Intent: ZEUS-534's build contract: "keep cancelled, skipped and stale runs from moving branches or clearing
newer failures" and "track a failure in one main-red issue and close it after recovery". Stand-in gh keeps the
issues; real git holds the history that orders a failure against a pass."""
import unittest

from tests.fixtures import Repos
from zeus_ci import main_ci

URL = 'https://example.test/run/1'


class SettleTests(Repos):
    def issues(self):
        return self.gh_state()['issues']

    def settle(self, result, sha, **kwargs):
        self.checkout(sha)
        return main_ci.settle(result, sha, URL, **kwargs)

    def test_a_pass_moves_green_and_a_later_pass_closes_the_issue_a_failure_opened(self):
        first, second, third = self.commits
        self.settle('failure', second)
        self.assertEqual([i['state'] for i in self.issues()], ['open'])
        out = self.settle('success', third)
        self.assertEqual(self.remote_ref('refs/heads/green'), third)
        self.assertEqual(out[1], 'closed main-red issue #1')
        self.assertEqual([i['state'] for i in self.issues()], ['closed'])

    def test_failures_keep_one_issue(self):
        first, second, third = self.commits
        self.settle('failure', first)
        self.settle('failure', second)
        issues = self.issues()
        self.assertEqual(len(issues), 1)
        self.assertEqual(len(issues[0]['comments']), 1)
        self.assertIsNone(self.remote_ref('refs/heads/green'))

    def test_a_new_failure_after_recovery_opens_a_new_issue(self):
        first, second, third = self.commits
        self.settle('failure', first)
        self.settle('success', second)
        self.settle('failure', third)
        self.assertEqual([i['state'] for i in self.issues()], ['closed', 'open'])

    def test_cancelled_and_skipped_runs_change_nothing(self):
        first, second, third = self.commits
        self.settle('failure', second)
        before = self.gh_state()
        for result in ('cancelled', 'skipped'):
            with self.subTest(result=result):
                out = main_ci.settle(result, third, URL)
                self.assertIn(f'suite {result}', out[0])
        self.assertEqual(self.gh_state(), before)
        self.assertIsNone(self.remote_ref('refs/heads/green'))
        self.assertEqual(self.ssh_calls(), [])

    def test_a_stale_pass_does_not_clear_a_newer_failure_or_move_green_back(self):
        first, second, third = self.commits
        self.settle('success', third)
        self.assertEqual(self.remote_ref('refs/heads/green'), third)
        fourth = self.commit('d')
        self.push_ref(fourth, 'refs/heads/main')
        self.settle('failure', fourth)
        out = self.settle('success', second)
        self.assertIn('stays open', out[1])
        self.assertEqual([i['state'] for i in self.issues()], ['open'])
        self.assertEqual(self.remote_ref('refs/heads/green'), third)

    def test_a_stale_pass_stays_out_whatever_order_the_failures_were_posted_in(self):
        # A re-run of an older failing commit posts after the newer failure; the pass that contains only that
        # older commit must still not clear the newer one.
        first, second, third = self.commits
        self.settle('failure', third)
        self.settle('failure', second)
        out = self.settle('success', second)
        self.assertIn(f'failure at {third[:12]}', out[1])
        self.assertEqual([i['state'] for i in self.issues()], ['open'])

    def test_a_green_that_cannot_move_is_reported_on_the_main_red_issue_and_fails_the_step(self):
        first, second, third = self.commits
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\necho "error: GH006: Protected branch update failed" >&2\nexit 1\n')
        hook.chmod(0o755)
        with self.assertRaises(SystemExit):
            self.settle('success', third)
        issues = self.issues()
        self.assertEqual([i['state'] for i in issues], ['open'])
        self.assertIn(f'passed at {third}, but the green branch could not be moved', issues[0]['body'])
        self.assertIn('GH006: Protected branch update failed', issues[0]['body'])
        self.assertNotIn('suite failed', issues[0]['body'])
        # A later pass that does move green closes it.
        hook.unlink()
        self.assertEqual(self.settle('success', third)[1], 'closed main-red issue #1')

    def test_a_missing_deploy_key_is_reported_the_same_way(self):
        import os
        os.environ['GREEN_DEPLOY_KEY'] = ''
        with self.assertRaisesRegex(SystemExit, 'GREEN_DEPLOY_KEY'):
            self.settle('success', self.commits[2])
        self.assertIn('GREEN_DEPLOY_KEY', self.issues()[0]['body'])

    def test_a_pass_on_a_commit_that_contains_the_failure_closes_it(self):
        first, second, third = self.commits
        self.settle('failure', second)
        self.assertEqual(self.settle('success', third)[1], 'closed main-red issue #1')

    def test_an_issue_without_markers_closes_on_the_next_pass(self):
        # An issue the earlier per-repository tools opened carries no commit marker.
        first, second, third = self.commits
        state = self.gh_state()
        state['labels'].append('main-red')
        state['issues'].append({'number': 1, 'state': 'open', 'labels': ['main-red'], 'body': 'old', 'comments': []})
        self.state.write_text(__import__('json').dumps(state))
        self.assertEqual(self.settle('success', third)[1], 'closed main-red issue #1')

    def test_the_issue_lists_the_failing_tests_from_the_suite_log(self):
        log = ('[worker 1]   0.10s test_editor.EditorTests.test_a\n'
               'FAIL: test_save (test_editor.EditorTests.test_save)\n'
               'ERROR: test_hook (test_feedback_hook.HookTests.test_hook)\n'
               'FAIL: test_save (test_editor.EditorTests.test_save)\n')
        self.assertEqual(main_ci.failing_tests(log), ['test_save (test_editor.EditorTests.test_save)',
                                                      'test_hook (test_feedback_hook.HookTests.test_hook)'])
        logfile = self.root / 'suite.log'
        logfile.write_text(log)
        self.settle('failure', self.commits[1], log_path=str(logfile))
        body = self.issues()[0]['body']
        self.assertIn(URL, body)
        self.assertIn('- `test_hook (test_feedback_hook.HookTests.test_hook)`', body)

    def test_a_failure_before_the_suite_ran_still_opens_the_issue_without_a_log(self):
        self.settle('failure', self.commits[1], log_path=str(self.root / 'missing.log'))
        self.assertEqual([i['state'] for i in self.issues()], ['open'])
        self.assertIn('No failing test name was found', self.issues()[0]['body'])

    def test_a_failure_says_when_main_has_been_ahead_of_green_for_a_day(self):
        base = self.commit('base', 1_700_000_000)
        self.push_ref(base, 'refs/heads/green')
        head = self.commit('next', 1_700_000_000 + 3600)
        day = 1_700_000_000 + 3600 + 24 * 3600
        self.checkout(head)
        main_ci.report_failure(head, 'u1', now=day - 60)
        main_ci.report_failure(head, 'u2', now=day)
        issue = self.issues()[0]
        self.assertNotIn('ahead of green', issue['body'])
        self.assertIn('Main has been ahead of green for 24 hours.', issue['comments'][0])

    def test_an_unknown_result_is_refused(self):
        with self.assertRaisesRegex(SystemExit, 'not one of'):
            main_ci.settle('neutral', self.commits[2], URL)


if __name__ == '__main__':
    unittest.main()
