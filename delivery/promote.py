"""Authorize production for a candidate that was already observed on dev.

Runs only inside the trusted promote workflow after delivery.policy approved the
main merge. Nothing is built here. The approved PR head names the dev candidate;
the main tree must equal the candidate tree, and dev evidence must cover the
exact candidate bytes. The host broker independently repeats these checks.
"""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from delivery.release import CATALOG, HEX40, app_entry, object_names, require_active, upload

MIN_OBSERVATION = timedelta(hours=48)
MAX_SAMPLE_GAP_SECONDS = 600
MIN_SAMPLES_PER_HOUR = 54  # The dev monitor samples every minute; allow 10% loss.


def parse_time(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Timestamps must include a timezone')
    return parsed


def check_evidence(evidence, candidate, candidate_sha256, now):
    """Return the end of the observation period, or raise."""
    if evidence.get('schema_version') != 1 or evidence.get('environment') != 'dev':
        raise ValueError('Unsupported evidence')
    if evidence.get('candidate_sha256') != candidate_sha256:
        raise ValueError('Evidence belongs to a different candidate')
    for field in ['application', 'source_commit', 'source_tree', 'images']:
        if evidence.get(field) != candidate[field]:
            raise ValueError('Observed deployment differs from the candidate')
    start, end = parse_time(evidence['observed_from']), parse_time(evidence['observed_until'])
    if start < parse_time(candidate['created_at']) or end > now:
        raise ValueError('Observation period is not plausible')
    if end - start < MIN_OBSERVATION:
        raise ValueError('Observation period is shorter than 48 hours')
    hours = (end - start).total_seconds() / 3600
    if evidence['samples'] < hours * MIN_SAMPLES_PER_HOUR or evidence['max_gap_seconds'] > MAX_SAMPLE_GAP_SECONDS:
        raise ValueError('Observation has missing samples')
    if evidence['failed_samples'] != 0 or evidence.get('functional_checks') != 'passed' or evidence.get('result') != 'success':
        raise ValueError('Dev observation did not pass')
    return end


def release(app, context, candidate_raw, evidence_raw, authorization, now=None):
    now = now or datetime.now(timezone.utc)
    entry = app_entry(app, context['repository'], context['repository_id'])
    require_active(app)
    for field in ['commit', 'tree', 'workflow_sha']:
        if not HEX40.fullmatch(context[field]):
            raise ValueError('Invalid source identity')
    candidate = json.loads(candidate_raw)
    if (candidate.get('schema_version') != 2 or candidate.get('environment') != 'dev' or
            candidate.get('application') != app or candidate.get('repository_id') != entry['repository_id']):
        raise ValueError('Not a dev candidate for this application')
    if candidate['source_commit'] != authorization['head_commit']:
        raise ValueError('Approved PR head is not the candidate commit')
    if candidate['source_tree'] != context['tree']:
        raise ValueError('Main differs from the observed candidate; merge main into dev and observe a new candidate')
    digest = hashlib.sha256(candidate_raw).hexdigest()
    observed_until = check_evidence(json.loads(evidence_raw), candidate, digest, now)
    if parse_time(authorization['approved_at']) < observed_until:
        raise ValueError('Lead sign-off predates the end of observation; the lead must re-run this workflow to sign off')
    return {
        'schema_version': 2, 'application': app, 'environment': 'production',
        'repository_id': entry['repository_id'], 'source_commit': candidate['source_commit'],
        'source_tree': candidate['source_tree'], 'main_commit': context['commit'],
        'pipeline_run_id': int(context['run_id']), 'images': candidate['images'],
        'config_version': f'host-runtime:{app}', 'authorization': authorization,
        'candidate_sha256': digest, 'evidence_sha256': hashlib.sha256(evidence_raw).hexdigest(),
        'workflow_sha': context['workflow_sha'], 'created_at': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
    }


def fetch(bucket, name, token, opener=urllib.request.urlopen):
    url = ('https://storage.googleapis.com/storage/v1/b/' + urllib.parse.quote(bucket, safe='') +
           '/o/' + urllib.parse.quote(name, safe='') + '?alt=media')
    try:
        with opener(urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token}), timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code in {403, 404}:  # Without list permission a missing object is reported as 403.
            raise ValueError(f'{name} is missing or not readable; the candidate is not ready for production') from None
        raise


def main(argv):
    env = os.environ
    app = env['DELIVERY_APP']
    require_active(app)
    authorization = json.loads(env['DELIVERY_AUTHORIZATION'])
    commit = authorization['head_commit']
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid candidate commit')
    bucket, token = CATALOG['release_bucket'], env['DELIVERY_ACCESS_TOKEN']
    context = {'repository': env['GITHUB_REPOSITORY'], 'repository_id': env['GITHUB_REPOSITORY_ID'],
               'commit': env['GITHUB_SHA'], 'tree': env['SOURCE_TREE'], 'run_id': env['GITHUB_RUN_ID'],
               'workflow_sha': env['TRUSTED_SHA']}
    result = release(app, context, fetch(bucket, object_names(app, commit)['candidate'], token),
                     fetch(bucket, f'evidence/{app}/{commit}.json', token), authorization)
    data = (json.dumps(result, indent=2, sort_keys=True) + '\n').encode()
    name = f"releases/{app}/{int(env['GITHUB_RUN_ID']):012d}/release.json"
    try:
        upload(bucket, name, data, token, 'application/json')
    except FileExistsError:
        print('Release already published for this run; the original is authoritative')
        return
    Path(argv[0]).write_bytes(data)
    print(data.decode())


if __name__ == '__main__':
    main(sys.argv[1:])
