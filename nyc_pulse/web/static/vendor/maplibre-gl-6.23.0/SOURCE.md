# MapLibre GL JS 6.23.0

Self-hosted copy of the map library, so the site loads no code from other servers.

- From: https://registry.npmjs.org/maplibre-gl/-/maplibre-gl-6.23.0.tgz (`package/dist/` and `package/LICENSE.txt`)
- npm integrity (sha512 of the .tgz): `/kOeMwJjW2AcxMjN6N2ygvE2XtsesllucSF+SdWKwX6s4eqVKYWCvin4auSTckbzcUuJ4EqJjv/194duoxFtLw==`
- License: BSD 3-Clause, see LICENSE.txt
- Files are unchanged. The source maps (`*.map`, 8 MB) are left out; browser
  developer tools may mention they're missing, which is harmless.

To update: download the new .tgz from npm, check its `dist.integrity`, copy the
same four files into a new `maplibre-gl-<version>` folder and change the
version in `templates/map.html` and `static/map/app.js`.
