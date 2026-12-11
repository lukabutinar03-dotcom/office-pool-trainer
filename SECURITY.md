# Security policy

This repository is public, and every merge to `main` is deployed automatically to the table PC in the office
(see [docs/deployment.md](docs/deployment.md)). So a security problem here can mean code running on a real
machine on our network. Please report it privately, not in a public issue.

## Supported versions
Only the latest `main` is supported. That is what runs on the table PC; there are no releases to patch.

## What counts
For example:
- A way to run code on the table PC, for instance through the GitHub Actions workflows, the self-hosted
  runner or `scripts/deploy.ps1`.
- A way to get at the camera feeds or the phone stream from outside the PC.
- Secrets, personal data or internal company information committed to the repository or its history.
- A vulnerable dependency that the app actually uses.

Bugs in how the app plays back or scores shots are not security issues. Open a normal issue for those.

## How to report
1. Open the [Security Advisories page](../../security/advisories) and choose **Report a vulnerability**. Only
   the maintainers can see the report.
2. If you're a colleague, you can also tell [lbutinar](https://github.com/lbutinar) or
   [matejjaksa](https://github.com/matejjaksa) directly.

Please include what you found, how to reproduce it and what an attacker could do with it. Don't include
passwords, tokens or other secrets in the report: say where they are and we'll revoke them.

## What happens next
- We reply within a few working days. This is a hobby project, so there is no on-call.
- If the problem can affect the table PC, we first stop the deploys (disable the *Deploy* workflow or the
  runner) and revoke any exposed secret, then fix it.
- We tell you when it's fixed and, if you'd like, credit you in the changelog.

## Please don't
- Test against the table PC, the office network or anyone's phone. Try it on your own copy.
- Open a pull request that demonstrates the problem through a workflow. Pull requests from outside
  collaborators need approval before workflows run, and that approval is exactly what we want to keep.
