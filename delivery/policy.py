"""Production authorization for the IOH free-plan delivery pipeline.

Only trusted reusable workflows may invoke this before acquiring cloud identity.
GitHub Free does not enforce private branch protection. This gate prevents an
unreviewed member push from acquiring production publishing authority.
"""
import json
import os
import re
import urllib.request
from urllib.parse import urlsplit

OWNER_ID = 177597577
LEAD_ID = 19551404
REPOSITORIES = {'lontara': 1223047868, 'ranu': 1289736831, 'tando': 1378399453}


def authorize(app, context, associated_prs, reviews_by_pr):
    if app not in REPOSITORIES:
        raise ValueError('Unknown application')
    if context['repository'] != 'ioh-cloud/' + app:
        raise ValueError('Repository/application mismatch')
    if int(context['repository_id']) != REPOSITORIES[app] or int(context['owner_id']) != OWNER_ID:
        raise ValueError('Repository identity mismatch')
    if context['event'] != 'push' or context['ref'] != 'refs/heads/main':
        raise ValueError('Production requires a main push')
    sha = context['sha']
    merged = [p for p in associated_prs if p.get('merged_at') and
              p.get('merge_commit_sha') == sha and p['base']['ref'] == 'main']
    for pr in merged:
        # Reviews are evaluated at the exact PR head; stale approvals do not count.
        latest = {}
        for review in sorted(reviews_by_pr.get(pr['number'], []), key=lambda r: r['id']):
            if review['state'] != 'COMMENTED':
                latest[review['user']['id']] = review
        lead = latest.get(LEAD_ID)
        if lead and lead['state'] == 'APPROVED' and lead['commit_id'] == pr['head']['sha'] and pr['user']['id'] != LEAD_ID:
            return {'kind': 'lead-reviewed-pr', 'pr': pr['number'], 'lead_id': LEAD_ID}
    if int(context['actor_id']) == LEAD_ID and (not merged or all(p['user']['id'] == LEAD_ID for p in merged)):
        # Explicit initial team policy: sole lead may release their own change.
        # Tests, staging and immutable image gates still apply.
        return {'kind': 'owner-change-exception', 'lead_id': LEAD_ID,
                'pr': merged[0]['number'] if merged else None}
    raise ValueError('A current approval by the designated lead is required')


def api(path):
    url='https://api.github.com/' + path
    collected=[]
    for _ in range(100):
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.netloc!='api.github.com':
            raise ValueError('Unexpected GitHub API pagination origin')
        req = urllib.request.Request(url, headers={
            'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
            'Accept': 'application/vnd.github+json', 'User-Agent': 'ioh-delivery'})
        with urllib.request.urlopen(req, timeout=30) as response:
            value=json.load(response)
            link=response.headers.get('Link','')
        if not isinstance(value,list):
            if collected:raise ValueError('Unexpected paginated API result')
            return value
        collected.extend(value)
        next_page=re.search(r'<([^>]+)>; rel="next"',link)
        if not next_page:return collected
        url=next_page.group(1)
    raise ValueError('GitHub API pagination limit reached')


def main():
    app = os.environ['DELIVERY_APP']
    repo = os.environ['GITHUB_REPOSITORY']
    context = {'repository': repo, 'repository_id': os.environ['GITHUB_REPOSITORY_ID'],
               'owner_id': os.environ['GITHUB_REPOSITORY_OWNER_ID'],
               'event': os.environ['GITHUB_EVENT_NAME'], 'ref': os.environ['GITHUB_REF'],
               'sha': os.environ['GITHUB_SHA'], 'actor_id': os.environ['GITHUB_ACTOR_ID']}
    prs = api(f'repos/{repo}/commits/{context["sha"]}/pulls?per_page=100')
    reviews = {p['number']: api(f'repos/{repo}/pulls/{p["number"]}/reviews?per_page=100') for p in prs if p.get('merged_at')}
    result = authorize(app, context, prs, reviews)
    print(json.dumps(result))
    with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
        out.write('authorization=' + json.dumps(result, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
