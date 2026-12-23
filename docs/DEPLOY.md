# Deploying NYC Pulse

A step-by-step runbook for putting NYC Pulse online at **nycpulse.dev**, on an
OVHcloud VPS (Ubuntu 24.04, 2 vCPU, 4 GB RAM) behind Cloudflare.

```
visitor ──HTTPS──> Cloudflare ──HTTPS (Origin certificate)──> Caddy :443 ──> website :8000 (127.0.0.1)
                                                                              fetcher ──> PostgreSQL
                                                               MTA feeds <────┘
```

Commands in `powershell` blocks run on **your PC**. Commands in `bash` blocks
run **on the server** over SSH.

Before you start you need:

- the server's IPv4 address (OVH Control Panel → your VPS → Home), and the
  `ubuntu` user's login from OVH's e-mail
- an SSH key on your PC (step 0)
- access to the Cloudflare dashboard for nycpulse.dev

---

## 0. An SSH key on your PC (once)

Check whether you already have one:

```powershell
Get-Content $HOME\.ssh\id_ed25519.pub
```

If that says the file doesn't exist, make one (press Enter for the default
location, and choose a passphrase):

```powershell
ssh-keygen -t ed25519
```

The `.pub` file is your **public** key: safe to share and to paste on the
server. The file without `.pub` is your **private** key: it never leaves your PC.

## 1. Take an OVH snapshot first

Before changing anything on the server, take a snapshot, so you can go back
to a clean server if anything goes wrong:

OVH Control Panel → Bare Metal Cloud → Virtual private servers → your VPS →
**Home** → "Snapshot" → **Take a snapshot**.

(A snapshot is a copy of the whole disk. OVH keeps one at a time and may
charge a small monthly fee for it.) Take a new one before every big change,
for example before running `server-setup.sh` again.

## 2. Cloudflare: DNS, SSL and the Origin certificate

All in the Cloudflare dashboard → nycpulse.dev.

**DNS → Records**

| Type | Name | Content | Proxy status |
| --- | --- | --- | --- |
| A | `@` (nycpulse.dev) | the server's IPv4 address | Proxied (orange cloud) |
| CNAME | `www` | `nycpulse.dev` | Proxied (orange cloud) |

Proxied means visitors only ever see Cloudflare's addresses, never the server's.
(You can add an AAAA record with the server's IPv6 address later; the firewall
already allows Cloudflare's IPv6 ranges.)

**SSL/TLS → Overview**

- Encryption mode: **Full (strict)**. Cloudflare then talks HTTPS to our server
  and checks its certificate. Never use "Flexible": that sends traffic between
  Cloudflare and the server unencrypted.

**SSL/TLS → Origin Server → Create Certificate**

1. "Generate private key and CSR with Cloudflare", key type **RSA (2048)**.
2. Hostnames: `nycpulse.dev` and `*.nycpulse.dev` (the default).
3. Validity: 15 years. Click **Create**.
4. Copy the **Origin Certificate** into a file `origin.pem` and the **Private
   key** into `origin.key`, both in a folder on your PC, for example
   `$HOME\nyc-pulse-certs`. Save them as plain text (Notepad works).
   Cloudflare shows the private key **only once**.
5. Never commit these files and never paste the key anywhere else. (Git
   ignores `*.pem` and `*.key` in this project as a safety net.)

**SSL/TLS → Edge Certificates**

- Always Use HTTPS: **On**
- Minimum TLS Version: **TLS 1.2**
- TLS 1.3: **On**
- Automatic HTTPS Rewrites: **On**
- HTTP Strict Transport Security (HSTS): leave **off** here. The app already
  sends the HSTS header itself. (The whole `.dev` domain is HSTS-preloaded in
  browsers anyway.)

**Switch off features that inject scripts into our pages.** Our
Content-Security-Policy blocks scripts we didn't write, so these would break
or just be blocked:

- Speed → Optimization → Content Optimization → **Rocket Loader: Off**
  (New zones start with it off, and the dashboard may not show it at all.
  To check from outside: `curl -s https://nycpulse.dev/ | Select-String rocket-loader`
  must print nothing.)
- Scrape Shield (Security → Settings): **Email Address Obfuscation: Off**
- Web Analytics: don't use "automatic setup" (it injects a script)

**Let Cloudflare cache the map data (Week 3).** Cloudflare doesn't cache JSON
by default. The map's endpoints send their own `Cache-Control` (track and
stations for an hour, trains for 10 seconds), so one Cache Rule lets
Cloudflare answer most map requests without reaching the server:

