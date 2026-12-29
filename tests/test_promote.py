import hashlib
import io
import json
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

from delivery import promote, release

DEV, MAIN, TREE = 'a' * 40, 'd' * 40, 'b' * 40
REG = 'asia-southeast2-docker.pkg.dev/genai-sandbox-test/ioh-ranu'
NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
START = NOW - timedelta(hours=50)


class PromoteTests(unittest.TestCase):
    def setUp(self):
        images = {s: f'{REG}/{s}@sha256:' + 'e' * 64 for s in ['backend', 'frontend']}
        self.auth = {'kind': 'owner-change-exception', 'lead_id': 19551404, 'pr': 31, 'head_commit': DEV,
                     'approved_at': NOW.isoformat()}
        self.candidate = release.candidate(
            'ranu', dict(repository='ioh-cloud/ranu', repository_id=1289736831, commit=DEV, tree=TREE, run_id=1,
                         workflow_sha='9' * 40), images, self.auth, created_at=(START - timedelta(hours=1)).isoformat())
        self.context = dict(repository='ioh-cloud/ranu', repository_id=1289736831, commit=MAIN, tree=TREE, run_id=2,
                            workflow_sha='8' * 40)
        self.evidence = dict(schema_version=1, environment='dev', application='ranu', source_commit=DEV, source_tree=TREE,
                             images=images, observed_from=START.isoformat(), observed_until=(NOW - timedelta(hours=1)).isoformat(),
                             samples=2940, failed_samples=0, max_gap_seconds=61, functional_checks='passed', result='success')

    def promote(self):
        raw = json.dumps(self.candidate).encode()
        self.evidence.setdefault('candidate_sha256', hashlib.sha256(raw).hexdigest())
        return promote.release('ranu', self.context, raw, json.dumps(self.evidence).encode(), self.auth, NOW)

    def test_observed_candidate_is_promoted_without_changing_digests(self):
        result = self.promote()
        self.assertEqual(result['images'], self.candidate['images'])
        self.assertEqual((result['source_commit'], result['main_commit'], result['environment']), (DEV, MAIN, 'production'))

    def test_changed_main_tree_refused(self):
        self.context['tree'] = 'c' * 40
        with self.assertRaisesRegex(ValueError, 'Main differs'): self.promote()

    def test_pr_head_must_be_the_candidate(self):
        self.auth['head_commit'] = 'c' * 40
        with self.assertRaisesRegex(ValueError, 'PR head'): self.promote()

    def test_signoff_must_follow_observation(self):
        self.auth['approved_at'] = START.isoformat()
        with self.assertRaisesRegex(ValueError, 'predates'): self.promote()

    def test_bad_evidence_refused(self):
        for change in [dict(observed_from=(NOW - timedelta(hours=48)).isoformat()), dict(failed_samples=1),
                       dict(samples=1000), dict(max_gap_seconds=3600), dict(functional_checks='pending'),
                       dict(result='failure'), dict(candidate_sha256='0' * 64), dict(environment='staging'),
                       dict(images={}), dict(observed_until=(NOW + timedelta(hours=1)).isoformat()),
                       dict(observed_from=(START - timedelta(days=2)).isoformat())]:
            with self.subTest(change):
                self.setUp(); self.evidence.update(change)
                with self.assertRaises(ValueError): self.promote()

    def test_missing_objects_fail_closed(self):
        for code in [403, 404]:
            def opener(req, timeout):
                raise urllib.error.HTTPError(req.full_url, code, 'x', {}, io.BytesIO(b''))
            with self.assertRaisesRegex(ValueError, 'not ready'):
                promote.fetch('bkt', f'evidence/ranu/{DEV}.json', 't', opener)


if __name__ == '__main__':
    unittest.main()
