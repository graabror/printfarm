"""Looking for new versions on the net (update channels).

Off by default: the app contacts nothing outside the house until an administrator chooses a channel under
Settings › Update. With a channel on, the app reads the list of published releases once a day and when the
administrator asks, and shows the newest one that is newer than what runs:

- ``stable``: finished versions only
- ``beta``: also release candidates and betas (a tag with ``-``, or marked pre-release)

The request carries the app's version in ``User-Agent`` and nothing else about the installation. Nothing is
installed from here. "Download" fetches the update file for this setup and architecture into the update store,
where ``app/updates.py`` checks the signature exactly as for an uploaded file, and the administrator approves
the installation as before. The list is the GitHub Releases format: ``tag_name``, ``draft``, ``prerelease``,
``html_url`` and ``assets`` with ``name``, ``size`` and ``browser_download_url``.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from app import updates
from app.i18n import Msg

DEFAULT_FEED = "https://api.github.com/repos/graabror/printfarm/releases?per_page=30"
CHANNELS = ("off", "stable", "beta")
MAX_LIST = 2 << 20
TAG = re.compile(r"^v?(\d+\.\d+\.\d+)(?:-([A-Za-z0-9.]+))?$")
# GitHub replaces "~" and "+" in a file name with ".", so the name is matched by its start and its end only.
ASSET = re.compile(r"^printfarm-update-[A-Za-z0-9._+~-]+\.tar$")


class FeedError(Exception):
    def __init__(self, msg: Msg) -> None:
        super().__init__(msg.key)
        self.msg = msg


def tag_version(tag: str) -> Optional[str]:
    """``v1.0.0-rc.2`` → ``1.0.0~rc.2`` (the form the app compares, like apt), or None for another kind of tag."""
    m = TAG.match(tag or "")
    if m is None:
        return None
    return m.group(1) + (f"~{m.group(2)}" if m.group(2) else "")


def pick(releases: Any, channel: str, here: Dict[str, str], secure: bool = True) -> Optional[Dict[str, Any]]:
    """The newest release in the channel that is newer than what runs, with the update file for this machine."""
    best: Optional[Dict[str, Any]] = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        version = tag_version(str(r.get("tag_name") or ""))
        if version is None:
            continue
        if channel != "beta" and (r.get("prerelease") or "~" in version):
            continue
        if updates.version_cmp(version, here["version"]) <= 0:
            continue
        if best is not None and updates.version_cmp(version, best["version"]) <= 0:
            continue
        page = str(r.get("html_url") or "")
        best = {"version": version, "tag": str(r["tag_name"]), "page": page if _allowed(page, secure) else "",
                "asset": _asset(r.get("assets"), here, secure)}
    return best


def _allowed(url: str, secure: bool) -> bool:
    scheme = urlsplit(url).scheme
    return scheme == "https" or (not secure and scheme == "http")


def _asset(assets: Any, here: Dict[str, str], secure: bool) -> Optional[Dict[str, Any]]:
    end = f"-{here['kind']}-{here['arch']}.tar"
    for a in assets if isinstance(assets, list) else []:
        if not isinstance(a, dict):
            continue
        name, url, size = str(a.get("name") or ""), str(a.get("browser_download_url") or ""), a.get("size")
        if ASSET.match(name) and name.endswith(end) and _allowed(url, secure) \
                and isinstance(size, int) and 0 < size <= updates.MAX_BUNDLE:
            return {"name": name, "url": url, "size": size}
    return None


class Feed:
    """The list of releases and the download. ``transport`` is replaced in tests; ``url`` by
    ``PRINTFARM_UPDATE_FEED`` for a mirror of the releases inside the house."""

    def __init__(self, url: Optional[str] = None, transport: Any = None) -> None:
        self.url = (url or os.environ.get("PRINTFARM_UPDATE_FEED", "").strip() or DEFAULT_FEED)
        self.transport = transport

    @property
    def secure(self) -> bool:
        """Only https, unless the administrator has pointed the app at a plain http mirror of their own."""
        return urlsplit(self.url).scheme != "http"

    def _client(self, timeout: float) -> httpx.Client:
        return httpx.Client(timeout=timeout, follow_redirects=True, transport=self.transport,
                            headers={"User-Agent": f"printfarm/{updates.installed()['version']}",
                                     "Accept": "application/vnd.github+json"})

    def check(self, channel: str, here: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
        """The newer version in the channel, or None when this is the newest. Raises FeedError."""
        if not _allowed(self.url, False):
            raise FeedError(Msg("update.feed.err.net"))
        try:
            with self._client(15.0) as c, c.stream("GET", self.url) as r:
                if r.status_code != 200:
                    raise FeedError(Msg("update.feed.err.answer", status=r.status_code))
                raw = b""
                for chunk in r.iter_bytes():
                    raw += chunk
                    if len(raw) > MAX_LIST:
                        raise FeedError(Msg("update.feed.err.format"))
            data = json.loads(raw.decode("utf-8"))
        except httpx.HTTPError as exc:
            raise FeedError(Msg("update.feed.err.net")) from exc
        except ValueError as exc:
            raise FeedError(Msg("update.feed.err.format")) from exc
        if not isinstance(data, list):
            raise FeedError(Msg("update.feed.err.format"))
        return pick(data, channel, here or updates.installed(), self.secure)

    def download(self, asset: Dict[str, Any], dest: Path) -> Path:
        """Fetch the update file to ``dest``. It is not trusted yet: the caller passes it to the update store,
        which checks the signature. Never more bytes than the list said."""
        url, size = str(asset.get("url") or ""), int(asset.get("size") or 0)
        if not _allowed(url, self.secure) or not 0 < size <= updates.MAX_BUNDLE:
            raise FeedError(Msg("update.feed.err.format"))
        try:
            with self._client(60.0) as c, c.stream("GET", url) as r:
                if r.status_code != 200:
                    raise FeedError(Msg("update.feed.err.answer", status=r.status_code))
                if not _allowed(str(r.url), self.secure):
                    raise FeedError(Msg("update.feed.err.format"))
                got = 0
                with open(dest, "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        got += len(chunk)
                        if got > size:
                            raise FeedError(Msg("update.feed.err.size"))
                        f.write(chunk)
        except httpx.HTTPError as exc:
            raise FeedError(Msg("update.feed.err.net")) from exc
        if got != size:
            raise FeedError(Msg("update.feed.err.size"))
        return dest


def load_state(raw: Optional[str]) -> Dict[str, Any]:
    """What the last check found, as stored in the settings table."""
    try:
        d = json.loads(raw or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def channels() -> List[str]:
    return list(CHANNELS)
