import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from delivery import release

TREE = 'b' * 40
COMMIT = 'a' * 40
REG = 'asia-southeast2-docker.pkg.dev/genai-sandbox-test/ioh-ranu'
AUTH = {'kind': 'owner-change-exception', 'lead_id': 19551404, 'pr': 30}


def ctx(**kw):
    base = dict(repository='ioh-cloud/ranu', repository_id='1289736831', commit=COMMIT, tree=TREE, run_id='42', workflow_sha='9' * 40)
    base.update(kw)
    return base


class ReleaseTests(unittest.TestCase):
    def test_plan_is_defined_by_trusted_catalog(self):
        self.assertEqual([m['service'] for m in release.plan('ranu', 'ioh-cloud/ranu', 1289736831)], ['backend', 'frontend'])

    def test_plan_rejects_repository_confusion(self):
        with self.assertRaises(ValueError):
            release.plan('ranu', 'ioh-cloud/lontara', 1223047868)
        with self.assertRaises(ValueError):
            release.plan('ranu', 'ioh-cloud/ranu', 1223047868)

    def test_catalog_service_sets_match_executor(self):
        expected = {'lontara': {'backend', 'frontend', 'ai-engine'}, 'ranu': {'backend', 'frontend'}, 'tando': {'backend', 'frontend'}}
        self.assertEqual({a: set(e['services']) for a, e in release.CATALOG['apps'].items()}, expected)

    def test_image_ref_uses_tree_tag(self):
        self.assertEqual(release.image_ref('ranu', 'backend', TREE), f'{REG}/backend:tree-{TREE}')
        with self.assertRaises(ValueError):
            release.image_ref('ranu', 'backend', 'main')

    def test_images_are_built_without_environment_settings(self):
        for app, entry in release.CATALOG['apps'].items():
            for service, spec in entry['services'].items():
                self.assertLessEqual(set(spec), {'context', 'dockerfile', 'runtime_service'}, f'{app}/{service}')

    def test_existing_tree_image_is_reused_not_rebuilt(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout=json.dumps({'digest': 'sha256:' + 'c' * 64}))
        result = release.build('ranu', 'backend', TREE, COMMIT, '/tmp', run=run)
        self.assertTrue(result['reused'])
        self.assertEqual(result['image'], f'{REG}/backend@sha256:' + 'c' * 64)
        self.assertEqual(len(calls), 1)

    def test_new_image_built_with_labels_and_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'backend/api-gateway').mkdir(parents=True)
            calls = []

            def run(cmd, **kw):
                calls.append(cmd)
                if 'imagetools' in cmd:
                    return SimpleNamespace(returncode=1, stdout='')
                Path(cmd[cmd.index('--metadata-file') + 1]).write_text(json.dumps({'containerimage.digest': 'sha256:' + 'd' * 64}))
                return SimpleNamespace(returncode=0)
            import os
            old = os.environ.get('RUNNER_TEMP'); os.environ['RUNNER_TEMP'] = tmp
            try:
                result = release.build('ranu', 'backend', TREE, COMMIT, tmp, run=run)
            finally:
                if old is None: os.environ.pop('RUNNER_TEMP')
                else: os.environ['RUNNER_TEMP'] = old
            self.assertFalse(result['reused'])
            self.assertIn(f'org.opencontainers.image.revision={COMMIT}', calls[1])
            self.assertIn(f'{REG}/backend:tree-{TREE}', calls[1])
            # Ranu's API needs repository folders outside its own directory.
            self.assertEqual(calls[1][-1], str(Path(tmp).resolve()))
            self.assertTrue(calls[1][calls[1].index('--file') + 1].endswith('/backend/api-gateway/Dockerfile.release'))

    def test_build_context_cannot_escape_the_checkout(self):
        spec = release.CATALOG['apps']['ranu']['services']['backend']
        with mock.patch.dict(spec, context='../other'), self.assertRaisesRegex(ValueError, 'escapes'):
            release.build('ranu', 'backend', TREE, COMMIT, '/tmp/checkout', run=lambda *a, **k: SimpleNamespace(returncode=1, stdout=''))

    def test_candidate_is_dev_only(self):
        images = {s: f'{REG}/{s}@sha256:' + 'e' * 64 for s in ['backend', 'frontend']}
        c = release.candidate('ranu', ctx(), images, AUTH, created_at='2026-12-21T00:00:00Z')
        self.assertEqual(set(c), {'schema_version', 'application', 'environment', 'repository_id', 'source_commit',
                                  'source_tree', 'pipeline_run_id', 'images', 'workflow_sha', 'authorization', 'created_at'})
        self.assertEqual(c['environment'], 'dev')
        self.assertEqual(c['pipeline_run_id'], 42)

    def test_candidate_rejects_foreign_registry_tag_or_missing_service(self):
        good = {s: f'{REG}/{s}@sha256:' + 'e' * 64 for s in ['backend', 'frontend']}
        for bad in [dict(good, backend=f'{REG}/backend:latest'),
                    dict(good, backend='asia-southeast2-docker.pkg.dev/genai-sandbox-test/ioh-lontara/backend@sha256:' + 'e' * 64),
                    {'backend': good['backend']}]:
            with self.assertRaises(ValueError):
                release.candidate('ranu', ctx(), bad, AUTH)

    def test_candidate_requires_lead_authorization(self):
        images = {s: f'{REG}/{s}@sha256:' + 'e' * 64 for s in ['backend', 'frontend']}
        with self.assertRaises(ValueError):
            release.candidate('ranu', ctx(), images, {'kind': 'owner-change-exception', 'lead_id': 1})

    def test_upload_is_create_only(self):
        seen = []

        def opener(req, timeout):
            seen.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 412, 'precondition', {}, io.BytesIO(b''))
        with self.assertRaises(FileExistsError):
            release.upload('bkt', f'candidates/ranu/{COMMIT}/candidate.json', b'{}', 't', 'application/json', opener)
        self.assertIn('ifGenerationMatch=0', seen[0])

    def test_upload_rejects_other_prefixes(self):
        with self.assertRaises(ValueError):
            release.upload('bkt', f'evidence/ranu/{COMMIT}.json', b'{}', 't', 'application/json', lambda *a, **k: None)

    def test_object_names_require_a_full_commit(self):
        self.assertEqual(release.object_names('ranu', COMMIT)['candidate'], f'candidates/ranu/{COMMIT}/candidate.json')
        with self.assertRaises(ValueError):
            release.object_names('ranu', '../releases')

    def test_blocked_application_cannot_be_planned(self):
        with mock.patch.dict(release.CATALOG['apps']['lontara'], blocked='reason'):
            with self.assertRaisesRegex(ValueError, 'blocked'):
                release.plan('lontara', 'ioh-cloud/lontara', 1223047868)
        self.assertEqual({m['service'] for m in release.plan('lontara', 'ioh-cloud/lontara', 1223047868)},
                         {'backend', 'frontend', 'ai-engine'})


if __name__ == '__main__':
    unittest.main()
