"""Test utilities for Semaphore's GitHub App integration.

These helpers configure the GitHub App, sign and post webhook events to
Semaphore, and mock the GitHub REST API with respx, including the app
installations, repositories and contents that Semaphore reads at startup and
the branch heads that it resolves for pushes and reloads.

Semaphore uses HTTPX2, so the clients, responses and exceptions that it sees
are from ``httpx2``. respx does not natively support HTTPX2 yet: it passes an
``httpx.Request`` to a mock and requires an ``httpx.Response`` from it, so
the requests and responses of the mocked GitHub API are from ``httpx``.
"""

import asyncio
import copy
import hashlib
import hmac
import json
import zlib
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import cache
from typing import Any, override
from uuid import uuid4

import httpx
import httpx2
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from .config import reload_config

__all__ = [
    "DEFAULT_AFTER_SHA",
    "GITHUB_APP_ID",
    "GITHUB_INSTALLATION_ID",
    "GITHUB_REPO",
    "GITHUB_WEBHOOK_SECRET",
    "NULL_SHA",
    "GitHubMock",
    "HeldResponse",
    "configure_github_app",
    "get_installation_token",
    "make_installation",
    "make_message_id",
    "make_push_payload",
    "make_repository",
    "post_github_webhook",
    "post_github_webhook_body",
    "sign_webhook_body",
]

GITHUB_API_URL = "https://api.github.com"
"""Base URL of the GitHub REST API."""

GITHUB_APP_ID = "1234"
"""GitHub App ID used in tests."""

GITHUB_INSTALLATION_ID = 5678
"""ID of the GitHub App installation that sends test webhooks."""

GITHUB_REPO = "lsst-sqre/rsp_broadcast"
"""Repository in the allowlist that `configure_github_app` sets."""

GITHUB_WEBHOOK_SECRET = "test-webhook-secret"
"""Webhook secret that `configure_github_app` sets and webhooks are signed
with.
"""

DEFAULT_AFTER_SHA = "c0ffee" + "0" * 34
"""Commit SHA a test push moves its branch to, unless set."""

DEFAULT_BEFORE_SHA = "decade" + "0" * 34
"""Commit SHA a test push moves its branch from, unless set."""

NULL_SHA = "0" * 40
"""Commit SHA GitHub reports for the far side of a push that creates or
deletes a ref.
"""


@cache
def get_github_app_private_key() -> str:
    """Return a PEM-encoded RSA key to sign GitHub App JWTs with.

    The key is generated once per test session rather than stored in the
    repository.
    """
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        Encoding.PEM, PrivateFormat.TraditionalOpenSSL, NoEncryption()
    )
    return pem.decode()


def configure_github_app(
    monkeypatch: pytest.MonkeyPatch, *, repos: str | None = GITHUB_REPO
) -> None:
    """Configure the GitHub App through the environment for one test.

    Parameters
    ----------
    monkeypatch
        The pytest monkeypatch fixture of the test.
    repos
        Value of ``SEMAPHORE_GITHUB_REPOS``, or `None` to leave it unset.
    """
    monkeypatch.delenv("SEMAPHORE_ENABLE_GITHUB_APP", raising=False)
    monkeypatch.setenv("SEMAPHORE_GITHUB_APP_ID", GITHUB_APP_ID)
    monkeypatch.setenv(
        "SEMAPHORE_GITHUB_APP_PRIVATE_KEY", get_github_app_private_key()
    )
    monkeypatch.setenv(
        "SEMAPHORE_GITHUB_WEBHOOK_SECRET", GITHUB_WEBHOOK_SECRET
    )
    if repos is None:
        monkeypatch.delenv("SEMAPHORE_GITHUB_REPOS", raising=False)
    else:
        monkeypatch.setenv("SEMAPHORE_GITHUB_REPOS", repos)
    reload_config(monkeypatch)


def _split_pages(
    items: list[dict[str, Any]], per_page: int | None
) -> list[list[dict[str, Any]]]:
    """Split the items of a GitHub listing into its pages.

    Each page has ``per_page`` items, or all of them if `None`. A listing
    without items has one empty page.
    """
    size = per_page or max(len(items), 1)
    return [items[i : i + size] for i in range(0, max(len(items), 1), size)]


