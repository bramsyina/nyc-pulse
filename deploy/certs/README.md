# Certificates (never committed)

On the server this folder holds the Cloudflare Origin CA certificate that
Caddy uses for HTTPS between Cloudflare and our server:

- `origin.pem`: the certificate
- `origin.key`: its private key (keep it secret: `chmod 600`)

docs/DEPLOY.md, step 2, explains how to make them in the Cloudflare dashboard.
Everything in this folder except this README is ignored by git.
