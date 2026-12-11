# GitHub workflow

For bug fixes and app improvements in this repository, open or reuse a GitHub issue and open a pull request that links to it. Do this even when the change is already applied to the local app.

## Code Review Rules

- Flag scoring changes that alter scores or turn and win handling for an existing game mode outside the intended rule change, or that make previously saved scores unreadable or change their meaning.
- Flag replay changes that play a different shot from the one selected, or that make a shot available through delayed playback before the configured delay has elapsed.
- Flag workflow changes that let pull request code run on the office PC before maintainer approval, or let a deployment run from a branch other than `main`.
