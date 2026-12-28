<div>
  <img align="right" height="40" src="./docs/scoutid.png" alt="ScoutID Logo">

  <h1>ScoutID Optimized Keycloak Image</h1>
</div>

> [!TIP]
> ScoutID documentation available at [ScoutID Wiki](https://github.com/Scouterna/scoutid-keycloak/wiki).
>
> This repo is part of a family:
> - [scoutid-keycloak](https://github.com/Scouterna/scoutid-keycloak)
> - [scoutid-keycloak-provider](https://github.com/Scouterna/scoutid-keycloak-provider) (this repo)
> - [scoutid-keycloak-theme](https://github.com/Scouterna/scoutid-keycloak-theme)
> - [scoutid-keycloak-infra](https://github.com/Scouterna/scoutid-keycloak-infra) (private)

This repository contains the sources to build the optimized version of Keycloak
that ScoutID runs.

Features:
- The [Azure Identity library](https://learn.microsoft.com/en-us/java/api/overview/azure/identity-readme?view=azure-java-stable) is installed.
- A custom Keycloak authenticator that authenticates towards Scoutnet is installed.
- Environment variables starting with `APPSETTING_KC_` are automatically trimmed to `KC_` to allow configuring environment variables through App Service.

## Building

The Docker image is built on every push to any branch. Images are tagged with
the commit hash in the format `sha-<hash>`, and pushes to the `main` branch will
additionally be tagged with the `latest` tag.

## Dependency updates

Dependabot (`.github/dependabot.yml`) opens PRs for the Keycloak, Maven and UBI base images in
`docker/Dockerfile` (checked daily on weekdays), and weekly for the e2e environment's images and the
GitHub Actions. Every PR builds the candidate image and runs the e2e suite (`build-image.yml`). Policy,
from `docs/test-and-release-plan.md` (T3):

- **Patch update of an image:** the PR opens at once, but is merged automatically only after a hold of
  3 days (`HOLD_DAYS` in `.github/scripts/hold-until.sh`), so that a broken or malicious release has
  time to be noticed. **For an urgent security fix, merge the PR by hand**; to stop an update, close
  its PR. `dependabot-automerge.yml` marks the PR with a comment; the daily `dependabot-held.yml`
  approves it and enables auto-merge once the hold has passed, counted from when the PR was opened or
  retitled. GitHub merges it when the required checks are green. If the default branch has no required
  status checks (or lacks `build` or `e2e / e2e`), neither happens and the run warns. If anyone but
  Dependabot pushes to the PR, it is not merged automatically. The workflows run the scripts from the
  base branch, not from the PR.
- Auto-merge is enabled with the GitHub App token (step 4 below), never `GITHUB_TOKEN`: a merge enabled
  with `GITHUB_TOKEN` starts no `push` workflows, so no image would be built. Without the App's secrets
  nothing is merged and the run warns. A merge by a person, for example of a minor or major PR, does
  start `build-image.yml`.
- **Minor or major update:** `dependabot-automerge.yml` posts one overview comment (upstream release
  notes, the upgrade notes to read, a link to the checks). A human reads it and approves. It is never
  approved automatically.
- Dependabot cannot follow `FROM image:${ARG}`, so the Keycloak tag is written out on both `FROM` lines.
  The provider and theme jars are released from their own repos: `bump-components.yml` runs daily (and
  on demand), reads the latest release of each, and opens or updates one PR per component with the same
  policy; the hold counts from the publication of the release. The Dockerfile verifies each downloaded jar against `SCOUTNET_PROVIDER_SHA256` and
  `SCOUTID_THEME_SHA256`; the bump script computes them from the release asset and writes them with the
  version. Its `scripts` are tested by `.github/scripts/test-scripts.sh`.
- `AZURE_IDENTITY_EXTENSIONS_VERSION` and the keycloak-config-cli tag (which must match the Keycloak major)
  are not covered by the patch policy; check them with each Keycloak major.

### Setup by a repository or organization admin

Do all of these:

1. Settings, General: enable **Allow auto-merge** and **Allow squash merging**.
2. Settings, Actions, General: enable **Allow GitHub Actions to create and approve pull requests**. If it
   is greyed out, enable it in the organization's settings first. Without it the patch approval is
   refused: the run warns, and a patch PR waits for a person to approve it.
3. Protect the default branch (branch protection or a ruleset):
   - require the status checks `build` and `e2e / e2e` of `build-image.yml`. **Without required checks
     auto-merge has nothing to wait for and merges at once.**
   - require one approval;
   - **dismiss stale approvals when new commits are pushed**, so that an automatic approval never covers
     commits added after it;
   - do not require review from code owners: the automatic approval cannot satisfy it.
4. Create a GitHub App (organization-owned) with the repository permissions Contents: read and write and
   Pull requests: read and write. Install it on `scoutid-keycloak` **and** `scoutid-keycloak-infra`,
   which uses the same secrets. What the workflow's own `GITHUB_TOKEN` does starts no workflows: the
   e2e checks would not run on a bump PR it opened, and no image would be built from a merge it
   enabled. With an App token both happen.
5. Add the App's Client ID and a generated private key (PEM) as the secrets `SCOUTID_BOT_CLIENT_ID` and
   `SCOUTID_BOT_PRIVATE_KEY` in both repositories (or as organization secrets limited to the two).
   They are Actions secrets; Dependabot secrets are not needed. When they are missing,
   `bump-components.yml` fails and `dependabot-held.yml` warns, both naming them.
6. Do not make the App a bypass actor. It neither approves nor bypasses protection.

Step 2 lets any workflow of this repository approve a PR, including one that a branch adds. The required
approval therefore guards against mistakes, not against someone with write access: grant that access
accordingly.
