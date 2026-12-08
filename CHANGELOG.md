# Change log

Semaphore is versioned with [semver](https://semver.org/).
Dependencies are updated to the latest available version during each release, and aren't noted here.

Find changes for the upcoming release in the project's [changelog.d directory](https://github.com/lsst-sqre/semaphore/tree/main/changelog.d/).

<!-- scriv-insert-here -->

<a id='changelog-3.0.1'></a>
## 3.0.1 (2026-12-08)

### Other changes

- Switch from HTTPX to HTTPX2 for requests to GitHub, following the same switch in Safir 16.0.0, which Semaphore now requires. HTTPX is no longer publicly maintained. HTTPX2 verifies TLS certificates against the operating system's trust store rather than the certifi bundle.

<a id='changelog-3.0.0'></a>
## 3.0.0 (2026-12-03)

### Backwards-incompatible changes

- Semaphore only accepts broadcast messages from the GitHub repositories listed in the new `SEMAPHORE_GITHUB_REPOS` environment variable, a comma-separated list of `owner/repo` names. `SEMAPHORE_GITHUB_REPOS` must be set to use the GitHub App: if the GitHub App credentials are set but the list is unset or empty, the GitHub App is disabled. Forks are rejected even if they are listed. Pushes from other repositories are acknowledged, ignored, and logged as a warning. At startup, other repositories that the GitHub App can see, and installations on accounts that own no listed repository, are skipped with a warning.

### New features

- After loading broadcasts at startup, Semaphore logs a summary that includes the number of repositories and installations that failed to load (`failed_repo_count` and `failed_installation_count`). It also logs a warning that lists any repository in `SEMAPHORE_GITHUB_REPOS` that no installation of the GitHub App can see, for example because its name is misspelled or the app isn't installed on it.

### Bug fixes

- Semaphore starts even if GitHub fails or can't be reached while it loads broadcasts at startup, for example with a server error, a timeout, an exceeded rate limit or an authentication error, rather than crash-looping. This applies to listing the GitHub App's installations, authorizing an installation, listing its repositories, and reading a repository's broadcasts. Semaphore logs a warning, loads what it can, and retries the rest in the background, waiting longer between attempts up to five minutes. The broadcasts are then served without a restart. Each Semaphore replica retries on its own.
- A malformed broadcast file, a source repository with no `broadcasts` directory, or a suspended installation of the GitHub App no longer stops Semaphore from starting. A malformed file or a suspended installation is skipped with a warning, and a repository with no `broadcasts` directory is loaded as a repository with no broadcasts.
- When Semaphore loads broadcasts at startup, it reads every page of the repositories that the GitHub App installation can see, rather than only the first page.
- Semaphore publishes broadcasts from pushes to a repository's actual default branch, rather than from pushes to a branch named `main`. Pushes to other branches, and pushes that delete a branch, are ignored.
- A push webhook that GitHub redelivers, or that arrives after a later push, no longer reverts a broadcast to older content or brings back a deleted broadcast. Semaphore now reads every broadcast file that a push adds, changes or removes at the default branch's current head commit, and processes pushes to one repository one at a time.
- After a force push to a repository's default branch, or the first push after its default branch is changed or renamed, Semaphore reloads all of the repository's broadcasts from the branch's head commit. Before, a broadcast whose file was only in the discarded history was served until Semaphore restarted, and a change of default branch left a second copy of each broadcast that later pushes never updated or removed.
- A broadcast whose `env` is changed by a push so that it no longer includes Semaphore's Phalanx environment is removed, rather than being served until Semaphore restarts.
- If GitHub fails or can't be reached while Semaphore processes a push, Semaphore keeps serving the broadcasts it couldn't read and reloads the repository in the background once GitHub recovers, as it does after a failure at startup. Before, the repository's broadcasts stayed out of date until the next push or restart, since GitHub doesn't redeliver failed webhooks on its own. A background reload reads the repository in full from its current default branch, so a broadcast deleted in the meantime stops being served.
- The GitHub webhook endpoint returns a 401 response for a request with a missing or invalid signature, and a 400 response for a request with an unsupported content type or a payload without an `installation.id`. It logs each of these as a warning. Before, they raised unhandled exceptions, which returned a 500 response and posted a Slack alert.
- `GET /semaphore/v1/broadcasts` no longer fails with a 500 error when it is called while Semaphore adds or removes broadcasts, for example while it processes a push or reloads a repository in the background.

<a id='changelog-2.0.2'></a>
## 2.0.2 (2026-11-19)

### Other changes

- Update pinned dependencies, including SQLAlchemy 2.1 and opentelemetry-api 1.45.2. The latter picks up the fix for a denial of service through quadratic-time `traceparent` parsing ([GHSA-mf5v-w3w3-f6cg](https://github.com/advisories/GHSA-mf5v-w3w3-f6cg)) proposed by Dependabot.
- Update the Docker base image to Python 3.14.10.

<a id='changelog-2.0.1'></a>
## 2.0.1 (2026-09-14)

### Other changes

- Enable SQLAlchemy pessimistic connection checking (`pool_pre_ping=True`) on the database session dependency, following the recommendation added in Safir 15.2.0. A connection dropped by the database server while the service was idle is now detected and replaced transparently instead of failing the next request.
- Update pinned dependencies, including GitPython 3.1.62 and Tornado 6.5.8, which pick up the security fixes proposed by Dependabot.

<a id='changelog-2.0.0'></a>
## 2.0.0 (2026-07-08)

### Backwards-incompatible changes

- Add support for creating, listing, and retrieving user notifications. Either services or administrators can create notifications. Services can only manage the notifications that the service created. Semaphore now requires a PostgreSQL database for storage of user notifications.

### Bug fixes

- Fix serving of API documentation. A previous refactor caused FastAPI to incorrectly mount the documentation links on paths with an initial double slash.

### Other changes

- Semaphore now uses [nox](https://nox.thea.codes/en/stable/index.html) as the build system for development and testing instead of tox.

<a id='changelog-1.0.1'></a>
## 1.0.1 (2026-05-26)

### Bug fixes

- Fix erratic memory leak in date calculations or Markdown generation for broadcast messages.

<a id='changelog-1.0.0'></a>
## 1.0.0 (2026-05-06)

### Backwards-incompatible changes

- Rename `config.profile` to `config.logProfile` in the Helm configuration to make it clearer what this field controls.

### New features

- Add support for configuring a Slack webhook for alerting, and send uncaught exceptions to that webhook if configured.
- Optionally report errors to Sentry.

### Other changes

- The Semaphore change log is now maintained using [scriv](https://scriv.readthedocs.io/en/latest/).
- Semaphore now uses [uv](https://github.com/astral-sh/uv) to maintain frozen dependencies and set up a development environment.

<a id='changelog-0.5.0'></a>
## 0.5.0 (2024-06-26)

### Backwards-incompatible changes

- Reorganized the broadcast message categories to be: `info`, `notice` (new), and `outage` (new). The old `maintenance` category has been removed and is now equivalent to `notice`.

### Other changes

- Added documentation for Semaphore's configuration environment variables and how to configure Semaphore's GitHub App integration.
- Added a Redoc subsite for the API documentation.

## 0.4.0 (2023-04-14)

### New features

- Summaries will now be interpreted using the first provided body paragraph unless defined in the `summary` property in the post metadata.

## 0.3.0 (2022-04-14)

### New features

- Broadcast messages can now have a "category," which you can set in the YAML front-matter. The default behavior is `category: maintenance`, which matches the idiomatic use of broadcasts up to this point. However, you can also set `category: info` to publish informational messages, like general announcements. The category is present in the JSON data model for broadcasts published from the API. Note that "category" is an enumeration: only `info` or `maintenance` are allowed values.
- Semaphore is now cross-published to the GitHub Container Registry, `ghcr.io/lsst-sqre/semaphore`.

## 0.2.1 (2021-08-12)

### Bug fixes

- Prevent the ``/v1/broadcasts`` endpoint from showing disabled messages.

## 0.2.0 (2021-08-06)

This is the initial working version of Semaphore, featuring the ability to source broadcast messages from GitHub, and get updates for those messages through GitHub webhooks.
