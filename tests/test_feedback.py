"""Intent: ZEUS-534: "extract only common feedback selection, validation and reporting mechanics"; the policy that
only a sender with write access, on a labelled issue, with triage enabled, starts a triage run is the existing
feedback-triage workflow's rule, carried over unchanged."""
import json
import unittest

from tests.fixtures import Repos
from zeus_ci import feedback


def event(body='Record 1: the editor lost my edit.', labels=('feedback',), association='MEMBER', number=412):
    return {'issue': {'number': number, 'body': body, 'author_association': association,
                      'labels': [{'name': name} for name in labels]}}


class FeedbackTests(unittest.TestCase):
    def select(self, payload, enabled=True):
        return feedback.select(payload, 'feedback', enabled, 'zeus')

    def test_a_labelled_issue_from_a_collaborator_is_eligible_with_its_branch(self):
        self.assertEqual(self.select(event()), (True, 'feedback/zeus-issue-412', 'eligible'))

    def test_every_other_case_is_refused_with_a_reason(self):
        cases = {
            'disabled': (event(), False, 'not enabled'),
            'no label': (event(labels=('bug',)), True, 'no feedback label'),
            'outsider': (event(association='NONE'), True, 'no write access'),
            'contributor': (event(association='CONTRIBUTOR'), True, 'no write access'),
            'empty body': (event(body='  \n'), True, 'empty'),
            'missing body': (event(body=None), True, 'empty'),
            'nul byte': (event(body='a\x00b'), True, 'NUL'),
            'too big': (event(body='x' * (feedback.MAX_BODY_BYTES + 1)), True, 'over'),
        }
        for name, (payload, enabled, reason) in cases.items():
            with self.subTest(name):
                eligible, branch, why = self.select(payload, enabled)
                self.assertFalse(eligible)
                self.assertEqual(branch, '')
                self.assertIn(reason, why)

    def test_a_body_of_exactly_the_limit_is_accepted(self):
        self.assertTrue(self.select(event(body='x' * feedback.MAX_BODY_BYTES))[0])

    def test_branch_names_are_built_only_from_a_safe_prefix_and_a_number(self):
        self.assertEqual(feedback.branch_name('install', 7), 'feedback/install-issue-7')
        for prefix in ('', 'Zeus', 'a b', 'x;rm', '../x', '1zeus'):
            with self.subTest(prefix=prefix):
                with self.assertRaises(SystemExit):
                    feedback.branch_name(prefix, 7)
        for number in (0, -1, '7', None, True):
            with self.subTest(number=number):
                with self.assertRaises(SystemExit):
                    feedback.branch_name('zeus', number)


class FeedbackCommandTests(Repos):
    def test_the_command_reads_the_event_file_and_prints_outputs_without_running_the_body(self):
        hostile = 'x`touch pwned`$(touch pwned)\n::set-output name=eligible::false'
        path = self.root / 'event.json'
        path.write_text(json.dumps(event(body=hostile)))
        output = self.root / 'out'
        step = self.cli('feedback-select', '--event-file', str(path), '--enabled', 'true', '--prefix', 'zeus',
                        GITHUB_OUTPUT=str(output))
        self.assertEqual(step.returncode, 0, step.stderr)
        self.assertEqual(output.read_text(), 'eligible=true\nbranch=feedback/zeus-issue-412\nreason=eligible\n')
        self.assertFalse((self.work / 'pwned').exists())


if __name__ == '__main__':
    unittest.main()
