"""Downloading from free public services, politely.

Every request has a timeout and our User-Agent (which names the site and its
code, so the provider can see who we are). When we got a file before, we send
its ETag / Last-Modified back: if nothing changed, the server answers "304 Not
Modified" with no body, which saves them (and us) the download.
"""

from dataclasses import dataclass
from datetime import datetime

import requests
from sqlalchemy.orm import Session

from nyc_pulse.config import USER_AGENT
from nyc_pulse.db import SourceData

TIMEOUT_SECONDS = 20


@dataclass
class Download:
    changed: bool  # False: the server said "304 Not Modified"
    content: bytes = b""


def source(session: Session, name: str) -> SourceData:
    """The stored state of one outside source, created on first use."""
    state = session.get(SourceData, name)
    if state is None:
        state = SourceData(name=name)
        session.add(state)
    return state


def get_if_changed(url: str, state: SourceData, now: datetime, accept: str = "application/json") -> Download:
    """GET url, but only download it if it changed since `state` last saw it.
    Raises on network errors and error answers; the caller's job logs those."""
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    if state.etag:
        headers["If-None-Match"] = state.etag
    if state.last_modified:
        headers["If-Modified-Since"] = state.last_modified
    response = requests.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
    if response.status_code == 304:
        state.fetched_at = now
        return Download(changed=False)
    response.raise_for_status()
    state.etag = response.headers.get("ETag")
    state.last_modified = response.headers.get("Last-Modified")
    state.fetched_at = now
    return Download(changed=True, content=response.content)
