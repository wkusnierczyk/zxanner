# Release notes

One file per release, `<version>.md`, which becomes the text of its GitHub release.

A release is cut like this:

1. On the release branch (`dev-<version>`), the last pull request sets the version
   (`uv run python tools/version.py set <version> && uv lock`) and adds its notes here.
2. `main` is fast-forwarded to the branch.
3. `v<version>` is tagged on `main`'s head and pushed. `.github/workflows/release.yml` checks the tag,
   runs every check again, builds the wheels and publishes the release, and the container image after
   trying it.
