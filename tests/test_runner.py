"""Intent: ZEUS-534: "use explicit inputs for runner selection". The two values are the ones the repositories
use today for their CI_RUNS_ON variable."""
import unittest

from tests.fixtures import ROOT  # noqa: F401  (puts src on the path)
from zeus_ci import runner


class RunnerTests(unittest.TestCase):
    def test_the_values_repositories_use_today_resolve_unchanged(self):
        self.assertEqual(runner.resolve('"ubuntu-latest"'), '"ubuntu-latest"')
        self.assertEqual(runner.resolve('["self-hosted", "mac-local"]'), '["self-hosted","mac-local"]')

    def test_unset_gives_the_callers_default(self):
        self.assertEqual(runner.resolve(''), '"ubuntu-latest"')
        self.assertEqual(runner.resolve(None, default='macos-14'), '"macos-14"')
        self.assertEqual(runner.resolve('  ', default='mac-local'), '"mac-local"')

    def test_malformed_values_are_refused_with_the_input_named(self):
        for raw in ('ubuntu-latest', '[]', '[""]', '[1]', '{"a":1}', '["a b"]', 'null', '["x",["y"]]', '"-x"'):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(SystemExit, 'runs-on'):
                    runner.resolve(raw)


if __name__ == '__main__':
    unittest.main()
