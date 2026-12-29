"""Build and publish an immutable release candidate for one IOH application.

Runs only inside the trusted reusable workflow, after delivery.policy has
authorized the exact dev commit. The catalog in apps.json, not the calling
application repository, decides registry, identity and service set.

Images are tagged by git tree, so an identical tree is never rebuilt and the
artefact observed on dev is the one promoted to production. Publishing a
candidate grants no production authority; see delivery.promote.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CATALOG = json.loads((Path(__file__).with_name('apps.json')).read_text())
HEX40 = re.compile(r'[0-9a-f]{40}')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
LEAD_ID = 19551404


def app_entry(app, repository=None, repository_id=None):
    if app not in CATALOG['apps']:
        raise ValueError('Unknown application')
    entry = CATALOG['apps'][app]
    if repository is not None and repository != entry['repository']:
        raise ValueError('Repository/application mismatch')
    if repository_id is not None and int(repository_id) != entry['repository_id']:
        raise ValueError('Repository identity mismatch')
    return entry


def require_active(app):
    reason = app_entry(app).get('blocked')
    if reason:
        raise ValueError(f'{app} delivery is blocked: {reason}')


def plan(app, repository, repository_id):
    entry = app_entry(app, repository, repository_id)
    require_active(app)
    return [{'service': name, 'context': spec['context'],
             'dockerfile': spec.get('dockerfile', 'Dockerfile')}
            for name, spec in sorted(entry['services'].items())]


def image_ref(app, service, tree):
    if not HEX40.fullmatch(tree):
        raise ValueError('Invalid source tree')
    entry = app_entry(app)
    if service not in entry['services']:
        raise ValueError('Unknown service')
    return f"{entry['registry']}/{service}:tree-{tree}"


def build_args(app, service, secrets):
    """Return (name, value) pairs. Secret values are never printed."""
    spec = app_entry(app)['services'][service]
    pairs = sorted(spec.get('build_args', {}).items())
    for arg, secret_name in sorted(spec.get('secret_build_args', {}).items()):
        value = secrets.get(secret_name)
        if not isinstance(value, str) or not value:
            raise ValueError(f'Required repository secret {secret_name} is missing')
        pairs.append((arg, value))
    return pairs


def existing_digest(ref, run=subprocess.run):
    result = run(['docker', 'buildx', 'imagetools', 'inspect', ref, '--format', '{{json .Manifest}}'],
                 capture_output=True, text=True)
    if result.returncode != 0:
        return None
    digest = json.loads(result.stdout).get('digest', '')
    if not DIGEST.fullmatch(digest):
        raise ValueError('Registry returned an invalid digest')
    return digest


def build(app, service, tree, commit, workdir, secrets, run=subprocess.run):
    ref = image_ref(app, service, tree)
    digest = existing_digest(ref, run)
    if digest:
        return {'service': service, 'image': ref.rsplit(':', 1)[0] + '@' + digest, 'reused': True}
    spec = app_entry(app)['services'][service]
    root = Path(workdir).resolve()
    context = Path(workdir, spec['context']).resolve()
    if context != root and root not in context.parents:
        raise ValueError('Build context escapes the checkout')
    metadata = Path(os.environ.get('RUNNER_TEMP', '/tmp'), f'{service}-metadata.json')
    cmd = ['docker', 'buildx', 'build', '--push', '--provenance=false',
           '--file', str(context / spec.get('dockerfile', 'Dockerfile')),
           '--tag', ref, '--metadata-file', str(metadata),
           '--label', f'org.opencontainers.image.revision={commit}',
           '--label', f'io.ioh.source-tree={tree}',
           '--label', f"org.opencontainers.image.source=https://github.com/{app_entry(app)['repository']}"]
    for name, value in build_args(app, service, secrets):
        cmd += ['--build-arg', f'{name}={value}']
    cmd.append(str(context))
    result = run(cmd)
    if result.returncode != 0:
        raise RuntimeError(f'Build failed for {service}')
    digest = json.loads(metadata.read_text())['containerimage.digest']
    if not DIGEST.fullmatch(digest):
        raise ValueError('Build returned an invalid digest')
    return {'service': service, 'image': ref.rsplit(':', 1)[0] + '@' + digest, 'reused': False}


def candidate(app, context, images, authorization, created_at=None):
    entry = app_entry(app, context['repository'], context['repository_id'])
    for field in ['commit', 'tree', 'workflow_sha']:
        if not HEX40.fullmatch(context[field]):
            raise ValueError('Invalid source identity')
    if set(images) != set(entry['services']):
        raise ValueError('Service set mismatch')
    for service, uri in images.items():
        prefix = f"{entry['registry']}/{service}@"
        if not uri.startswith(prefix) or not DIGEST.fullmatch(uri[len(prefix):]):
            raise ValueError('Image must match the app registry and use an exact digest')
    if authorization.get('lead_id') != LEAD_ID or authorization.get('kind') not in {'lead-reviewed-pr', 'owner-change-exception'}:
        raise ValueError('Valid lead authorization is required')
    run_id = int(context['run_id'])
    return {
        'schema_version': 2, 'application': app, 'environment': 'dev',
        'repository_id': entry['repository_id'], 'source_commit': context['commit'],
        'source_tree': context['tree'], 'pipeline_run_id': run_id,
        'images': dict(sorted(images.items())),
        'workflow_sha': context['workflow_sha'],
        'authorization': authorization,
        'created_at': created_at or datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    }


def object_names(app, commit):
    app_entry(app)
    if not HEX40.fullmatch(commit):
        raise ValueError('Invalid source commit')
    base = f'candidates/{app}/{commit}'
    return {'bundle': f'{base}/source.bundle', 'candidate': f'{base}/candidate.json'}


def upload(bucket, name, data, token, content_type, opener=urllib.request.urlopen):
    """Create-only upload. An existing object is never overwritten."""
    if not re.fullmatch(r'candidates/(lontara|ranu|tando)/[0-9a-f]{40}/(source\.bundle|candidate\.json)'
                        r'|releases/(lontara|ranu|tando)/[0-9]{12}/release\.json', name):
        raise ValueError('Unexpected release object name')
    url = ('https://storage.googleapis.com/upload/storage/v1/b/' + urllib.parse.quote(bucket, safe='') +
           '/o?uploadType=media&ifGenerationMatch=0&name=' + urllib.parse.quote(name, safe=''))
    req = urllib.request.Request(url, data=data, method='POST', headers={
        'Authorization': 'Bearer ' + token, 'Content-Type': content_type})
    try:
        with opener(req, timeout=300) as response:
            return json.load(response)['generation']
    except urllib.error.HTTPError as error:
        if error.code == 412:
            raise FileExistsError(name) from None
        raise


def _output(key, value):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
        out.write(f'{key}={value}\n')


def main(argv):
    env = os.environ
    app = env['DELIVERY_APP']
    if argv[0] == 'plan':
        matrix = plan(app, env['GITHUB_REPOSITORY'], env['GITHUB_REPOSITORY_ID'])
        print(json.dumps(matrix))
        _output('matrix', json.dumps({'include': matrix}, separators=(',', ':')))
    elif argv[0] == 'build':
        secrets = json.loads(env.get('DELIVERY_SECRETS') or '{}')
        result = build(app, argv[1], env['SOURCE_TREE'], env['GITHUB_SHA'], env['APP_CHECKOUT'], secrets)
        print(json.dumps(result))
        Path(argv[2]).write_text(json.dumps(result))
    elif argv[0] == 'candidate':
        images = {}
        for path in sorted(Path(argv[1]).glob('*/image.json')):
            item = json.loads(path.read_text())
            images[item['service']] = item['image']
        context = {'repository': env['GITHUB_REPOSITORY'], 'repository_id': env['GITHUB_REPOSITORY_ID'],
                   'commit': env['GITHUB_SHA'], 'tree': env['SOURCE_TREE'], 'run_id': env['GITHUB_RUN_ID'],
                   'workflow_sha': env['TRUSTED_SHA']}
        result = candidate(app, context, images, json.loads(env['DELIVERY_AUTHORIZATION']))
        Path(argv[2]).write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
        print(json.dumps(result, indent=2, sort_keys=True))
    elif argv[0] == 'upload':
        names = object_names(app, env['GITHUB_SHA'])
        token = env['DELIVERY_ACCESS_TOKEN']
        bucket = CATALOG['release_bucket']
        try:
            upload(bucket, names['bundle'], Path(argv[1]).read_bytes(), token, 'application/octet-stream')
        except FileExistsError:
            print('Source bundle already published for this commit; keeping the original')
        try:
            generation = upload(bucket, names['candidate'], Path(argv[2]).read_bytes(), token, 'application/json')
            print(f"Published gs://{bucket}/{names['candidate']} generation {generation}")
        except FileExistsError:
            print('Candidate already published for this commit; the original is authoritative')
    else:
        raise SystemExit('unknown command')


if __name__ == '__main__':
    main(sys.argv[1:])
