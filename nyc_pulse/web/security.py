"""Protection for a public website: security headers, rate limits, safe errors.

- Security headers tell the browser what this site may do. The most important
  one, the Content-Security-Policy (CSP), only allows scripts, styles and fonts
  from our own site. If someone ever slipped HTML into a page (through an MTA
  alert text, say), the browser would refuse to run it.
- Rate limits stop one visitor from hammering the site or the API.
- Error pages never show a stack trace or internal details; those go to the
  server log only.
"""

import logging
import secrets

from flask import Flask, g, jsonify, render_template, request
from werkzeug.exceptions import BadRequest, HTTPException

from nyc_pulse.web.client_ip import client_ip, trusted_proxies_from_env
from nyc_pulse.web.rate_limit import RateLimiter

API_REQUESTS_PER_MINUTE = 60
PAGE_REQUESTS_PER_MINUTE = 120  # pages and /health; static files aren't counted

log = logging.getLogger("nyc_pulse.web")

SECURITY_HEADERS = {
    # Only talk to us over HTTPS for the next two years (browsers ignore this on plain HTTP).
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    # Don't guess file types: a .txt is never run as a script.
    "X-Content-Type-Options": "nosniff",
    # Other sites only learn that a visitor came from nycpulse.dev, not from which page.
    "Referrer-Policy": "strict-origin-when-cross-origin",
    # No other site may show us in a frame (protects against click-jacking).
    "X-Frame-Options": "DENY",
    # We use none of these browser features, so we switch them off (the map page
    # may ask for a location: see add_security_headers).
    "Permissions-Policy": "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
    "magnetometer=(), microphone=(), payment=(), usb=()",
    # Keep our pages in their own browser process group, and our files to ourselves.
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

MESSAGES = {
    400: "Bad request",
    404: "Not found",
    405: "Method not allowed",
    413: "Request too large",
    429: "Too many requests. Please slow down.",
    500: "Something went wrong on our side.",
}


def csp_nonce() -> str:
    """A random value, new for every request, that marks our own <style> blocks
    as allowed. An injected <style> can't know it."""
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


# The map's base layer (streets, water, parks, buildings) comes from OpenFreeMap.
MAP_TILE_HOST = "https://tiles.openfreemap.org"


def content_security_policy(nonce: str | None, map_page: bool = False) -> str:
    """The policy for one response. Every page gets the strict one; the map
    page may also fetch map tiles from OpenFreeMap and start MapLibre's
    worker (a background script that cuts up the tiles), from our own site."""
    style = "style-src 'self'" + (f" 'nonce-{nonce}'" if nonce else "")
    connect = "connect-src 'self'" + (f" {MAP_TILE_HOST}" if map_page else "")
    rules = [
        "default-src 'none'",  # nothing is allowed unless listed below
        "script-src 'self'",
        style,
        "img-src 'self'",
        "font-src 'self'",
        connect,
        "manifest-src 'self'",  # the app manifest, for installing NYC Pulse on a phone
    ]
    if map_page:
        # MapLibre's worker, and our service worker (registered from the map page).
        rules.append("worker-src 'self'")
    rules += ["form-action 'self'", "base-uri 'none'", "frame-ancestors 'none'"]
    return "; ".join(rules)


def use_map_policy() -> None:
    """Called by the map page: its response gets the map's CSP."""
    g.map_page = True


def is_map_worker(path: str) -> bool:
    """MapLibre's worker script. A worker follows the CSP sent with its own
    file, not the page's, and this one fetches the tiles, so it needs the
    map policy too."""
    return path.startswith("/static/vendor/maplibre-gl-") and path.endswith("/maplibre-gl-worker.mjs")


def wants_json() -> bool:
    return request.path.startswith("/api/") or request.path == "/health"


def error_response(code: int, message: str | None = None):
    message = message or MESSAGES.get(code, MESSAGES[500])
    if wants_json():
        return jsonify(error=message), code
    return render_template("error.html", code=code, message=message), code


def install_security(app: Flask) -> None:
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024  # we accept no uploads
    trusted_proxies = trusted_proxies_from_env()
    limiters = {
        "api": RateLimiter(API_REQUESTS_PER_MINUTE),
        "pages": RateLimiter(PAGE_REQUESTS_PER_MINUTE),
    }
    app.config["RATE_LIMITERS"] = limiters  # tests swap in small limits
    app.jinja_env.globals["csp_nonce"] = csp_nonce

    @app.before_request
    def rate_limit():
        # Static files and map tiles are fixed files, cached at Cloudflare: not counted.
        if request.endpoint in ("static", "city_api.tile"):
            return None
        visitor = client_ip(request.remote_addr, request.headers, trusted_proxies)
        limiter = app.config["RATE_LIMITERS"]["api" if request.path.startswith("/api/") else "pages"]
        retry_after = limiter.hit(visitor)
        if retry_after is None:
            return None
        response, code = error_response(429)
        response = app.make_response((response, code))
        response.headers["Retry-After"] = str(retry_after)
        return response

    @app.after_request
    def add_security_headers(response):
        response.headers.update(SECURITY_HEADERS)
        map_policy = g.get("map_page", False) or is_map_worker(request.path)
        if g.get("map_page", False):
            # Only the map page may ask for your location, and only after you tap "Nearby".
            response.headers["Permissions-Policy"] = SECURITY_HEADERS["Permissions-Policy"].replace("geolocation=()", "geolocation=(self)")
        response.headers["Content-Security-Policy"] = content_security_policy(g.get("csp_nonce"), map_policy)
        return response

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        code = error.code or 500
        # Our own 400s explain what was wrong (e.g. "hours must be 1 to 168");
        # for everything else a fixed message, so nothing internal leaks out.
        message = error.description if code == 400 and getattr(error, "ours", False) else None
        return error_response(code, message)

    @app.errorhandler(Exception)
    def unexpected_error(error: Exception):
        log.exception("unhandled error on %s", request.path)  # details go to the log only
        return error_response(500)


def bad_request(message: str):
    """A 400 error whose message is safe to show (it's ours, not the system's)."""
    error = BadRequest(description=message)
    error.ours = True
    return error
