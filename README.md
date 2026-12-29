# IOH delivery workflows

Shared, public automation source. This repository contains no application source, host inventory,
cloud credentials or production environment files. It names only non-secret cloud
resource identifiers needed for keyless federation.

Applications remain private until their full history and confidential content have
passed publication review. GitHub Free private branch protection is unavailable.
The deployment authorization gate therefore independently validates current lead
approval or the explicitly recorded owner-change exception.

The designated lead is GitHub account `deswandhi`, numeric ID `19551404`.
Changing this policy requires owner review and redeploying the trusted workflow
revision and cloud federation condition together.

Run offline tests with `python3 -m unittest discover -s tests -v`.

## Delivery flow

Feature PR -> `dev` -> 48-72 hours on the dev environment -> PR to `main` -> production.
Images are built once, from `dev`, and the same digests are promoted. Nothing here is
active until the cloud identities below exist and applications add their callers.

### `publish.yml`, called on a `dev` push

1. Reads its own revision from the signed OIDC `job_workflow_sha` claim and checks
   out this repository at exactly that revision (callers cannot choose policy code).
2. Authorizes the merged PR with `delivery/policy.py`.
3. Builds each service in `delivery/apps.json`, tagged by git tree (`tree-<sha>`,
   immutable), or reuses the image of an identical tree.
4. Writes create-only `candidates/<app>/<dev commit>/{source.bundle,candidate.json}`.

### `promote.yml`, called on a `main` push

1. Authorizes the merged main PR. Its **head commit names the candidate**.
2. Requires the main tree to equal the candidate tree. A hotfix or conflict
   resolution on main is new content and needs a new observed candidate.
3. Requires `evidence/<app>/<dev commit>.json` covering the exact candidate bytes:
   at least 48 hours, no failed samples, no gap over 10 minutes, functional checks passed.
4. Requires lead sign-off after the observation ended.
5. Writes create-only `releases/<app>/<run>/release.json`. The host broker in
   `ioh-cloud/delivery-executor` repeats the checks before deploying.

### Working rules

- Direct pushes to `dev` or `main` never qualify, including the lead's. The recorded
  owner-change exception covers PRs authored and merged by the lead.
- `dev` keeps moving during observation. Cut `release/<name>` at the observed commit
  and open the main PR from it. Use a merge commit, not squash, so histories stay related.
- If a main PR was merged too early, promotion fails. After observation completes the
  lead re-runs the failed workflow; that re-run is the sign-off.
- Builds take no arguments or secrets: one image must serve dev and production, so
  addresses and keys belong in each environment's runtime settings. An application that
  cannot meet this gets a `blocked` reason in the catalog and is refused.

## Cloud identity requirements

Access is keyless. Two providers in the `ioh-delivery` pool keep the stages apart:

| Provider | Accepts | `attribute.delivery` | Identity | May |
| --- | --- | --- | --- | --- |
| `ioh-cloud-github-dev` | `refs/heads/dev`, `publish.yml@<sha>` | `<repository_id>-dev` | `ioh-publish-<app>` | write own registry, create `candidates/<app>/` |
| `ioh-cloud-github-main` | `refs/heads/main`, `promote.yml@<sha>` | `<repository_id>-main` | `ioh-promote-<app>` | read `candidates/<app>/` and `evidence/<app>/`, create `releases/<app>/` |

Both conditions also require owner ID `177597577`, an allowed repository ID and a push
event. Bind each service account to its `attribute.delivery` value. Never bind on
`repository_id` alone: that would let the dev provider use the promotion identity.
Neither identity may write `evidence/`; only the dev environment's observer may.

The existing `ioh-publish-*` accounts can currently create under `releases/`. That grant
must move to `candidates/` before activation.

Updating a workflow requires: merge here, add the new SHA to the provider condition,
then bump the pinned SHA in the application callers.