- Caching → Cache Rules → Create rule, name "map data"
- When: URI Path starts with `/api/map/`
- Then: **Eligible for cache**; Edge TTL: **Use cache-control header if
  present** (bypass cache if not); Browser TTL: **Respect origin**
- To check: `curl.exe -sI https://nycpulse.dev/api/map/lines` twice; the
  second answer shows `cf-cache-status: HIT`.

**Week 4: widen that rule to the bike and weather data.** They send their own
`Cache-Control` too (bike stations an hour, bike status 30 seconds, weather a
minute):

- Caching → Cache Rules → edit "map data"
- When: URI Path starts with `/api/map/` **Or** URI Path starts with
  `/api/bikes/` **Or** URI Path starts with `/api/weather/`
  (use **Or**, not And: "+ Or" adds a line)
- Then: unchanged
- To check: `curl.exe -sI https://nycpulse.dev/api/bikes/status` twice; the
  second answer shows `cf-cache-status: HIT`. The same for `/api/weather/now`.

**Week 5: add the events to that same rule.** `/api/events` says it may be kept
for 5 minutes:

- Caching → Cache Rules → edit "map data"
- When: keep the three lines and add **Or** URI Path **equals** `/api/events`
- Then: unchanged
- To check: `curl.exe -sI https://nycpulse.dev/api/events` twice; the second
  answer shows `cf-cache-status: HIT`.

Events need no key and no server setting. After the deploy the fetcher makes the
first list within about a minute; until then `/api/events` answers 503 and the
map says it's still loading.

**Buses and corridors need nothing new here.** All their data for the map lives under
`/api/map/`, so the "map data" rule already covers it. The pages under `/corridors` aren't cached.

**Week 4.5: let Cloudflare keep the city tiles.** The buildings and trees are
files under `/tiles/<version>/`. A version never changes once it's built (a new
build gets a new version), so Cloudflare and browsers may keep them for a year:

- Caching → Cache Rules → Create rule, name "city tiles"
- When: URI Path starts with `/tiles/`
- Then: **Eligible for cache**; Edge TTL: **Use cache-control header if
  present** (bypass cache if not); Browser TTL: **Respect origin**
- To check: open the map at street level, then ask for one tile twice. The
  second answer shows `cf-cache-status: HIT`:

  ```powershell
  $v = (Invoke-RestMethod https://nycpulse.dev/api/map/city).version
  curl.exe -sI "https://nycpulse.dev/tiles/$v/15/9649/12315.pbf"
  ```

**Let our own `Cache-Control` reach browsers.** By default Cloudflare's
*Browser Cache TTL* rewrites the `Cache-Control: no-cache` our server sends
for `.js`, `.css` and image files into `max-age=14400`, so a browser could
keep an old `app.js` for 4 hours after a deploy (found in week 4: new page,
old script, no bikes):

- Caching → Configuration → **Browser Cache TTL: Respect Existing Headers**
- To check: `curl.exe -sI https://nycpulse.dev/static/map/app.js` shows
  `cache-control: no-cache`, and `curl.exe -sI https://nycpulse.dev/sw.js`
  too. (Browsers still keep the files, but ask our server with the ETag
  whether they changed: a quick 304 answer.)

`/sw.js` (the service worker) and `/offline` send `Cache-Control: no-cache`:
that's what lets a new deploy reach installed apps on their next open. Leave
them out of any Cache Rule.

**Also recommended**

- DNS → Settings → **DNSSEC: Enable** (protects the DNS answers from being forged).
- Security → Bots: leave **Bot Fight Mode off** for now: it can block uptime
  monitors and people using the API.

