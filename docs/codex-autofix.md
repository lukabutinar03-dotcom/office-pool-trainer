# Automatic fixes for Codex reviews

When the Codex connector completes a code review with unresolved findings on the current commit of an open PR, GitHub Actions can ask Codex to verify and fix them. This applies to same-repository PRs opened by `lbutinar` or the repository owner against `main`. A GitHub-hosted runner checks proposed changes before a fix commit is pushed to the PR branch. The existing approval and merge process still controls deployment to the office PC.

## Enable the workflow

1. In GitHub repository settings, create an Actions environment named `codex-autofix`.
2. Under **Deployment branches and tags**, select **Selected branches and tags** and allow the `main` branch.
3. Add an environment secret named `CODEX_AUTOFIX_OPENAI_API_KEY` using a key from a billed OpenAI API project. The Codex connector's review settings and the OpenAI API credential are configured separately.
4. Merge the workflow into `main`. To check an existing eligible PR, request another review with `@codex review`.

The fixer can change regular files under `replay/`, `tests/`, and `docs/`. Handle workflow and deployment findings in the PR as a maintainer. The run skips stale or resolved review comments and leaves the branch alone when there is no patch or the checks fail. Find the outcome in **Actions → Fix Codex review findings**.

Each fix cycle starts from a reviewed commit that came from outside this workflow. If the branch advances during the run, request a new review on the updated commit.

The workflow tests the patch before it pushes. GitHub may also ask a maintainer to approve the regular PR CI runs triggered by the bot's commit. Keep the existing review and merge requirements in place.
