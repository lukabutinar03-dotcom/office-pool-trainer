# 0001 Deploy to the table PC with a self-hosted GitHub runner
Status: accepted
Date: 2026-12-02

The Stage 2 app uses separate Windows tasks for the web app and the Edge kiosk. For the current setup
and deployment recovery steps, see [Deployment to the table PC](../deployment.md).

## Context
The apps run on one mini PC at the table (Windows for now). We want every merge to `main` to update that PC
without anyone logging in. The repo is public, and the PC sits on the office network with no inbound access.

## Decision
Install a GitHub Actions self-hosted runner on the PC and run `scripts/deploy.ps1` from a workflow that triggers
only on `push` to `main`. The replay window is started by a scheduled task in the logged-in user's session,
because a Windows service cannot show windows. The deploy script stops and starts that task.

## Alternatives considered
- **Polling script on a timer** (`git fetch` every minute): simplest, nothing exposed, no fork-PR risk. Rejected
  because deploys do not show in GitHub and CI status is not checked unless we add extra API calls. Fine as a
  fallback if the runner causes trouble.
- **Webhook to the PC**: needs an inbound hole in the office network. Rejected.
- **Cloud deploy**: nothing to deploy to; the app needs the local camera and screen.

## Consequences
- Deploys are visible and retryable in the Actions tab.
- The runner is code execution on the table PC, so fork-PR approval and branch protection must stay on
  (see `docs/deployment.md`).
- The PC must stay logged in (auto-login) for the replay window to appear.
- Ubuntu later would mean a new deploy script and a systemd user service instead of the scheduled task.