def get_installation_token(installation_id: int) -> str:
    """Return the access token `GitHubMock` issues to an installation."""
    return f"ghs_test-installation-{installation_id}"


def make_installation(
    installation_id: int = GITHUB_INSTALLATION_ID,
    *,
    account: str = GITHUB_REPO.split("/", maxsplit=1)[0],
    suspended: bool = False,
) -> dict[str, Any]:
    """Make a GitHub App installation resource, as listed by the REST API.

    Only the fields Semaphore reads, plus a few for realism, are included.

    Parameters
    ----------
    installation_id
        ID of the installation.
    account
        Login of the user or organization the app is installed on. By
        default, the owner of `GITHUB_REPO`.
    suspended
        Whether the installation is suspended.

    Returns
    -------
    dict
        The installation resource.
    """
    return {
        "id": installation_id,
        "account": {"login": account, "type": "Organization"},
        "app_id": int(GITHUB_APP_ID),
        "target_type": "Organization",
        "repository_selection": "selected",
        "suspended_at": "2026-01-01T00:00:00Z" if suspended else None,
        "suspended_by": {"login": "admin"} if suspended else None,
    }


def make_message_id(
    path: str, *, repo: str = GITHUB_REPO, ref: str = "refs/heads/main"
) -> str:
    """Return the identifier of a broadcast message sourced from GitHub."""
    return f"github.com/{repo}/{path}/?ref={ref}"


def make_repository(
    repo: str = GITHUB_REPO,
    *,
    fork: bool = False,
    default_branch: str = "main",
) -> dict[str, Any]:
    """Make a GitHub repository resource, as listed by the REST API.

    Only the fields Semaphore reads, plus a few for realism, are included.

    Parameters
    ----------
    repo
        Full name (``owner/repo``) of the repository.
    fork
        Whether the repository is a fork.
    default_branch
        The repository's default branch.

    Returns
    -------
    dict
        The repository resource.
    """
    owner, name = repo.split("/")
    return {
        "id": zlib.crc32(repo.encode()),
        "name": name,
        "full_name": repo,
        "owner": {"login": owner},
        "private": False,
        "fork": fork,
        "default_branch": default_branch,
        "url": f"{GITHUB_API_URL}/repos/{repo}",
        "contents_url": f"{GITHUB_API_URL}/repos/{repo}/contents/{{+path}}",
    }


def make_push_payload(
    *,
    repo: str = GITHUB_REPO,
    fork: bool = False,
    ref: str = "refs/heads/main",
    default_branch: str = "main",
    before: str = DEFAULT_BEFORE_SHA,
    after: str = DEFAULT_AFTER_SHA,
    deleted: bool = False,
    forced: bool = False,
    added: list[str] | None = None,
    modified: list[str] | None = None,
    removed: list[str] | None = None,
    installation_id: int = GITHUB_INSTALLATION_ID,
) -> dict[str, Any]:
    """Make the payload of a GitHub ``push`` webhook event.

    The payload has one commit with the given file changes. Only the fields
    Semaphore reads, plus a few for realism, are included.

    Parameters
    ----------
    repo
        Full name (``owner/repo``) of the pushed repository.
    fork
        Whether the pushed repository is a fork.
    ref
        Git ref that was pushed.
    default_branch
        The repository's default branch.
    before
        Commit SHA of the ref before the push.
    after
        Commit SHA of the ref after the push.
    deleted
        Whether the push deletes the ref. GitHub also sets ``after`` to
        `NULL_SHA` for such a push.
    forced
        Whether the push is a force push, which may discard commits that
        were on the ref.
    added
        Paths of files the commit adds.
    modified
        Paths of files the commit modifies.
    removed
        Paths of files the commit removes.
    installation_id
        ID of the GitHub App installation that sends the event.

    Returns
    -------
    dict
        The webhook payload.
    """
    owner = repo.split("/", maxsplit=1)[0]
    commit = {
        "id": after,
        "message": "Update broadcasts",
        "added": added or [],
        "modified": modified or [],
        "removed": removed or [],
    }
    return {
        "ref": ref,
        "before": before,
        "after": after,
        "created": False,
        "deleted": deleted,
        "forced": forced,
        "repository": {
            **make_repository(repo, fork=fork, default_branch=default_branch),
            # Push payloads describe the repository slightly differently
            # from the REST API.
            "owner": {"name": owner, "login": owner},
            "master_branch": default_branch,
            "url": f"https://github.com/{repo}",
        },
        "installation": {"id": installation_id},
        "commits": [commit],
        "head_commit": commit,
    }


