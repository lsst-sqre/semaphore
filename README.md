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

`make update-deps` also updates every package in `uv.lock` to its newest release, and sets `UV_VERSION` in the workflows and the uv image in the `Dockerfile` to the newest uv release.
Only the hooks wait seven days, so the `uv-lock` hook can be on an older uv release than `UV_VERSION`.
The Periodic CI workflow runs `make update-deps` before its weekly tests and doesn't commit the result.

Dependabot opens a grouped pull request each month for each of:

- the GitHub Actions;
- the Docker base image;
- the hooks in `.pre-commit-config.yaml`, where it updates the commit and the comment of each pin together (the `pre-commit` updates).

Each of these updates waits seven days before it takes a release.
Dependabot security updates don't wait.

Dependabot doesn't update these:

- The Python packages in `pyproject.toml` and `uv.lock`.
  They change with `make update-deps` or with a Dependabot security update.
- `UV_VERSION` in the workflows and the uv image in the `Dockerfile`.
  A `pre-commit` update can move the `uv-lock` hook to a newer uv release than these.
  Nothing compares the versions.

## Future plans

Semaphore is intended to be a general-purpose user messaging service for the Rubin Science Platform.
Besides the broadcast service and user notifications, we plan to implement other communication APIs:

- A blogging service, where Rubin Science Platform operators and observatory staff can post news and updates into a standard JSON/RSS feed.
