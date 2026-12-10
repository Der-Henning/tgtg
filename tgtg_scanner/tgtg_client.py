"""Too Good To Go client for the scanner.

Thin subclass of the upstream ``tgtg`` package with scanner-specific behavior:
browser PIN login (Docker), paginated favorites, and session compatibility fixes.
"""

from __future__ import annotations

import builtins
import contextlib
import logging
import re
from collections.abc import Iterator
from urllib.parse import urlsplit

import tgtg
from requests import Response
from tgtg import BASE_URL
from tgtg import TgtgClient as _UpstreamTgtgClient

from tgtg_scanner.pin_prompt import prompt_via_browser

log = logging.getLogger("tgtg")

_DATADOME_RE = re.compile(r"datadome=([^;]+)", re.IGNORECASE)
_USER_AGENT_TEMPLATE = "TGTG/{version} Dalvik/2.1.0 (Linux; U; Android 17; Pixel 8 Pro Build/CP2A.260705.006)"
API_ITEM_ENDPOINT = "item/v9/"


def normalize_cookie(value: str | None) -> str | None:
    """Map config Datadome (raw token or Cookie header) to upstream cookie."""
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    if "=" in value.rstrip("="):
        return value
    return f"datadome={value}"


def extract_datadome(client: _UpstreamTgtgClient) -> str:
    """Datadome token for config.ini / token files (legacy field name)."""
    values = [c.value for c in client.session.cookies if c.name == "datadome" and c.value]
    if values:
        return values[-1]
    if client.cookie:
        match = _DATADOME_RE.search(client.cookie)
        if match:
            return match.group(1)
        if "=" not in client.cookie:
            return client.cookie
    return ""


def resolve_user_agent(user_agent: str | None = None, apk_version: str | None = None) -> str | None:
    """Optional UA override for config. None lets upstream pick APK version + UA."""
    if user_agent:
        return user_agent
    if apk_version:
        # Minimal override when only APK version is configured
        return _USER_AGENT_TEMPLATE.format(version=apk_version)
    return None


@contextlib.contextmanager
def _patched_input(value: str) -> Iterator[None]:
    original = builtins.input
    builtins.input = lambda *_args, **_kwargs: value  # type: ignore[assignment]
    try:
        yield
    finally:
        builtins.input = original


class TgtgClient(_UpstreamTgtgClient):
    """Upstream client with browser login and scanner compatibility fixes."""

    def __init__(
        self,
        *args,
        pin_port: int = 0,
        max_polling_tries: int | None = None,
        polling_wait_time: int | None = None,
        **kwargs,
    ) -> None:
        self.pin_port = pin_port
        if max_polling_tries is not None:
            tgtg.MAX_POLLING_TRIES = max_polling_tries
        if polling_wait_time is not None:
            tgtg.POLLING_WAIT_TIME = polling_wait_time
        if kwargs.get("url") and kwargs["url"] != BASE_URL:
            log.warning("Using custom tgtg base url: %s", kwargs["url"])
        super().__init__(*args, **kwargs)
        version_match = re.match(r"TGTG/(\S+)", self.user_agent)
        if version_match:
            self.version = version_match.group(1)
        # An explicit Cookie header overrides requests' cookie jar, including
        # replacement cookies fetched by upstream after a 403 response.
        cookie = normalize_cookie(self.cookie)
        if cookie:
            match = _DATADOME_RE.search(cookie)
            if match:
                self.session.cookies.set("datadome", match.group(1), domain=urlsplit(self.base_url).hostname or "", path="/")

    @property
    def _headers(self) -> dict:
        headers = super()._headers
        headers.pop("Cookie", None)
        return headers

    def _get_user_agent(self) -> str:
        # Keep upstream's app-version discovery, but avoid its rejected legacy
        # Android 9/10/12 device profiles (upstream issue #396).
        super()._get_user_agent()
        return _USER_AGENT_TEMPLATE.format(version=self.version)

    def _get_url(self, path: str) -> str:
        """Upgrade upstream tgtg 0.19.0's rejected ``item/v8/`` endpoint to ``item/v9/``.

        @intent Ensure ``get_items()`` and ``get_item()`` hit ``item/v9/`` while keeping Python 3.10 support.
        @tradeoff Avoids bumping ``tgtg`` to ``>=0.20.0`` (which requires Python >=3.11) while
            ``tgtg==0.19.0`` still sends ``item/v8/`` (which returns HTTP 403 DataDome captcha).
        @invariant Rewrites only exact ``"item/v8/"``; becomes a no-op once upstream adopts ``item/v9/``+.
        @side-effect None (pure URL normalization).
        """
        if path == "item/v8/":
            path = API_ITEM_ENDPOINT
        return super()._get_url(path)

    def _post(self, url: str, **kwargs) -> Response:
        response = super()._post(url, **kwargs)
        # A host-only config cookie and a server-issued Domain cookie can both
        # match the API host. Keep only the cookie issued by the latest response.
        for cookie in response.cookies:
            if cookie.name == "datadome":
                for stored in list(self.session.cookies):
                    if stored.name == "datadome" and (stored.domain, stored.path) != (cookie.domain, cookie.path):
                        self.session.cookies.clear(stored.domain, stored.path, stored.name)
        return response

    def login(self) -> None:
        try:
            super().login()
        except TypeError as err:
            from tgtg_scanner.errors import TgtgConfigurationError

            raise TgtgConfigurationError(str(err)) from err

    def start_polling(self, polling_id: str) -> None:
        """Use browser PIN form, then defer to upstream (PIN auth or email-link poll)."""
        pin = prompt_via_browser(email=self.email, port=self.pin_port) or ""
        with _patched_input(pin):
            super().start_polling(polling_id)

    def get_favorites(self, **kwargs) -> list[dict]:
        """Fetch all account favorites via paginated ``get_items(favorites_only=True)``.

        @intent Return the complete favorites list for scanning, Telegram/Discord commands, and bulk actions.
        @tradeoff Uses ``item/v9/`` via ``get_items(favorites_only=True)`` instead of upstream
            ``super().get_favorites()`` (``discover/v1/bucket``), because the bucket carousel endpoint
            omits out-of-sales-window favorites and ignores ``paging``.
        @invariant Always enforces ``favorites_only=True``, a positive integer ``page_size``, and
            1-indexed pagination starting at page 1; stops when a page returns fewer than ``page_size`` items.
        @side-effect Performs authenticated POST requests (and login/token refresh if needed) via ``self.get_items``.
        """
        items: list[dict] = []
        # item/v9/ uses 1-indexed pages (unlike discover/v1/bucket's 0-indexed paging).
        page = 1
        page_size = kwargs.pop("page_size", 100)
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
            raise ValueError(f"page_size must be a positive integer, got {page_size!r}")
        kwargs.pop("page", None)
        kwargs.pop("favorites_only", None)
        while True:
            batch = self.get_items(favorites_only=True, page=page, page_size=page_size, **kwargs)
            items.extend(batch)
            if len(batch) < page_size:
                break
            page += 1
        return items

    def get_credentials(self) -> dict:
        """Credentials in the shape the scanner CLI / config persistence expect."""
        self.login()
        return {
            "email": self.email,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "datadome_cookie": extract_datadome(self),
        }
