#!/usr/bin/env python3
"""Météo locale de la station (port 5001) : GET /api/meteo
METAR de LFMD (Cannes-Mandelieu) et LFMN (Nice), le plus récent des deux,
lu sur aviationweather.gov et mis en cache 5 minutes."""
import json, time, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 5001
STATIONS = ["LFMD", "LFMN"]
URL = "https://aviationweather.gov/api/data/metar?ids={}&format=json&hours=3"
CACHE = {"t": 0, "data": None}


def _num(v):
    try:
        return round(float(str(v).rstrip("+")), 1)
    except (TypeError, ValueError):
        return None


def fetch():
    if CACHE["data"] and time.time() - CACHE["t"] < 300:
        return CACHE["data"]
    req = urllib.request.Request(URL.format(",".join(STATIONS)), headers={"User-Agent": "F4JCF-SDR-STATION"})
    with urllib.request.urlopen(req, timeout=15) as r:
        obs = json.load(r)
    if not obs:
        raise RuntimeError("aucun METAR reçu")
    m = max(obs, key=lambda o: o.get("obsTime") or 0)
    t = m.get("obsTime")
    data = {
        "station": m.get("icaoId"),
        "nom": m.get("name"),
        "temperature_c": _num(m.get("temp")),
        "point_rosee_c": _num(m.get("dewp")),
        "vent_direction_deg": m.get("wdir"),
        "vent_vitesse_kt": _num(m.get("wspd")),
        "vent_rafales_kt": _num(m.get("wgst")),
        "visibilite_sm": m.get("visib"),
        "pression_qnh_hpa": _num(m.get("altim")),
        "heure_obs": datetime.fromtimestamp(t, timezone.utc).astimezone().strftime("%d/%m %H:%M") if t else None,
        "nuages": [{"cover": c.get("cover"), "base": c.get("base")} for c in (m.get("clouds") or [])],
        "metar_brut": m.get("rawOb", ""),
        "source": "METAR aviationweather.gov",
    }
    CACHE.update(t=time.time(), data=data)
    return data


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/api/meteo":
            self.send_error(404)
            return
        try:
            body, code = json.dumps(fetch(), ensure_ascii=False).encode(), 200
        except Exception as exc:
            body, code = json.dumps({"erreur": str(exc)}).encode(), 502
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