async def post_github_webhook(
    client: httpx2.AsyncClient, event: str, payload: dict[str, Any]
) -> httpx2.Response:
    """Post a webhook event to Semaphore, signed as GitHub would sign it.

    Parameters
    ----------
    client
        Client for the Semaphore app.
    event
        Name of the GitHub event, such as ``push``.
    payload
        Payload of the event.

    Returns
    -------
    httpx2.Response
        Semaphore's response.
    """
    body = json.dumps(payload).encode()
    return await post_github_webhook_body(
        client, event, body, signature=sign_webhook_body(body)
    )


async def post_github_webhook_body(
    client: httpx2.AsyncClient,
    event: str,
    body: bytes,
    *,
    signature: str | bytes | None,
    signature_header: str = "X-Hub-Signature-256",
    content_type: str = "application/json",
) -> httpx2.Response:
    """Post a webhook request with a given body and signature to Semaphore.

    Use this to post a request that GitHub would not send, such as one with
    a missing or wrong signature.

    Parameters
    ----------
    client
        Client for the Semaphore app.
    event
        Name of the GitHub event, such as ``push``.
    body
        Body of the request.
    signature
        Value of the signature header, or `None` to send no signature.
        `sign_webhook_body` returns the signature that GitHub would send.
        Pass `bytes` to send a value that isn't ASCII, which HTTPX2 rejects as
        a `str`.
    signature_header
        Name of the signature header. GitHub also sends the deprecated SHA-1
        signature as ``X-Hub-Signature``.
    content_type
        Value of the ``Content-Type`` header.

    Returns
    -------
    httpx2.Response
        Semaphore's response.
    """
    headers = {
        b"Content-Type": content_type.encode(),
        b"X-GitHub-Event": event.encode(),
        b"X-GitHub-Delivery": str(uuid4()).encode(),
    }
    if signature is not None:
        if isinstance(signature, str):
            signature = signature.encode()
        headers[signature_header.encode()] = signature
    return await client.post(
        "/semaphore/github/webhook", content=body, headers=headers
    )


def sign_webhook_body(body: bytes) -> str:
    """Sign a webhook request body as GitHub would sign it.

    Parameters
    ----------
    body
        Body of the request.

    Returns
    -------
    str
        Value of the ``X-Hub-Signature-256`` header for the body, signed with
        the webhook secret that `configure_github_app` sets.
    """
    digest = hmac.new(
        GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256
    ).hexdigest()
    return f"sha256={digest}"


class HeldResponse:
    """Hold a mocked GitHub response until the test releases it.

    Pass an instance to a `GitHubMock` method that accepts one, so that the
    test can act while Semaphore waits for GitHub's response.
    """

    def __init__(self) -> None:
        self._requested = asyncio.Event()
        self._released = asyncio.Event()

    async def wait_for_request(self) -> None:
        """Wait, for up to five seconds, until the request is made."""
        async with asyncio.timeout(5):
            await self._requested.wait()

    def release(self) -> None:
        """Let the mock send the response."""
        self._released.set()

    async def hold(self) -> None:
        """Note the request and wait until the test releases the response.

        The mock calls this when the request is made.
        """
        self._requested.set()
        await self._released.wait()


type _Responder = Callable[[httpx.Request], Awaitable[httpx.Response]]
"""Make the response of the mocked GitHub API to a request, or raise the
exception that the request fails with.
"""


