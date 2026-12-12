#!/bin/bash
# Météo locale METAR (port 5001) et API des services (port 5003).
# Usage : curl -fsSL .../install_meteo_services.sh | sudo bash -s <version>
set -e
[ "$(id -u)" -eq 0 ] || { echo "Lancer avec sudo."; exit 1; }
REF="${1:-main}"
BASE="https://raw.githubusercontent.com/F4JCF/STATION-SDR/$REF/raspberry"
for f in meteo_local.py station_api.py; do
    curl -fsSL -o "/usr/local/bin/$f" "$BASE/$f"
    chmod 755 "/usr/local/bin/$f"
done
for u in meteo-local.service station-api.service; do
    curl -fsSL -o "/etc/systemd/system/$u" "$BASE/$u"
done
systemctl daemon-reload
systemctl enable meteo-local.service station-api.service >/dev/null 2>&1
systemctl restart meteo-local.service station-api.service
for _ in $(seq 1 15); do
    if curl -s --max-time 20 http://localhost:5001/api/meteo | grep -q station && \
       curl -s http://localhost:5003/api/services/status | grep -q running; then
        echo "OK : météo (5001) et services (5003)."; exit 0
    fi
    sleep 2
done
echo "Attention : la météo ou l'API des services ne répond pas encore."
journalctl -u meteo-local -u station-api -n 10 --no-pager
