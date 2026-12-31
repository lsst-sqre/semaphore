# Semaphore

Semaphore is the user messaging service for the Rubin Science Platform.
At the moment, it implements a broadcast service where Markdown-formatted messages in a GitHub repository can be displayed on the Rubin Science Platform (such in the homepage, [Squareone](https://github.com/lsst-sqre/squareone)).
It also provides a per-user notification service that allows admins and services to send notifications to users.

The broadcast repository used by the Rubin Science Platform is [lsst-sqre/rsp_broadcast](https://github.com/lsst-sqre/rsp_broadcast).

## Documentation

The primary documentation for Semaphore operators and developers is https://semaphore.lsst.io.

Semaphore's configuration in Phalanx is documented at https://phalanx.lsst.io/applications/semaphore/index.html

The design of Semaphore's broadcast system is written up in [SQR-060: Design of the Semaphore user broadcast message system for the Rubin Science Platform](https://sqr-060.lsst.io/).
The design of the user notification system is written up in [SQR-118: RSP user notifications](https://sqr-118.lsst.io/).

## Development

`make init` creates the development environment with uv and installs the Git hooks with prek.
Run the hooks, the type checker and the tests with nox (the tests need a running Docker daemon):

```sh
uv run --only-group=nox nox -s lint typing test
```

### Hook pins

prek runs the hooks in `.pre-commit-config.yaml` at each commit and in the `lint` session, which the `test` job of the CI workflow runs.
Each hook repository is pinned to a commit, and a comment names the tag of that commit:

```yaml
rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c  # frozen: v6.0.0
```

`make update-deps` runs `prek autoupdate --freeze --cooldown-days 7`, which moves each hook to its newest tag that is at least seven days old and updates the commit and the comment together.
The command also passes the tag patterns in the `PREK_EXCLUDE_TAGS` variable of the `Makefile` as `--exclude-tag` options, so that a hook doesn't move to a pre-release tag such as `v4.0.0-alpha.8` or `10.0.0b4`.
Don't run a plain `prek autoupdate`: it replaces the commits with tags, and it takes a pre-release when it is the newest tag.
The pin protects against a tag that is moved in the hook repository.
A pinned hook still installs its tool from PyPI.

### Dependency updates

`make update-deps` also updates every package in `uv.lock`, and sets `UV_VERSION` in the workflows and the uv image in the `Dockerfile` to the uv release that `uv.lock` then pins.
Like the hooks, the packages and uv itself move to the newest release that is at least seven days old.
The packages that Rubin Observatory publishes are exempt from this wait, so the command takes their newest release.
They are listed in the `UV_COOLDOWN_EXEMPT` variable in the `Makefile`: documenteer, safir, and safir-logging.
To exempt another package, add its name to that variable.
To exempt one only for a short time, see [When the wait blocks a release you need](#when-the-wait-blocks-a-release-you-need).

Don't set `exclude-newer` under `[tool.uv]` in `pyproject.toml` to get the same wait: that setting also applies to every `uv sync` and to Dependabot's own uv runs.

The Periodic CI workflow runs `make update-deps` before its weekly tests and doesn't commit the result, so it tests the releases that are past the wait.

Dependabot opens a grouped pull request each month for each of:

- the GitHub Actions;
- the Docker base image;
- the dependencies that `pyproject.toml` names, which it updates together with `uv.lock` (the `uv` updates);
- the hooks in `.pre-commit-config.yaml`, where it updates the commit and the comment of each pin together (the `pre-commit` updates).

Each of these updates waits seven days before it takes a release.
Dependabot security updates don't wait.

Dependabot doesn't update these:

- A package that is only in `uv.lock`, and not named in `pyproject.toml`.
  It changes with `make update-deps` or with a Dependabot security update.
- `UV_VERSION` in the workflows and the uv image in the `Dockerfile`.
  A Dependabot pull request can raise the `uv` pin in `uv.lock`, or the version of the `uv-lock` hook, past the uv version that the workflows install.
  Nothing compares these versions, and the next `make update-deps` updates all of them.

### When the wait blocks a release you need

`make update-deps` can't take a release that is less than seven days old unless the package is exempt.
You see that in two ways:

- `pyproject.toml` requires such a release, because you or a Dependabot security update raised a requirement.
  `make update-deps` stops with "No solution found", and the Periodic CI workflow fails in its "Update dependencies" step, until the release is seven days old.
- `uv.lock` holds such a release and `pyproject.toml` doesn't require it, for example after a Dependabot security update of a package that only the lock names.
  `make update-deps` moves the package back to an older release.
  `uv lock --upgrade-package <name>` after `make update-deps` takes the newest release of that package again, but only until the next `make update-deps`.

To keep the release, exempt the package for now and pin it, in one commit:

1. In the `Makefile`, below the `UV_COOLDOWN_EXEMPT` list:

   ```make
   # Temporary: example-package 1.2.3 (released 2027-01-05).
   # Remove with its constraint in pyproject.toml after 2027-01-12:
   # https://github.com/lsst-sqre/semaphore/issues/<number>
   UV_COOLDOWN_EXEMPT += example-package
   ```

2. In `pyproject.toml`, in a `[tool.uv]` table, which the file doesn't have yet:

   ```toml
   [tool.uv]
   # Temporary: see UV_COOLDOWN_EXEMPT in the Makefile.
   constraint-dependencies = ["example-package==1.2.3"]
   ```

   The pin is needed.
   An exempt package gets its newest release with no wait, so without the pin a later `make update-deps` could take a release that is newer than the one you checked.

3. Open an issue to remove both, and link it in the `Makefile` comment.

Then run `make update-deps` and commit `uv.lock` with these changes.
uv records the constraint in `uv.lock`, and `uv sync --locked` fails until it does.

When the release is seven days old, delete the `+=` line and the constraint, and run `make update-deps`.

## Future plans

Semaphore is intended to be a general-purpose user messaging service for the Rubin Science Platform.
Besides the broadcast service and user notifications, we plan to implement other communication APIs:

- A blogging service, where Rubin Science Platform operators and observatory staff can post news and updates into a standard JSON/RSS feed.