@dataclass
class _MockedResponse:
    """A response of the mocked GitHub API and the requests it is served to."""

    method: str
    """HTTP method of the requests."""

    url: httpx.URL
    """URL of the requests, without query parameters."""

    params: dict[str, str]
    """Query parameters of the requests."""

    headers: dict[str, str]
    """Headers that the requests must have, among others."""

    respond: _Responder
    """Make the response, or raise the exception that the request fails
    with.
    """

    is_reusable: bool
    """Whether the response is served to any number of requests rather than
    to one.
    """

    is_optional: bool
    """Whether the test passes even if the response is not requested."""

    request_count: int = 0
    """Number of requests the response was served to."""

    def matches(self, request: httpx.Request) -> bool:
        """Determine whether the response can be served to a request.

        The query parameters of the request must be exactly the expected
        ones, so a response mocked without query parameters is not served to
        a request for another page or for a ref.
        """
        return (
            request.method == self.method
            and request.url.copy_with(query=None) == self.url
            and dict(request.url.params) == self.params
            and all(
                request.headers.get(name) == value
                for name, value in self.headers.items()
            )
        )

    @override
    def __str__(self) -> str:
        description = f"{self.method} {self.url}"
        if self.params:
            description += f" with {self.params} query parameters"
        if self.headers:
            description += f" with {self.headers} headers"
        return description