## 3. Server setup (once)

Log in as the `ubuntu` user OVH gave you (it may ask you to change its
password on the first login):

```powershell
ssh ubuntu@<server-ip>
```

Download the setup script and **read it** before running it (it's the same
file as `scripts/server-setup.sh` in the repository):

```bash
curl -fsSLO https://raw.githubusercontent.com/bramsyina/nyc-pulse/main/scripts/server-setup.sh
less server-setup.sh
```

Run it with your public key. Copy the full line from step 0 (it starts with
`ssh-ed25519`) between the quotes:

```bash
sudo bash server-setup.sh "ssh-ed25519 AAAA... you@pc"
```

It will:

1. set the clock to UTC, install updates and a 2 GB swap file
2. create the user **deploy** with your key, and ask you to choose a password
   for it (used only for `sudo`, never for logging in)
3. turn on the firewall: SSH open, ports 80 and 443 **only from Cloudflare**
4. turn on fail2ban, automatic security updates and Docker
5. ask you to test your key. **Keep that window open**, open a **new**
   PowerShell window and run:

   ```powershell
   ssh deploy@<server-ip>
   ```

   If that logs you in without asking for a password, go back to the first
   window and type `yes`. Only then does it switch off password and root
   logins. If it didn't work, type anything else: nothing is switched off, fix
   the key and run the script again.

The script is safe to run again; it skips what's already done.

From now on, log in as **deploy**:

```powershell
ssh deploy@<server-ip>
```

## 4. First deploy

On the server, as deploy:

```bash
git clone https://github.com/bramsyina/nyc-pulse.git /srv/nyc-pulse
cd /srv/nyc-pulse
cp .env.production.example .env
chmod 600 .env
openssl rand -hex 32        # copy this: it becomes the database password
nano .env                   # paste it after POSTGRES_PASSWORD=, save with Ctrl+O, Enter, Ctrl+X
```

Copy the certificate from your PC (run this on your **PC**):

```powershell
scp $HOME\nyc-pulse-certs\origin.pem $HOME\nyc-pulse-certs\origin.key deploy@<server-ip>:/srv/nyc-pulse/deploy/certs/
```

Back on the server, lock the private key down. Caddy runs as root inside its
container but without any special privileges, so the key must belong to root:

```bash
sudo chown root:root deploy/certs/origin.key
sudo chmod 600 deploy/certs/origin.key
chmod 644 deploy/certs/origin.pem
```

Deploy:

```bash
scripts/deploy.sh
```

The first run takes a few minutes (it builds the image and downloads
PostgreSQL and Caddy). It ends with a health check like
`{"status":"ok","database":"ok","last_fetch_seconds_ago":12}`. Right after the
first start it may say `"stale"` for a minute, until the fetcher has stored its
first feeds.

Check from your PC: open <https://nycpulse.dev>. Then:

```powershell
curl.exe -sI https://nycpulse.dev
```

You should see `HTTP/1.1 200` (or `HTTP/2 200`) with `content-security-policy`
and `strict-transport-security` among the headers.

**Set up an uptime monitor** (for example UptimeRobot or Better Stack, both free)
that checks `https://nycpulse.dev/health` every 5 minutes and e-mails you when
it doesn't answer 200.

## 5. Updating to a new version

Push to `main` on GitHub, wait until CI is green, then on the server:

```bash
cd /srv/nyc-pulse && scripts/deploy.sh
```

It pulls the code, builds the new image while the old one keeps running, runs
the database migrations and restarts. The restart takes a few seconds; Caddy
holds requests in the meantime, so visitors see a slow page, not an error.

People who installed NYC Pulse on their phone get the new version the next
time they open it: the service worker's name for its cache is a fingerprint of
all the static files, so any change to them makes the browser fetch the new
worker, which clears the old files.

**Memory.** The fetcher's limit is `mem_limit: 768m` in
`docker-compose.prod.yml`. Measured in week 4: about 80 MB after start, a
peak of about 130 MB while it decodes a radar file and under 2 MB more for the
Citi Bike feeds, so there's plenty of room. Check after a deploy with
`docker stats --no-stream`.

