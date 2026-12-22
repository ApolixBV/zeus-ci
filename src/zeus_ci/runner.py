"""Runner selection: the one contract every reusable workflow reads its runner from.

A caller passes `runs-on` as JSON text: a label (`"ubuntu-latest"`) or a list of labels
(`["self-hosted","mac-local"]`). Each workflow reads it with fromJSON, so the value must already be valid JSON
when the job is queued. This module is how a caller, or its probe, checks a value and its default before the
switch. Which value a repository uses, and when it switches, stays in the caller.
"""
import json
import re

LABEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')


def resolve(raw, default='ubuntu-latest'):
    """The runner as normalized JSON text; an unset or empty value gives the default."""
    text = (raw or '').strip()
    if not text:
        return resolve(json.dumps(default))
    try:
        value = json.loads(text)
    except ValueError as error:
        raise SystemExit(f'runs-on {text!r} is not JSON; write "ubuntu-latest" or ["self-hosted","mac-local"] '
                         f'({error}).') from error
    labels = [value] if isinstance(value, str) else value
    if (not isinstance(labels, list) or not labels
            or not all(isinstance(label, str) and LABEL.match(label) for label in labels)):
        raise SystemExit(f'runs-on {text!r} must be one label or a non-empty list of labels.')
    return json.dumps(value, separators=(',', ':'))