class GitHubMock:
    """Mock the GitHub REST API as seen by Semaphore's GitHub App.

    Requests that no mocked response matches fail the test, as do mocked
    responses that are never requested. Call `assert_all_expected` at the
    end of the test to check both, as the ``github_mock`` fixture does.

    Unless it is reusable, a mocked response is served to one request. If
    several mocked responses match a request, it gets the first one that was
    not served yet, so responses to the same request are served in the order
    they were mocked.

    Parameters
    ----------
    respx_router
        The respx router of the pytest-httpx2 ``httpx2_mock`` fixture, which
        mocks the requests that HTTPX2 clients make.
    """

    def __init__(self, respx_router: respx.Router) -> None:
        self._responses: list[_MockedResponse] = []
        self._requests: list[httpx.Request] = []
        self._unexpected_requests: list[httpx.Request] = []
        respx_router.route().mock(side_effect=self._respond)

    async def _respond(self, request: httpx.Request) -> httpx.Response | None:
        """Serve a mocked response to a request.

        respx calls this for each request that an HTTPX2 client makes, to
        GitHub or to any other host. If no mocked response is left for the
        request, it is noted as unexpected and `None` is returned, which
        makes respx fail the request with an `AssertionError`.
        """
        self._requests.append(request)
        matching = [r for r in self._responses if r.matches(request)]
        response = next((r for r in matching if not r.request_count), None)
        if response is None and matching and matching[-1].is_reusable:
            response = matching[-1]
        if response is None:
            self._unexpected_requests.append(request)
            return None
        response.request_count += 1
        return await response.respond(request)

    def _add_callback(
        self,
        respond: _Responder,
        *,
        method: str,
        url: str,
        match_params: dict[str, str] | None = None,
        match_headers: dict[str, str] | None = None,
        is_reusable: bool = False,
        is_optional: bool = False,
    ) -> None:
        """Mock a response that a callback makes.

        Parameters
        ----------
        respond
            Called with the request to make its response, or to raise the
            exception that the request fails with.
        method
            HTTP method of the requests the response is served to.
        url
            URL of those requests, without query parameters.
        match_params
            Query parameters of those requests. By default, the requests
            must have no query parameters.
        match_headers
            Headers that those requests must have, among others.
        is_reusable
            Whether the response is served to any number of requests rather
            than to one.
        is_optional
            Whether the test passes even if the response is not requested.
        """
        self._responses.append(
            _MockedResponse(
                method=method,
                url=httpx.URL(url),
                params=match_params or {},
                headers=match_headers or {},
                respond=respond,
                is_reusable=is_reusable,
                is_optional=is_optional,
            )
        )

    def _add_response(
        self,
        *,
        method: str,
        url: str,
        match_params: dict[str, str] | None = None,
        match_headers: dict[str, str] | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        json: Any = None,
        text: str | None = None,
        is_reusable: bool = False,
        is_optional: bool = False,
    ) -> None:
        """Mock a response with a given status, headers and body.

        Parameters
        ----------
        method
            HTTP method of the requests the response is served to.
        url
            URL of those requests, without query parameters.
        match_params
            Query parameters of those requests. By default, the requests
            must have no query parameters.
        match_headers
            Headers that those requests must have, among others.
        status_code
            HTTP status code of the response.
        headers
            Headers of the response.
        json
            Body of the response, to encode as JSON.
        text
            Body of the response, as text.
        is_reusable
            Whether the response is served to any number of requests rather
            than to one.
        is_optional
            Whether the test passes even if the response is not requested.
        """
        json = copy.deepcopy(json)

        async def respond(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code, headers=headers, json=json, text=text
            )

        self._add_callback(
            respond,
            method=method,
            url=url,
            match_params=match_params,
            match_headers=match_headers,
            is_reusable=is_reusable,
            is_optional=is_optional,
        )

    def _add_exception(
        self, exception: Exception, *, method: str, url: str
    ) -> None:
        """Mock one request that fails with an exception.

        Parameters
        ----------
        exception
            The exception that the request raises in Semaphore, such as an
            `httpx2.TransportError`.
        method
            HTTP method of the request.
        url
            URL of the request, which must have no query parameters.
        """

        async def respond(request: httpx.Request) -> httpx.Response:
            raise exception

        self._add_callback(respond, method=method, url=url)

    def assert_all_expected(self) -> None:
        """Check that Semaphore made the requests that the test mocked, and
        no other request.

        Raises
        ------
        AssertionError
            Raised if a mocked response that is not optional was never
            requested, or if a request was made that no mocked response
            matched.
        """
        not_requested = [
            f"- {r}"
            for r in self._responses
            if not r.is_optional and not r.request_count
        ]
        assert not not_requested, (
            "The following GitHub responses are mocked but not requested:\n"
            + "\n".join(not_requested)
        )
        unexpected = [
            f"- {r.method} {r.url}" for r in self._unexpected_requests
        ]
        assert not unexpected, (
            "The following requests were not expected:\n"
            + "\n".join(unexpected)
        )

    def mock_installations(
        self,
        installations: Iterable[dict[str, Any]],
        *,
        per_page: int | None = None,
        failed_page: int | None = None,
    ) -> None:
        """Mock one listing of the installations of the app.

        The listing is split into pages, each requested once, which are
        linked as in `mock_installation_repositories`. Mock the listing again
        to serve it to a later request.

        Parameters
        ----------
        installations
            Installation resources, such as from `make_installation`, in the
            order GitHub lists them.
        per_page
            Number of installations on each page, or `None` to list them all
            on one page.
        failed_page
            If set, GitHub fails the request for this page, numbered from 1,
            with a 502, and the later pages are not mocked.
        """
        url = f"{GITHUB_API_URL}/app/installations"
        pages = _split_pages(list(installations), per_page)
        for number, page in enumerate(pages, start=1):
            match_params = {"page": str(number)} if number > 1 else None
            if number == failed_page:
                self._add_response(
                    method="GET",
                    url=url,
                    match_params=match_params,
                    status_code=502,
                    json={"message": "GitHub error"},
                )
                return
            headers = {}
            if number < len(pages):
                headers["Link"] = f'<{url}?page={number + 1}>; rel="next"'
            self._add_response(
                method="GET",
                url=url,
                match_params=match_params,
                headers=headers,
                json=page,
            )

    def mock_installations_error(
        self, *, status_code: int, times: int = 1
    ) -> None:
        """Mock requests for the list of installations of the app that
        GitHub fails.

        Each of the next ``times`` requests for the first page of the
        listing fails, and each must be made. Mock the listing afterwards
        with `mock_installations` to serve it to the request after those, as
        when GitHub recovers.

        Parameters
        ----------
        status_code
            HTTP status code of GitHub's error response.
        times
            Number of requests that fail.
        """
        for _ in range(times):
            self._add_response(
                method="GET",
                url=f"{GITHUB_API_URL}/app/installations",
                status_code=status_code,
                json={"message": "GitHub error"},
            )

    def mock_installations_unreachable(self) -> None:
        """Mock one request for the list of installations of the app that
        cannot reach GitHub.

        The next request for the first page of the listing raises
        `httpx2.ConnectError`, and it must be made. Mock the listing afterwards
        with `mock_installations` to serve it to the request after that.
        """
        self._add_exception(
            httpx2.ConnectError("Could not connect to GitHub"),
            method="GET",
            url=f"{GITHUB_API_URL}/app/installations",
        )

    def mock_installation_token(
        self, installation_id: int = GITHUB_INSTALLATION_ID
    ) -> None:
        """Mock creating access tokens for an installation of the app.

        Any number of tokens may be created, but at least one must be. The
        token is `get_installation_token` of the installation. To fail the
        first requests, mock them with `mock_installation_token_error` before
        calling this.
        """
        self._add_response(
            method="POST",
            url=(
                f"{GITHUB_API_URL}/app/installations/{installation_id}"
                "/access_tokens"
            ),
            status_code=201,
            json={
                "token": get_installation_token(installation_id),
                "expires_at": "2099-01-01T00:00:00Z",
            },
            is_reusable=True,
        )

    def mock_installation_token_error(
        self,
        installation_id: int = GITHUB_INSTALLATION_ID,
        *,
        status_code: int,
        times: int = 1,
    ) -> None:
        """Mock requests to create an access token for an installation of the
        app that GitHub fails.

        Each of the next ``times`` requests fails, and each must be made.
        Mock the token afterwards with `mock_installation_token` to create
        tokens for the requests after those, as when GitHub recovers.

        Parameters
        ----------
        installation_id
            ID of the installation.
        status_code
            HTTP status code of GitHub's error response.
        times
            Number of requests that fail.
        """
        for _ in range(times):
            self._add_response(
                method="POST",
                url=(
                    f"{GITHUB_API_URL}/app/installations/{installation_id}"
                    "/access_tokens"
                ),
                status_code=status_code,
                json={"message": "GitHub error"},
            )

    def mock_installation_repositories(
        self,
        repositories: list[dict[str, Any]],
        *,
        installation_id: int = GITHUB_INSTALLATION_ID,
        per_page: int | None = None,
    ) -> None:
        """Mock listing the repositories an installation can access.

        The responses are only served to a client authenticated with the
        installation's token, so each installation can list different
        repositories. Mock the token with `mock_installation_token`.

        The listing is split into pages, each requested once. As GitHub does,
        the first page is at the bare URL, a later page is at the ``page``
        query parameter, and each page but the last links to the next one
        with a ``Link`` header.

        Parameters
        ----------
        repositories
            Repository resources, such as from `make_repository`.
        installation_id
            ID of the installation.
        per_page
            Number of repositories on each page, or `None` to list them all
            on one page.
        """
        token = get_installation_token(installation_id)
        url = f"{GITHUB_API_URL}/installation/repositories"
        pages = _split_pages(repositories, per_page)
        for number, page in enumerate(pages, start=1):
            headers = {}
            if number < len(pages):
                headers["Link"] = f'<{url}?page={number + 1}>; rel="next"'
            self._add_response(
                method="GET",
                url=url,
                match_params={"page": str(number)} if number > 1 else None,
                match_headers={"authorization": f"token {token}"},
                headers=headers,
                json={
                    "total_count": len(repositories),
                    "repositories": page,
                },
            )

    def mock_installation_repositories_error(
        self,
        installation_id: int = GITHUB_INSTALLATION_ID,
        *,
        status_code: int,
        times: int = 1,
    ) -> None:
        """Mock requests for the repositories an installation can access
        that GitHub fails.

        Each of the next ``times`` requests for the first page of the
        listing, by a client authenticated with the installation's token,
        fails, and each must be made. Mock the listing afterwards with
        `mock_installation_repositories` to serve it to the request after
        those.

        Parameters
        ----------
        installation_id
            ID of the installation.
        status_code
            HTTP status code of GitHub's error response.
        times
            Number of requests that fail.
        """
        token = get_installation_token(installation_id)
        for _ in range(times):
            self._add_response(
                method="GET",
                url=f"{GITHUB_API_URL}/installation/repositories",
                match_headers={"authorization": f"token {token}"},
                status_code=status_code,
                json={"message": "GitHub error"},
            )

    def mock_repository(
        self,
        repository: dict[str, Any],
        *,
        held: HeldResponse | None = None,
    ) -> None:
        """Mock one request for a repository's resource.

        Mock the repository again to serve it to a later request.

        Parameters
        ----------
        repository
            The repository resource, such as from `make_repository`. It is
            served at the URL of its ``full_name``.
        held
            If set, the response is held until the test releases it, so that
            the test can act while Semaphore waits for GitHub.
        """
        url = f"{GITHUB_API_URL}/repos/{repository['full_name']}"
        if held is None:
            self._add_response(method="GET", url=url, json=repository)
            return

        async def respond(request: httpx.Request) -> httpx.Response:
            await held.hold()
            return httpx.Response(200, json=repository)

        self._add_callback(respond, method="GET", url=url)

    def mock_repository_error(
        self, *, status_code: int, repo: str = GITHUB_REPO
    ) -> None:
        """Mock one request for a repository's resource that GitHub fails.

        A status code of 404 is how GitHub reports a repository that does not
        exist or that the installation cannot see.

        Parameters
        ----------
        status_code
            HTTP status code of GitHub's error response.
        repo
            Full name (``owner/repo``) of the repository.
        """
        self._add_response(
            method="GET",
            url=f"{GITHUB_API_URL}/repos/{repo}",
            status_code=status_code,
            json={"message": "GitHub error"},
        )

    def mock_branch_head(
        self,
        sha: str,
        *,
        branch: str = "main",
        repo: str = GITHUB_REPO,
        held: HeldResponse | None = None,
    ) -> None:
        """Mock one request for the commit that a branch points to.

        Mock the branch again to serve a different commit to a later request.

        Parameters
        ----------
        sha
            Commit SHA that the branch points to.
        branch
            Name of the branch.
        repo
            Full name (``owner/repo``) of the repository.
        held
            If set, the response is held until the test releases it, so that
            the test can act while Semaphore waits for GitHub.
        """
        url = f"{GITHUB_API_URL}/repos/{repo}/git/ref/heads/{branch}"
        body = {
            "ref": f"refs/heads/{branch}",
            "url": url,
            "object": {
                "type": "commit",
                "sha": sha,
                "url": f"{GITHUB_API_URL}/repos/{repo}/git/commits/{sha}",
            },
        }
        if held is None:
            self._add_response(method="GET", url=url, json=body)
            return

        async def respond(request: httpx.Request) -> httpx.Response:
            await held.hold()
            return httpx.Response(200, json=body)

        self._add_callback(respond, method="GET", url=url)

    def mock_branch_head_error(
        self,
        *,
        status_code: int,
        branch: str = "main",
        repo: str = GITHUB_REPO,
    ) -> None:
        """Mock one request for the commit that a branch points to that
        GitHub fails.

        Parameters
        ----------
        status_code
            HTTP status code of GitHub's error response.
        branch
            Name of the branch.
        repo
            Full name (``owner/repo``) of the repository.
        """
        self._add_response(
            method="GET",
            url=f"{GITHUB_API_URL}/repos/{repo}/git/ref/heads/{branch}",
            status_code=status_code,
            json={"message": "GitHub error"},
        )

    def mock_directory(
        self,
        path: str,
        names: Iterable[str],
        *,
        repo: str = GITHUB_REPO,
        ref: str | None = None,
        optional: bool = False,
    ) -> None:
        """Mock one request for the listing of a directory.

        Parameters
        ----------
        path
            Path of the directory in the repository.
        names
            Names of the files in the directory.
        repo
            Full name (``owner/repo``) of the repository.
        ref
            Git ref that the directory must be listed at, through the ``ref``
            query parameter, or `None` if the request must not set a ref
            (listing the default branch).
        optional
            Whether the test passes even if the directory is not requested.
        """
        self._add_response(
            method="GET",
            url=f"{GITHUB_API_URL}/repos/{repo}/contents/{path}",
            match_params={"ref": ref} if ref is not None else None,
            json=[
                {"type": "file", "name": name, "path": f"{path}/{name}"}
                for name in names
            ],
            is_optional=optional,
        )

    def mock_file(
        self,
        path: str,
        text: str,
        *,
        repo: str = GITHUB_REPO,
        ref: str | None = None,
        optional: bool = False,
    ) -> None:
        """Mock one request for the raw contents of a file.

        Mock the same file again to serve different contents to a later
        request.

        Parameters
        ----------
        path
            Path of the file in the repository.
        text
            Contents of the file.
        repo
            Full name (``owner/repo``) of the repository.
        ref
            Git ref that the file must be requested at, through the ``ref``
            query parameter, or `None` if the request must not set a ref
            (reading the default branch).
        optional
            Whether the test passes even if the file is not requested.
        """
        self._add_response(
            method="GET",
            url=f"{GITHUB_API_URL}/repos/{repo}/contents/{path}",
            match_params={"ref": ref} if ref is not None else None,
            text=text,
            is_optional=optional,
        )

    def mock_contents_error(
        self,
        path: str,
        *,
        status_code: int,
        repo: str = GITHUB_REPO,
        ref: str | None = None,
        times: int = 1,
    ) -> None:
        """Mock requests for a file or directory that GitHub fails.

        A status code of 404 is how GitHub reports a file that does not exist
        at the requested ref.

        Each of the next ``times`` requests for the file or directory fails,
        and each must be made. Mock the file or directory afterwards with
        `mock_file` or `mock_directory` to serve it to the request after
        those, as when GitHub recovers.

        Parameters
        ----------
        path
            Path of the file or directory in the repository.
        status_code
            HTTP status code of GitHub's error response.
        repo
            Full name (``owner/repo``) of the repository.
        ref
            Git ref that the file or directory must be requested at, through
            the ``ref`` query parameter, or `None` if the request must not set
            a ref (reading the default branch).
        times
            Number of requests that fail.
        """
        for _ in range(times):
            self._add_response(
                method="GET",
                url=f"{GITHUB_API_URL}/repos/{repo}/contents/{path}",
                match_params={"ref": ref} if ref is not None else None,
                status_code=status_code,
                json={"message": "GitHub error"},
            )

    def mock_contents_timeout(
        self,
        path: str,
        *,
        repo: str = GITHUB_REPO,
        times: int = 1,
    ) -> None:
        """Mock requests for a file or directory that time out.

        Each of the next ``times`` requests for the file or directory, on the
        default branch, raises `httpx2.ReadTimeout`, and each must be made.
        Mock the file or directory afterwards to serve it to the request after
        those.

        Parameters
        ----------
        path
            Path of the file or directory in the repository.
        repo
            Full name (``owner/repo``) of the repository.
        times
            Number of requests that time out.
        """
        for _ in range(times):
            self._add_exception(
                httpx2.ReadTimeout("Timed out reading from GitHub"),
                method="GET",
                url=f"{GITHUB_API_URL}/repos/{repo}/contents/{path}",
            )

    def get_installations_requests(self) -> list[httpx.Request]:
        """Return the requests for the pages of the list of installations of
        the app.
        """
        path = "/app/installations"
        return [r for r in self.get_requests() if r.url.path == path]

    def get_token_requests(
        self, installation_id: int = GITHUB_INSTALLATION_ID
    ) -> list[httpx.Request]:
        """Return the requests to create access tokens for an installation.

        Each one is made for a new client authorized as the installation.
        """
        url = (
            f"{GITHUB_API_URL}/app/installations/{installation_id}"
            "/access_tokens"
        )
        return [r for r in self.get_requests() if str(r.url) == url]

    def get_repository_requests(
        self, repo: str = GITHUB_REPO
    ) -> list[httpx.Request]:
        """Return the requests for a repository's resource.

        Each one is made by the reload worker for one reload of the
        repository.
        """
        url = f"{GITHUB_API_URL}/repos/{repo}"
        return [r for r in self.get_requests() if str(r.url) == url]

    def get_requests(self) -> list[httpx.Request]:
        """Return the requests made to the GitHub API."""
        return list(self._requests)
