"""Feedback selection and validation shared by the repositories' triage workflows.

This module only decides whether an issue may be triaged and what its branch is called. The prompt, the model
sign-in and the switch that enables triage stay in each caller, and nothing here writes to an issue.
"""
import json
import re

ASSOCIATIONS = ('OWNER', 'MEMBER', 'COLLABORATOR')
MAX_BODY_BYTES = 64 * 1024
PREFIX = re.compile(r'^[a-z][a-z0-9-]{0,30}$')


def branch_name(prefix, number):
    if not PREFIX.match(prefix):
        raise SystemExit(f'Branch prefix {prefix!r} must be lowercase letters, digits and hyphens.')
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise SystemExit(f'Issue number {number!r} is not a positive integer.')
    return f'feedback/{prefix}-issue-{number}'


def body_problem(body):
    """Why a feedback body cannot be triaged, or None."""
    if not isinstance(body, str) or not body.strip():
        return 'the issue body is empty'
    if '\x00' in body:
        return 'the issue body holds a NUL character'
    if len(body.encode('utf-8')) > MAX_BODY_BYTES:
        return f'the issue body is over {MAX_BODY_BYTES} bytes'
    return None


def select(event, label, enabled, prefix, associations=ASSOCIATIONS):
    """(eligible, branch, reason) for a GitHub `issues` event payload."""
    issue = (event or {}).get('issue') or {}
    number = issue.get('number')
    if not enabled:
        return False, '', 'triage is not enabled for this repository'
    if label not in [item.get('name') for item in issue.get('labels') or []]:
        return False, '', f'the issue has no {label} label'
    if issue.get('author_association') not in associations:
        return False, '', 'the sender has no write access'
    problem = body_problem(issue.get('body'))
    if problem:
        return False, '', problem
    return True, branch_name(prefix, number), 'eligible'


def select_from_file(path, label, enabled, prefix):
    with open(path) as handle:
        return select(json.load(handle), label, enabled, prefix)
