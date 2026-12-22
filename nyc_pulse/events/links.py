"""Which links from event data we show. Event text and links come from outside,
so a link is only used when it's https and goes to a site on this short list.
Anything else: the event is still listed, just without a "More info" button."""

from urllib.parse import urlsplit, urlunsplit

# The official sites the city's event pages really live on (and their subdomains).
ALLOWED_SITES = ("nycgovparks.org", "nyc.gov")


def safe_link(url) -> str | None:
    if not isinstance(url, str) or len(url) > 400 or not url.isascii() or any(c <= " " or c in "\\\"'<>`" for c in url):
        return None
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.username is not None or port is not None:
        return None
    if not any(host == site or host.endswith("." + site) for site in ALLOWED_SITES):
        return None
    # NYC Parks still writes http:// in its data; the same pages are served over https.
    return urlunsplit(("https", host, parts.path, parts.query, ""))
