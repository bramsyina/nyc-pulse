#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 server for NYC Pulse.
# Safe to run again: every step checks what's already done.
#
# Run as root (or with sudo), with YOUR public SSH key (the .pub file, never
# the private one) as the argument:
#
#   sudo bash server-setup.sh "ssh-ed25519 AAAA... bram@pc"
#
# What it does:
#   1. time zone UTC, security updates, swap
#   2. a "deploy" user that logs in with your SSH key and may use sudo
#   3. firewall (ufw): SSH open, ports 80/443 only for Cloudflare
#   4. fail2ban: blocks addresses that keep guessing SSH logins
#   5. automatic security updates (unattended-upgrades)
#   6. Docker from Docker's own repository
#   7. SSH: key-only, no root login. Only AFTER you confirmed, in a second
#      window, that you can log in as "deploy" with your key, so you can't
#      lock yourself out.
set -euo pipefail

DEPLOY_USER="deploy"
APP_DIR="/srv/nyc-pulse"
SSH_CONFIG="/etc/ssh/sshd_config.d/10-nyc-pulse.conf"
PUBLIC_KEY="${1:-}"

say() { echo; echo "==> $*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || fail "run as root: sudo bash $0 \"<your public SSH key>\""
# shellcheck source=/dev/null
. /etc/os-release
[[ "$ID" == "ubuntu" && "$VERSION_ID" == "24.04" ]] || fail "this script is written for Ubuntu 24.04 (found $PRETTY_NAME)"
[[ -n "$PUBLIC_KEY" ]] || fail "give your public SSH key as the argument (the contents of id_ed25519.pub)"

# Check it really is a public key before we rely on it for logging in.
key_file="$(mktemp)"
echo "$PUBLIC_KEY" > "$key_file"
ssh-keygen -l -f "$key_file" > /dev/null 2>&1 || fail "that doesn't look like a valid public SSH key"
[[ "$PUBLIC_KEY" != *"PRIVATE KEY"* ]] || fail "that is a PRIVATE key. Never paste it anywhere; use the .pub file"
rm -f "$key_file"

export DEBIAN_FRONTEND=noninteractive

# ---------------------------------------------------------------------------
say "1. Time zone, updates, swap"
timedatectl set-timezone Etc/UTC  # the app works in UTC; logs should too
apt-get update -q
apt-get upgrade -y -q
apt-get install -y -q ca-certificates curl git ufw fail2ban python3-systemd unattended-upgrades

# 2 GB swap: a safety net so a Docker build can't run the server out of memory.
if ! grep -q /swapfile <<< "$(swapon --show)"; then
  if [[ ! -f /swapfile ]]; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile > /dev/null
  fi
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo "vm.swappiness=10" > /etc/sysctl.d/99-nyc-pulse.conf  # use swap only when really needed
sysctl -q -p /etc/sysctl.d/99-nyc-pulse.conf

# ---------------------------------------------------------------------------
say "2. User '$DEPLOY_USER' with your SSH key"
if ! id "$DEPLOY_USER" > /dev/null 2>&1; then
  adduser --disabled-password --gecos "" "$DEPLOY_USER"
fi
usermod -aG sudo "$DEPLOY_USER"
ssh_dir="/home/$DEPLOY_USER/.ssh"
install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$ssh_dir"
touch "$ssh_dir/authorized_keys"
grep -qxF "$PUBLIC_KEY" "$ssh_dir/authorized_keys" || echo "$PUBLIC_KEY" >> "$ssh_dir/authorized_keys"
chmod 600 "$ssh_dir/authorized_keys"
chown "$DEPLOY_USER:$DEPLOY_USER" "$ssh_dir/authorized_keys"

# sudo asks for this user's password. SSH never does (keys only), so the
# password is only a second lock for admin commands.
if [[ "$(passwd -S "$DEPLOY_USER" | awk '{print $2}')" =~ ^(L|NP)$ ]]; then
  if [[ -t 0 ]]; then
    echo "Choose a password for '$DEPLOY_USER' (used for sudo only, never for SSH):"
    passwd "$DEPLOY_USER"
  else
    echo "    (no terminal: set it later with: sudo passwd $DEPLOY_USER)"
  fi
fi

install -d -m 755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_DIR"

# ---------------------------------------------------------------------------
say "3. Firewall: SSH open, 80/443 only from Cloudflare"
cf_ranges="$(curl -fsS https://www.cloudflare.com/ips-v4; echo; curl -fsS https://www.cloudflare.com/ips-v6)"
cf_ranges="$(echo "$cf_ranges" | grep -E '^[0-9a-f.:]+/[0-9]+$' || true)"
[[ "$(echo "$cf_ranges" | wc -l)" -ge 15 ]] || fail "couldn't download Cloudflare's IP list; firewall not changed"

ufw default deny incoming > /dev/null
ufw default allow outgoing > /dev/null
ufw limit OpenSSH comment "ssh, max 6 tries per 30 s" > /dev/null  # SSH stays open: we need it
for range in $cf_ranges; do
  ufw allow proto tcp from "$range" to any port 80,443 comment cloudflare > /dev/null
done
# Remove ranges Cloudflare no longer uses (when running this again later).
for old in $(ufw status | awk '/# cloudflare/ {for (i = 1; i <= NF; i++) if ($i == "ALLOW") print $(i + 1)}' | sort -u); do
  if ! grep -qxF "$old" <<< "$cf_ranges"; then
    ufw delete allow proto tcp from "$old" to any port 80,443 > /dev/null
    echo "    removed old range $old"
  fi
done
ufw --force enable > /dev/null
ufw status | head -n 8

# ---------------------------------------------------------------------------
say "4. fail2ban for SSH"
cat > /etc/fail2ban/jail.d/nyc-pulse.local <<'CONF'
# 5 failed SSH logins within 10 minutes = blocked for 1 hour.
[sshd]
enabled = true
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h
CONF
systemctl enable --now fail2ban > /dev/null
systemctl restart fail2ban

# ---------------------------------------------------------------------------
say "5. Automatic security updates"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
CONF
cat > /etc/apt/apt.conf.d/52nyc-pulse-upgrades <<'CONF'
// Restart when an update needs it (a new kernel), at 09:00 UTC = 4-5 AM in
// New York, when the fewest people look. Docker restarts our containers.
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "09:00";
CONF
systemctl enable --now unattended-upgrades > /dev/null

# ---------------------------------------------------------------------------
say "6. Docker (from Docker's official repository)"
if ! command -v docker > /dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
# Keep container logs small by default (docker-compose.prod.yml does too).
if [[ ! -f /etc/docker/daemon.json ]]; then
  echo '{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }' > /etc/docker/daemon.json
  systemctl restart docker
fi
systemctl enable --now docker > /dev/null
# Members of the docker group can control Docker (effectively root): only deploy.
usermod -aG docker "$DEPLOY_USER"
docker --version

# ---------------------------------------------------------------------------
say "7. SSH: keys only, no root login"
if [[ -f "$SSH_CONFIG" ]]; then
  echo "    already done earlier"
else
  ip_address="$(hostname -I | awk '{print $1}')"
  echo "Before passwords are switched off, make sure your key works:"
  echo "  1. Keep THIS window open."
  echo "  2. Open a NEW terminal on your PC and run:  ssh $DEPLOY_USER@$ip_address"
  echo "  3. If you get a prompt without typing a password, it works."
  answer=""
  if [[ -t 0 ]]; then
    read -r -p "Did logging in as '$DEPLOY_USER' with your key work? Type yes: " answer
  fi
  if [[ "$answer" != "yes" ]]; then
    echo "    Not changed. Passwords still work. Fix the key, then run this script again."
  else
    cat > "$SSH_CONFIG" <<'CONF'
# NYC Pulse: SSH with keys only. This file is read before the others in
# sshd_config.d (and before 50-cloud-init.conf), so these values win.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
MaxAuthTries 3
CONF
    if sshd -t; then
      systemctl reload-or-restart ssh
      echo "    SSH now accepts keys only. Root can't log in over SSH."
    else
      rm -f "$SSH_CONFIG"
      fail "the SSH config test failed, so nothing was changed"
    fi
  fi
fi

say "Done."
echo "Next: log in as $DEPLOY_USER and follow docs/DEPLOY.md, step 4 (first deploy)."
