#!/usr/bin/env python3
"""État et redémarrage des services de la station (port 5003).
  GET  /api/services/status         -> {clé: {label, unit, running, enabled}}
  POST /api/services/<clé>/restart  (clés de la liste ci-dessous uniquement)"""
import json, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 5003
SERVICES = {
    "readsb": ("ADS-B (readsb)", "readsb"),
    "lighttpd": ("Carte ADS-B (tar1090)", "lighttpd"),
    "direwolf": ("APRS VHF (Direwolf)", "direwolf"),
    "aprs-api": ("API APRS", "aprs-api"),
    "ais-catcher": ("AIS (AIS-catcher)", "ais-catcher"),
    "svxlink": ("SvxLink", "svxlink"),
    "svxlink-api": ("API SvxLink", "svxlink-api"),
    "sdr-switch": ("Bascule de la clé SDR", "sdr-switch"),
    "station-monitor": ("Surveillance", "station-monitor"),
    "meteor-api": ("Satellites Meteor", "meteor-api"),
    "meteo-local": ("Météo locale (METAR)", "meteo-local"),
    "winlink": ("Winlink (Pat)", "pat@f4jcf"),
    "docker": ("Docker (OpenWebRX, radiosondes)", "docker"),
}


def _is(state, unit):
    return subprocess.run(["systemctl", state, "--quiet", unit]).returncode == 0


def status():
    out = {}
    for key, (label, unit) in SERVICES.items():
        exists = subprocess.run(["systemctl", "cat", unit], capture_output=True).returncode == 0
        if exists:
            out[key] = {"label": label, "unit": unit, "running": _is("is-active", unit), "enabled": _is("is-enabled", unit)}
    return out


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/services/status":
            self._send(200, status())
        else:
            self._send(404, {"erreur": "inconnu"})

    def do_POST(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "services"] and parts[3] == "restart" and parts[2] in SERVICES:
            unit = SERVICES[parts[2]][1]
            r = subprocess.run(["systemctl", "restart", unit], capture_output=True, text=True)
            self._send(200 if r.returncode == 0 else 500, {"service": parts[2], "ok": r.returncode == 0, "detail": r.stderr.strip()})
        else:
            self._send(404, {"erreur": "service inconnu"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
