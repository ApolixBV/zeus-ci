"""Shared CI decisions for the Zeus repositories. Standard library only."""

# Also written as ZEUS_CI_VERSION in every reusable workflow, which is how a workflow at tag vX.Y.Z finds the
# matching wheel. tests/test_workflows.py and the release workflow refuse a tag where the three disagree.
__version__ = '1.0.0'
