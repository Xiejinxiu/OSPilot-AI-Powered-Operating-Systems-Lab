#!/usr/bin/env bash
set -euo pipefail

SUBNET="${SANDBOX_SUBNET:-172.30.0.0/24}"

# Allow replies to host-initiated connections on published ttyd/code-server
# ports.  The blanket INPUT drop below must not discard these replies, while
# new connections initiated by student containers to host services stay
# blocked.
while iptables -D INPUT -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null; do :; done
while iptables -D INPUT -s "$SUBNET" -j DROP 2>/dev/null; do :; done
yj_line="$(iptables -L INPUT --line-numbers -n 2>/dev/null | awk '/YJ-FIREWALL-INPUT/ {print $1; exit}')"
if [ -n "${yj_line:-}" ]; then
  iptables -I INPUT $((yj_line + 1)) -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  iptables -I INPUT $((yj_line + 2)) -s "$SUBNET" -j DROP
else
  iptables -I INPUT 1 -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
  iptables -I INPUT 2 -s "$SUBNET" -j DROP
fi

# Allow responses to host->container published-port connections (established),
# and drop all other forwarding initiated by sandbox containers.
if ! iptables -C FORWARD -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null; then
  iptables -I FORWARD 1 -s "$SUBNET" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
fi
if ! iptables -C FORWARD -s "$SUBNET" -j DROP 2>/dev/null; then
  iptables -I FORWARD 2 -s "$SUBNET" -j DROP
fi

echo "ospilot sandbox firewall rules applied for $SUBNET"
