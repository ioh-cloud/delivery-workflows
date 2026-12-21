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

## Release candidate publishing

`.github/workflows/publish.yml` is the trusted reusable workflow that application
repositories call on a main push, pinned to a full commit SHA. It:

1. reads its own revision from the signed OIDC `job_workflow_sha` claim and checks
   out this repository at exactly that revision (callers cannot choose policy code);
2. authorizes the exact main commit with `delivery/policy.py`;
3. builds each service listed in `delivery/apps.json` natively from the application
   Dockerfile, tagged by git tree (`tree-<sha>`, immutable), or reuses the existing
   image for an identical tree;
4. publishes a create-only `source.bundle` and `candidate.json` (exact digests) to
   `gs://ioh-delivery-releases-935196639923/releases/<app>/<run>/`.

Google Cloud access is keyless (Workload Identity Federation). The provider only
accepts the `ioh-cloud` owner ID, the three application repository IDs, the
`refs/heads/main` ref, a push event and this workflow at explicitly allowed
revisions. Each publisher service account can write only its own registry and
release prefix. Updating this workflow therefore requires: merge here, add the new
SHA to the provider condition, then bump the pinned SHA in the application callers.

This workflow does not deploy. Host brokers deploy a candidate only after
independent staging evidence. See `ioh-cloud/delivery-executor`.
