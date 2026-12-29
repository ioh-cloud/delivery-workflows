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
        for name in ['publish.yml', 'promote.yml']:
            text = Path(WORKFLOWS[0].parent, name).read_text()
            self.assertIn('permissions: {}', text)
            self.assertNotIn('pull_request', text.replace('pull-requests', ''))
            self.assertIn('workflow_call:', text)
            self.assertIn(f'/.github/workflows/{name}@', text)

    def test_stages_use_separate_identities_and_promotion_never_builds(self):
        publish, promote = (Path(WORKFLOWS[0].parent, n).read_text() for n in ['publish.yml', 'promote.yml'])
        self.assertIn('DELIVERY_STAGE: dev', publish)
        self.assertNotIn('promoter', publish)
        self.assertIn('DELIVERY_STAGE: production', promote)
        self.assertNotIn('publisher', promote)
        self.assertNotIn('docker', promote)


if __name__ == '__main__':
    unittest.main()
