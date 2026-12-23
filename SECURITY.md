# Security

NYC Pulse is a public website with a public JSON API. It has no user
accounts, stores no personal data and only shows public transit data. Still,
it runs as a real public service on its own server, so it's protected like
one. This page explains how, in plain language, and how to report a problem.

## Reporting a problem

If you find a security issue, please report it privately through GitHub:
**Security tab → "Report a vulnerability"** on this repository. Please don't
open a public issue for it. You'll get an answer within a few days. Thank you!

## The layers, from the internet inwards

```
visitor ──> Cloudflare ──> firewall ──> Caddy ──> website ──> database
                                                  fetcher ──> MTA feeds
```

### 1. Cloudflare in front

- Visitors only ever connect to Cloudflare, which hides the server's real
  address and absorbs floods of traffic (DDoS protection).
- The connection is encrypted twice: visitor to Cloudflare, and Cloudflare to
  our server, in **Full (strict)** mode, where Cloudflare checks our server's
  certificate (a Cloudflare Origin CA certificate).

### 2. The server

- **Firewall (ufw):** everything is closed except SSH, and ports 80/443 are
  open **only to Cloudflare's IP ranges**. Nobody can reach the website while
  going around Cloudflare.
- **SSH:** login with a key only; passwords and root login are switched off.
  The setup script only switches passwords off after you've confirmed your key
  works, so you can't lock yourself out.
- **fail2ban** blocks addresses that keep guessing SSH logins.
- **Automatic security updates** for Ubuntu, with a reboot at night when a
  new kernel needs one.
- Everything runs in Docker containers as a separate `deploy` user.

### 3. The containers

- **Caddy** is the only program listening to the outside. It handles HTTPS,
  redirects HTTP to HTTPS, limits request size, drops slow connections and
  hides which software we run.
- The **website** only listens on the server itself (127.0.0.1); the
  **fetcher** and **PostgreSQL** have no open ports at all.
- The app containers have a **read-only file system**, run as an ordinary
  user (not root), and have every special Linux privilege removed
  (`cap_drop: ALL`, `no-new-privileges`). Someone who broke in couldn't change
  the code or easily take over the machine.
- Memory limits and log size limits keep one container from exhausting the
  server.
- The monthly **city tiles job** is the only container that may write to
  `city-tiles/`; the website and Caddy see that folder read-only, and Caddy
  serves nothing from it but tiles (`/tiles/<version>/<z>/<x>/<y>.pbf`; any
  other path is a 404). It has no open ports, its own memory limit and the
  lowest CPU priority. Its downloads (NYC Open Data, OpenStreetMap) are only
  parsed as JSON, and a new set goes live only after it passes its checks.

### 4. The website itself

- **Security headers on every response:**
  - `Content-Security-Policy`: the browser only runs scripts, styles and fonts
    from our own site. The pages contain no inline scripts or styles at all
    (one chart `<style>` block is allowed by a random value that changes with
    every request), so even if someone slipped HTML into a page, for example
    through the text of an MTA alert, it wouldn't run.
  - `Strict-Transport-Security`: browsers only use HTTPS for this site.
  - `X-Frame-Options` and `frame-ancestors`: no other site can show ours in a
    frame (protects against click-jacking).
  - `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`,
    `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`.
- **All text is escaped** before it goes into a page (Jinja's autoescaping);
  MTA alert texts are escaped first and only then get our line badges.
- **Rate limits:** 60 API requests and 120 page requests per minute per
  visitor; above that the answer is `429 Too Many Requests`.
- **Knowing who the visitor is, safely:** behind Cloudflare every request
  seems to come from Cloudflare. Cloudflare tells us the real visitor in the
  `CF-Connecting-IP` header, but anybody can send that header. We only believe
  it when the request really came from one of Cloudflare's published IP
  ranges, through our own Caddy. Otherwise someone could dodge the rate limit
  by inventing a new address for every request.
- **Input checks:** every id and query parameter is checked against what's
  allowed (known lines and stations, whole numbers in a range, short lengths).
  The site only accepts GET requests and no uploads.
- **Errors say little:** a short message like `{"error": "Not found"}` or a
  simple error page. Stack traces and internal details only go to the server
  log.
- **/health** tells an uptime monitor whether the database answers and how
  old the newest data is, and nothing more (no versions, no error texts).
- **No secrets in the code:** passwords and keys live in a `.env` file on the
  server that's never committed. Before every commit we check that no key,
  token or password is staged.
- The SQL is built by SQLAlchemy with parameters, never by pasting text
  together, so SQL injection isn't possible.
- **Text from outside** (event titles, places, links) is treated as unsafe. It
  only enters the page as plain text, never as HTML. A link is shown only when
  it's https and on an official city domain (`nyc_pulse/events/links.py`).
- **Location:** only the map page may ask for it, only after a tap on "Nearby",
  and it never leaves the browser.
- **Logs** pass through a filter that hides every key and password from `.env`.

### 5. GitHub and the code

- **CI on every push:** tests on SQLite and PostgreSQL, and a full test of the
  production setup (deploy, HTTPS, headers, redirects, which ports are open,
  backup and restore).
- **CodeQL** scans the code and the CI workflows for security bugs.
- **pip-audit** checks every Python package against public vulnerability
  databases; **Dependabot** opens pull requests when a package, a GitHub
  Action or a Docker image has an update.
- **Pinned GitHub Actions:** every action is pinned to an exact commit, so a
  hijacked tag can't slip other code into our CI. The CI token can only read.

### 6. Backups

A nightly PostgreSQL backup is kept for 7 days on the server, and the restore
procedure is tested in CI on every push. Before changing the server, we take
an OVH snapshot of the whole disk.

## Known and accepted risks

- **Two protobuf advisories** (`GHSA-8qvm-5x2c-j2w7`, `GHSA-7gcm-g887-7qv7`):
  the `nyct-gtfs` library pins protobuf 4.25.3. The first advisory only
  affects protobuf's pure-Python parser; we use the compiled `upb` parser (a
  test checks this). The second is in `json_format.ParseDict`, which we never
  call. We also only parse feeds from the MTA, over HTTPS. pip-audit ignores
  only the advisories in this list; anything new fails CI. We'll drop this as soon as
  `nyct-gtfs` allows a newer protobuf.
- **One Pillow advisory** (`GHSA-rr9w-vmjp-9cg9`, December 2026, listed a second time by
  GitHub as `GHSA-fmhg-jj2c-g77v`, so it shows up as two moderate alerts): dividing with
  Pillow's `ImageMath` can crash the program on a specially made image. Every
  version is affected and there's no fix yet. We only use Pillow to open NOAA's
  radar images and never use `ImageMath` (a test checks this). We'll drop the
  exception as soon as a fixed Pillow is out.
- **Rate limits are kept in memory** of a single website process. That's
  exact for one server; with several servers they'd need a shared store such
  as Redis.
- **No login, no forms that change data:** there's nothing to steal from an
  account and nothing to forge, so there's no CSRF protection, because no
  request changes anything.