**Live buses (once).** They need a free key from MTA (<https://bustime.mta.info/wiki/Developers/Index>). The key goes into
`.env` on the server and nowhere else. Type it there yourself; don't put it in a command, because commands are remembered:

```bash
ssh deploy@<server-ip>
cd /srv/nyc-pulse
nano .env                   # add a line MTA_BUS_API_KEY= with your key behind it. Save: Ctrl+O, Enter. Close: Ctrl+X
chmod 600 .env
grep -c '^MTA_BUS_API_KEY=.' .env     # must print 1 (it counts the line, it doesn't show the key)
scripts/deploy.sh
```

A minute after the deploy the fetcher has read the bus timetable (six files, about 55 MB in all) and the first buses drive.
`docker compose logs --tail 20 fetcher` then ends its lines with `buses` and a number. Without a key everything else works
and the map simply has no live buses.

## 6. The city tiles (buildings and trees)

The map's own buildings and trees are files in `/srv/nyc-pulse/city-tiles/`,
served by Caddy. A job in our own Docker image builds them:

```bash
cd /srv/nyc-pulse && scripts/build-tiles.sh
```

Run it once by hand after the first deploy that has it; until then the map
shows OpenFreeMap's plain buildings. After that `scripts/deploy.sh` has put it
in the deploy user's `crontab`: on the 2nd of every month at 06:15 UTC (night
in New York). The log is `logs/build-tiles.log`.

It's made so it can't hurt the live site:

- **Low priority.** `nice 19` and a small CPU share: it only gets what the
  website, fetcher and database leave over, and never more than one core.
- **Its own memory limit** of 1.4 GB (`mem_limit` in
  `docker-compose.prod.yml`). If it ever needs more, only the job is stopped.
