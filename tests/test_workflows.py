import re
import unittest
from pathlib import Path

WORKFLOWS = sorted(Path(__file__).resolve().parents[1].glob('.github/workflows/*.yml'))


class WorkflowHygieneTests(unittest.TestCase):
    def test_every_action_is_pinned_to_a_full_commit(self):
        for path in WORKFLOWS:
            for line in path.read_text().splitlines():
                match = re.search(r'uses:\s*([^\s#]+)', line)
                if match and not match.group(1).startswith('./'):
                    self.assertRegex(match.group(1), r'@[0-9a-f]{40}$', f'{path.name}: {line.strip()}')

    def test_publish_defaults_to_no_permissions_and_never_runs_on_pull_requests(self):
        text = Path(WORKFLOWS[0].parent, 'publish.yml').read_text()
        self.assertIn('permissions: {}', text)
        self.assertNotIn('pull_request_target', text)
        self.assertIn('workflow_call:', text)


if __name__ == '__main__':
    unittest.main()
