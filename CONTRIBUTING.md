# Contributing

One rule: **nobody commits directly to `main`.** Everything goes through a pull request. This is enforced
on GitHub (branch protection), so it applies to everyone, every time.

By taking part you agree to the [code of conduct](CODE_OF_CONDUCT.md). Found a security problem? Don't
open an issue; follow [SECURITY.md](SECURITY.md).

## Day to day
0. Open or reuse a GitHub issue for each bug fix or app improvement, including fixes already applied on the
   table PC. Follow [SECURITY.md](SECURITY.md) for security reports.
1. `git switch main && git pull`
2. Branch from `main`: `git switch -c <type>/<short-description>`
   (e.g. `feat/drill-library`, `fix/replay-buffer-drift`)
3. Commit small and often.
4. `git push -u origin <branch>` and open a PR into `main`. Link the issue with `Closes #<number>`.
   Include the matching documentation and changelog updates in that PR.
5. CI must pass and **1 teammate must approve**. Reviewers are requested automatically: everyone in
   `.github/CODEOWNERS` except you. Then **squash and merge**. The branch is deleted automatically.
6. Never force-push to `main`. Force-pushing your own PR branch is fine.

## Branch names
`<type>/<kebab-case-description>` with type one of: `feat`, `fix`, `docs`, `chore`, `refactor`, `test`.

## Commit messages and PR titles
Use `<type>: <short imperative summary>`, for example `feat: add straight-in shot drill`.
An optional scope is allowed, as in `docs(replay): explain saved playback`. Aim for about 72 characters or fewer.
Because we squash-merge, the **PR title becomes the commit on `main`**, so CI checks the PR title.
Use the same types as branches. Put the "why" in the body.

## Pull requests
- Keep them small and focused: one idea per PR.
- Fill in the PR template. Say how you tested it (a clip, a drill run, a screenshot).
- Draft PRs are welcome for early feedback.
- Review within a working day if you can. Review the idea first, then the details.

## Hygiene
- No large videos or secrets in git (`.gitignore` blocks common video files). Share test clips elsewhere.
- Line endings are normalised by `.gitattributes`; don't fight it.

## One-time setup after cloning
```
pip install -r requirements-dev.txt
```
```
scripts/setup-hooks.sh        # or: git config core.hooksPath .githooks
```
The local hooks (block commits on `main`, check commit message format) are a convenience.
GitHub branch protection is the real enforcement.

## Ideas, bugs and decisions
- **Ideas and bugs live in GitHub Issues**, not in chat. Use the templates. Chat ideas get an issue so they don't get lost.
- Before you build something big (a new stage, a new dependency, a hardware choice), open an issue or a short
  decision record (`docs/decisions/`) and agree on the approach first.
- Reference the issue in the PR (`Closes #12`).

## Code standards (Python)
- Python 3.10+. Setup: `pip install -r requirements-dev.txt`.
- **Format and lint with ruff**: `ruff format .` and `ruff check .`. CI fails if either complains. Config is in `pyproject.toml`.
- Type hints on new functions. Short docstring on every module and every non-obvious function.
- Keep logic out of scripts: put it in small importable modules (like `replay/delay_buffer.py`) so it can be tested; scripts only wire things together.
- Hardware, camera index, paths, delays and thresholds are **arguments or config, never hard-coded**.
- Add new dependencies to `requirements.txt` (runtime) or `requirements-dev.txt` (tooling), with a reason in the PR.
  Prefer few, well-known libraries.
- No commented-out code, no stray `print` debugging, no large binary files in git.

## Testing
- Anything with logic gets a test in `tests/` (`pytest`). Bug fix = a test that fails before the fix.
- Code that needs the real camera or table can't run in CI: keep it thin, and describe your manual test in the PR
  (for example "ran on a 20 s clip, replay appeared after 10 s").
- Run `ruff check .`, `ruff format --check .` and `pytest` before pushing. CI runs the Python checks on
  3.12. To run the same browser behavior checks locally with Node.js, run these from the repository root.

  ```sh
  node tests/js/test_effects.js
  node tests/js/test_kiosk_start.js
  node tests/js/test_reconnect.js
  node tests/js/test_saved_replay.js
  ```

## Documentation
- **A change in behaviour, setup or usage updates the docs in the same PR** (README, this file, or `docs/`).
- The README stays the front page: what it is, how to run it, what's next. Detail goes in `docs/`.
- Write for a teammate who has never seen the code. Short sentences, concrete commands, no internal jargon.
- Notable decisions get a record in `docs/decisions/` (see the template there): what we chose, why, what we rejected.

## Changes and releases
- User-visible changes get a line in `CHANGELOG.md` under **Unreleased** (Added / Changed / Fixed), in the same PR.
  Pure refactors, tests and CI changes don't need one.
- Versioning is `MAJOR.MINOR.PATCH` in `pyproject.toml`. When a stage is usable on the real table, tag a release
  (`v0.1.0`) and move the Unreleased notes under it.

## Reviews and "done"
Review for, in order: does it do what the PR says, is it safe (nothing sensitive, nothing that breaks the table
setup), is it tested, is it readable, does the doc match. Be kind and specific; suggest, don't demand style nitpicks
that ruff would catch. Reply to reviews within a working day.

A PR is **done** when: CI is green, it's approved, tests and docs and changelog are updated, and you can say how you tested it.
The author merges (squash) after approval.

## This repository is public: nothing sensitive goes in
Everything here, including history, PRs, comments and issues, is visible to the whole internet and cannot
be reliably taken back. **Never commit or paste:**
- Passwords, API keys, tokens, private keys, `.env` files, Wi-Fi or router credentials
- Company-internal information: internal URLs, customer, product or project details, internal chat content
- Personal data: work or private email addresses, phone numbers, home addresses, photos or video of
  people who haven't agreed to it. Refer to teammates by first name only, and only if they're fine with it.
- Network details of the office (IP addresses, hostnames, camera or router logins)
- Anything covered by an NDA

Use a git-ignored `.env`/config file for settings and commit only an `.env.example` with fake values.
Set your commit email to your GitHub noreply address:
`git config user.email "<id>+<username>@users.noreply.github.com"`.

**Enforcement:** the pre-commit hook and CI (`sensitive-data` check) scan for keys, tokens, passwords and
email addresses. It reports locations and pattern categories. Put your own extra patterns (company domain, internal names) in a local, git-ignored
`.sensitive-patterns` file. GitHub secret scanning and push protection are enabled on the repo.

**If something sensitive gets in:** tell the maintainer straight away and **revoke/change the secret first**.
Removing it from a later commit is not enough, because it stays in history.