- **Disk check first.** With less than 3 GB free it stops before downloading.
- **A new folder every time.** It builds into `<version>.partial`, checks the
  result (tile count, every zoom level, Midtown's towers are there) and only
  then switches. If anything fails, the map keeps the tiles it had.
- The version before the live one stays, older ones are deleted.

Measured for the whole city, with the same 1.4 GB limit (every build writes its own
numbers on the `done:` line of the log):

| What | On the server (first build) | On a Windows PC |
| --- | --- | --- |
| Time | 26 minutes | 22 minutes |
| Peak memory | 916 MB | 934 MB |
| The site meanwhile | 0.13 s per request on average, 0.39 s at most | |

Each build downloads about 200 MB. The result is the same on both:

| What | Size |
| --- | --- |
| All tiles | 2,020 tiles, 57 MB (61 MB on disk): 1.2 million buildings, 1.46 million trees |
| Largest tile | z10 348 KB, z11 335 KB, z12 282 KB, z13 148 KB, z14 134 KB, z15 63 KB |

**Going back to the previous version** takes a second (the map picks it up
within 5 minutes):

```bash
scripts/build-tiles.sh --list
scripts/build-tiles.sh --use 20270102-061500
```

If a build fails with a permission error, `city-tiles/` belongs to root
(Docker made it before `deploy.sh` could): `sudo chown -R deploy: city-tiles`.

The park woods come from `nyc_pulse/city/data/park_canopy.bin` (202 KB, in the
repository). The 667 MB laser scan behind it is never downloaded on the server;
`scripts/build_park_canopy.py` made the file once on a PC, and it doesn't need
to run again.

## 7. Backups

`scripts/deploy.sh` sets up a nightly backup at 03:30 UTC (it adds a line to
the deploy user's `crontab`). Backups go to `/srv/nyc-pulse/backups/` and are
kept for 7 days. The log is `backups/backup.log`.

Make one by hand (for example before a risky change):

```bash
cd /srv/nyc-pulse && scripts/backup.sh
```

Copy the newest one to your PC now and then, because backups on the server
are gone if the server is (run on your **PC**):

```powershell
scp "deploy@<server-ip>:/srv/nyc-pulse/backups/nyc_pulse-*.dump" $HOME\nyc-pulse-backups\
```

**Restore** a backup (this replaces all current data):

```bash
cd /srv/nyc-pulse
ls -lt backups/                                   # pick one
scripts/restore.sh backups/nyc_pulse-20270104-033000.dump
```

It asks you to type `restore`, stops the website and fetcher, restores in one
transaction (all or nothing), runs migrations and starts everything again.
CI tests this backup-and-restore round trip on every push.

## 8. When something breaks

First look at what's running and at the logs:

```bash
cd /srv/nyc-pulse
docker compose ps                      # every service should be "running" or "healthy"
docker compose logs --tail 50 web      # or fetcher, caddy, postgres
curl -s http://127.0.0.1:8000/health
```

| What you see | Likely cause | What to do |
| --- | --- | --- |
| Cloudflare error **521** (web server is down) | Caddy isn't running, or the firewall blocks Cloudflare | `docker compose ps caddy`, `docker compose logs caddy`, `sudo ufw status` |
| Cloudflare error **525 / 526** (SSL) | Certificate missing, wrong or unreadable, or the SSL mode isn't Full (strict) | Check `deploy/certs/` (step 4), `docker compose logs caddy` |
| Cloudflare error **502** | The website container is down | `docker compose logs web`, then `docker compose up -d web` |
| The board says "NO DATA" or `/health` says `stale` | The fetcher stopped, or the MTA feeds are down | `docker compose logs --tail 100 fetcher`. MTA outages fix themselves; the fetcher retries every minute |
| `/health` says `"database": "unreachable"` | PostgreSQL is down | `docker compose logs postgres`, `docker compose up -d postgres` |
| Server slow or out of disk | Logs, old images or backups filled the disk | `df -h`, `docker system df`, `docker image prune -f` |
| No buses, or "BUS DATA ... NOT LIVE" on the map | MTA's bus feed is down or refuses our key | `docker compose logs --tail 100 fetcher`: "answered 403" means the key isn't accepted (check `.env`, then `docker compose up -d fetcher`). Anything else fixes itself: the fetcher waits longer after every failure, an hour at most |
| Plain white buildings instead of our colored ones | No city tiles, or the last build failed before there were any | `scripts/build-tiles.sh --list`, `tail -40 logs/build-tiles.log` (step 6) |
| A deploy broke the site | A bad commit | See "Rolling back" below |
| You can't log in over SSH | Key problem, or fail2ban blocked your IP | OVH Control Panel → your VPS → **KVM** console (works without SSH), or wait an hour for the ban to expire |

**Rolling back a bad deploy.** The clean way: undo the commit on GitHub
(`git revert`), push, and deploy again. In a hurry, on the server:

```bash
cd /srv/nyc-pulse
git log --oneline -5                    # find the last good commit
git reset --hard <good-commit>
SKIP_GIT_PULL=1 scripts/deploy.sh
```

Careful: the next normal `scripts/deploy.sh` pulls `main` again, bad commit
included. So fix `main` on GitHub (revert the commit) before you deploy
normally again. If the bad version also changed the
database, restore last night's backup (step 7). As a last resort, restore the
OVH snapshot (step 1); that resets the whole server.

**Restarting everything** (also what happens after a reboot, automatically):

```bash
docker compose up -d
```

## 9. Settings in `.env`

See `.env.production.example` for every setting with an explanation. After
changing `.env`, apply it with:

```bash
docker compose up -d
```

## 10. Every now and then

- **Cloudflare IP ranges** rarely change, but if they do: run
  `scripts/update-cloudflare-ips.sh` on your PC (Git Bash), commit, deploy,
  and run `sudo bash scripts/server-setup.sh "<your key>"` on the server again
  to update the firewall.
- **Ubuntu security updates** install themselves; the server reboots at
  09:00 UTC when a kernel update needs it, and Docker starts everything again.
- **Docker itself** comes from Docker's repository and isn't auto-updated:
  run `sudo apt update && sudo apt upgrade` once a month.
- **Dependabot** opens pull requests on GitHub for outdated packages: merge
  them when CI is green, then deploy.
