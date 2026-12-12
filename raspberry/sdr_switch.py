#!/usr/bin/env python3
"""
Bascule de l'unique clé SDR entre les modules (F4JCF-SDR-STATION)

Une seule clé RTL-SDR ne peut servir qu'un programme à la fois. Ce petit
service arrête les programmes des autres modules puis démarre celui du
module demandé, pour que la clé passe proprement de l'un à l'autre.

Endpoints :
  GET  /api/sdr/mode          -> mode actuel + services détectés par mode
  POST /api/sdr/mode/<mode>   -> bascule la clé vers ce mode
                                 (adsb, ais, aprs, openwebrx)

Le dernier mode choisi est mémorisé et réappliqué au démarrage du Pi, ce
qui évite que plusieurs programmes se disputent la clé au boot.

Doit tourner en root (il pilote systemctl). Port : SDR_SWITCH_PORT (5006).
"""

import glob
import collections
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Bibliothèque standard uniquement : ce service tourne en root, et Flask
# n'est souvent installé que pour l'utilisateur courant (pip --user).

PORT = int(os.environ.get("SDR_SWITCH_PORT", "5006"))
STATE_DIR = "/var/lib/sdr-switch"
STATE_FILE = os.path.join(STATE_DIR, "mode")
DEFAULT_MODE = "adsb"

# Noms de services possibles pour chaque module ; seuls ceux qui existent
# réellement sur le Pi sont utilisés.
CANDIDATES = {
    "adsb": ["readsb", "dump1090-fa", "dump1090"],
    "ais": ["ais-catcher", "aiscatcher", "AIS-catcher", "rtl-ais", "rtl_ais"],
    "aprs": ["direwolf"],
    # OpenWebRX tourne dans un conteneur Docker sur ce Pi.
    "openwebrx": ["openwebrx", "docker:openwebrx"],
    # Décodage des balises de détresse 406 MHz (écoute seule).
    "beacon": ["beacon406"],
    # Capteurs 433 MHz et APRS via l'ISS (145,825 MHz).
    "433": ["rtl433"],
    "iss": ["direwolf-iss"],
    # Veille 121,5 MHz : sirène des balises de détresse (radioralliement).
    "elt121": ["elt121"],
    # Radiomessagerie POCSAG (DAPNET 439,9875 MHz par défaut).
    "pocsag": ["pocsag"],
    # Radiosondes météo (radiosonde_auto_rx en conteneur Docker).
    "radiosonde": ["docker:radiosonde_auto_rx"],
    # Images des satellites météo Meteor-M (pendant leurs passages seulement).
    "meteor": ["meteor-rx"],
    # Écoute à distance d'une fréquence (son en direct dans le navigateur).
    "ecoute": ["listen"],
}

LABELS = {"adsb": "ADS-B", "ais": "AIS", "aprs": "APRS", "openwebrx": "OpenWebRX", "beacon": "Balise 406",
          "433": "Capteurs 433", "iss": "APRS ISS", "elt121": "Balise 121,5", "pocsag": "POCSAG", "radiosonde": "Radiosondes", "meteor": "Images satellites", "ecoute": "Écoute", "off": "Arrêtée"}
# "off" : aucun module ne tient la clé (tout est arrêté) ; le partage
# automatique est suspendu jusqu'à ce qu'on redonne la clé à un module.
OFF = "off"
# Modules de veille de sécurité : une fois la clé donnée par l'opérateur,
# le partage automatique (rotation / planning) ne la reprend jamais ; elle
# y reste jusqu'à une nouvelle bascule manuelle.
STICKY_MODES = {"elt121", "meteor", "ecoute"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sdr-switch")
_lock = threading.Lock()


def _systemctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=60)


def _docker(*args, timeout=120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 1, "", str(exc))


def _unit_exists(name: str) -> bool:
    if name.startswith("docker:"):
        return _docker("inspect", name[7:]).returncode == 0
    res = _systemctl("list-unit-files", f"{name}.service", "--no-legend")
    return res.returncode == 0 and f"{name}.service" in res.stdout


def _detect_units() -> dict:
    return {mode: [n for n in names if _unit_exists(n)] for mode, names in CANDIDATES.items()}


UNITS = _detect_units()


def _read_mode() -> str:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            mode = f.read().strip()
        if mode in CANDIDATES or mode == OFF:
            return mode
    except OSError:
        pass
    return DEFAULT_MODE


LAST_MODE_FILE = os.path.join(STATE_DIR, "last_mode")


def _read_last_mode():
    try:
        with open(LAST_MODE_FILE, "r", encoding="utf-8") as f:
            mode = f.read().strip()
        return mode if mode in CANDIDATES else None
    except OSError:
        return None


def _write_mode(mode: str) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    if mode != OFF:
        with open(LAST_MODE_FILE, "w", encoding="utf-8") as f:
            f.write(mode)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(mode)


def _is_active(unit: str) -> bool:
    if unit.startswith("docker:"):
        res = _docker("inspect", "-f", "{{.State.Running}}", unit[7:])
        return res.stdout.strip() == "true"
    return _systemctl("is-active", f"{unit}.service").stdout.strip() == "active"


def _stop(unit: str) -> None:
    if unit.startswith("docker:"):
        _docker("stop", "-t", "5", unit[7:])
    else:
        _systemctl("stop", f"{unit}.service")


def _start(unit: str) -> bool:
    if unit.startswith("docker:"):
        # « start » si le conteneur est arrêté (bien plus rapide que « restart »
        # qui attend d'abord son arrêt), « restart » s'il tourne déjà.
        if _is_active(unit):
            return _docker("restart", "-t", "5", unit[7:]).returncode == 0
        return _docker("start", unit[7:]).returncode == 0
    return _systemctl("restart", f"{unit}.service").returncode == 0


def switch_to(mode: str) -> dict:
    with _lock:
        stopped = []
        for other, units in UNITS.items():
            if other == mode:
                continue
            for unit in units:
                if _is_active(unit):
                    _stop(unit)
                    stopped.append(unit)
        if stopped:
            # Laisse le temps au pilote USB de libérer la clé.
            time.sleep(2)

        started, failed = [], []
        for unit in UNITS.get(mode, []):
            (started if _start(unit) else failed).append(unit)

        _write_mode(mode)
        log.info("Mode %s : arrêtés=%s démarrés=%s échecs=%s", mode, stopped, started, failed)
        return {
            "mode": mode,
            "label": LABELS.get(mode, mode),
            "stopped": stopped,
            "started": started,
            "failed": failed,
            "ok": (bool(started) and not failed) or (mode == OFF),
        }


# ------------------------------------------------------------- Planning --
#
# Trois façons de choisir le module qui détient la clé :
#   "manual"   : la clé reste où on l'a mise (défaut)
#   "rotation" : cycle [[mode, minutes], ...] répété en boucle
#   "planning" : créneaux horaires [{"start": "HH:MM", "mode": ...}, ...]
# Une bascule manuelle (ouverture d'une page dans l'appli) suspend le
# planning pendant `hold_minutes`, puis il reprend tout seul.

SCHEDULE_FILE = os.path.join(STATE_DIR, "schedule.json")
DEFAULT_SCHEDULE = {
    "type": "manual",
    "rotation": [["adsb", 20], ["ais", 10], ["aprs", 10]],
    "planning": [{"start": "07:00", "mode": "aprs"}, {"start": "22:00", "mode": "adsb"}],
    "hold_minutes": 15,
}
_sched_state = {"hold_until": 0.0, "rotation_index": 0, "rotation_started": 0.0, "next_change": None}


def _read_schedule() -> dict:
    sched = json.loads(json.dumps(DEFAULT_SCHEDULE))
    try:
        with open(SCHEDULE_FILE, "r", encoding="utf-8") as f:
            sched.update(json.load(f))
    except (OSError, ValueError):
        pass
    return sched


def _validate_schedule(data: dict) -> dict:
    sched = _read_schedule()
    if data.get("type") in ("manual", "rotation", "planning"):
        sched["type"] = data["type"]
    if isinstance(data.get("rotation"), list):
        rot = []
        for item in data["rotation"]:
            try:
                mode, minutes = item[0], int(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if mode in CANDIDATES and 1 <= minutes <= 24 * 60:
                rot.append([mode, minutes])
        if rot:
            sched["rotation"] = rot
    if isinstance(data.get("planning"), list):
        plan = []
        for item in data["planning"]:
            try:
                hh, mm = (int(x) for x in str(item.get("start", "")).split(":"))
            except (ValueError, AttributeError):
                continue
            if 0 <= hh < 24 and 0 <= mm < 60 and item.get("mode") in CANDIDATES:
                plan.append({"start": f"{hh:02d}:{mm:02d}", "mode": item["mode"]})
        if plan:
            sched["planning"] = sorted(plan, key=lambda x: x["start"])
    try:
        sched["hold_minutes"] = max(0, min(240, int(data.get("hold_minutes", sched["hold_minutes"]))))
    except (TypeError, ValueError):
        pass
    return sched


def _write_schedule(sched: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(SCHEDULE_FILE, "w", encoding="utf-8") as f:
        json.dump(sched, f, ensure_ascii=False, indent=2)
    _sched_state.update(rotation_index=0, rotation_started=time.time(), hold_until=0.0)


def _planning_mode(plan: list, now: float):
    """Mode du créneau en cours et heure du prochain changement."""
    lt = time.localtime(now)
    minutes_now = lt.tm_hour * 60 + lt.tm_min
    slots = [(int(p["start"][:2]) * 60 + int(p["start"][3:]), p["mode"]) for p in plan]
    if not slots:
        return None, None
    current = slots[-1][1]
    for start, mode in slots:
        if start <= minutes_now:
            current = mode
    nxt = next((st for st, _m in slots if st > minutes_now), slots[0][0] + 24 * 60)
    midnight = now - (minutes_now * 60 + lt.tm_sec)
    return current, midnight + nxt * 60


def _scheduler_loop() -> None:
    while True:
        try:
            sched = _read_schedule()
            now = time.time()
            wanted = None
            if sched["type"] == "rotation" and sched["rotation"]:
                rot = sched["rotation"]
                idx = _sched_state["rotation_index"] % len(rot)
                if not _sched_state["rotation_started"]:
                    _sched_state["rotation_started"] = now
                end = _sched_state["rotation_started"] + rot[idx][1] * 60
                if now >= end and now >= _sched_state["hold_until"]:
                    idx = (idx + 1) % len(rot)
                    _sched_state.update(rotation_index=idx, rotation_started=now)
                    end = now + rot[idx][1] * 60
                wanted = rot[idx][0]
                _sched_state["next_change"] = end
            elif sched["type"] == "planning":
                wanted, _sched_state["next_change"] = _planning_mode(sched["planning"], now)
            else:
                _sched_state["next_change"] = None
            if _read_mode() == OFF:
                wanted = None  # clé arrêtée volontairement : le planning attend
            if _read_mode() in STICKY_MODES:
                wanted = None  # veille permanente (121,5 MHz) jusqu'à action de l'opérateur
                _sched_state["next_change"] = None
            if wanted and now >= _sched_state["hold_until"] and wanted != _read_mode() and UNITS.get(wanted):
                log.info("Planning (%s) : bascule vers %s", sched["type"], wanted)
                switch_to(wanted)
        except Exception:
            log.exception("Erreur du planning")
        time.sleep(20)


# --------------------------------------------------------------- Santé --

THROTTLE_BITS = {
    0: "under_voltage_now", 1: "freq_capped_now", 2: "throttled_now", 3: "temp_limit_now",
    16: "under_voltage_occurred", 17: "freq_capped_occurred", 18: "throttled_occurred",
    19: "temp_limit_occurred",
}


def _read(path: str):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip().strip("\x00")
    except OSError:
        return None


def _pc_cpu_temp():
    """PC (station sous Linux Mint) : température du processeur lue sur la
    sonde coretemp (Intel), k10temp (AMD) ou acpitz, dans cet ordre."""
    import glob
    found = {}
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        name = _read(os.path.join(d, "name"))
        t = _read(os.path.join(d, "temp1_input"))
        if name and t and t.lstrip("-").isdigit():
            found.setdefault(name, round(int(t) / 1000, 1))
    for name in ("coretemp", "k10temp", "zenpower", "acpitz"):
        if name in found:
            return found[name]
    return None


def _pc_model():
    parts = [_read("/sys/class/dmi/id/sys_vendor"), _read("/sys/class/dmi/id/product_name")]
    txt = " ".join(p for p in parts if p and "filled" not in p.lower())
    return txt or None


def _health() -> dict:
    out = {"time": time.time()}
    t = _read("/sys/class/thermal/thermal_zone0/temp")
    out["cpu_temp_c"] = round(int(t) / 1000, 1) if t and t.isdigit() else None
    if out["cpu_temp_c"] is None or not os.path.exists("/proc/device-tree/model"):
        out["cpu_temp_c"] = _pc_cpu_temp() or out["cpu_temp_c"]
    out["model"] = _read("/proc/device-tree/model") or _pc_model()
    out["hostname"] = os.uname().nodename
    out["kernel"] = os.uname().release

    raw = None
    try:
        res = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5)
        if "=" in res.stdout:
            raw = int(res.stdout.strip().split("=")[1], 16)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    out["throttled_raw"] = None if raw is None else hex(raw)
    out["throttled"] = {name: bool(raw & (1 << bit)) for bit, name in THROTTLE_BITS.items()} if raw is not None else None

    try:
        load1, load5, load15 = os.getloadavg()
        out["load"] = [round(load1, 2), round(load5, 2), round(load15, 2)]
    except OSError:
        out["load"] = None
    out["cpu_count"] = os.cpu_count()

    mem = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) * 1024
    out["mem_total"], out["mem_available"] = mem.get("MemTotal"), mem.get("MemAvailable")

    try:
        du = shutil.disk_usage("/")
        out["disk_total"], out["disk_free"] = du.total, du.free
    except OSError:
        out["disk_total"] = out["disk_free"] = None

    up = _read("/proc/uptime")
    out["uptime_s"] = int(float(up.split()[0])) if up else None

    # Clés RTL-SDR présentes sur l'USB (Realtek 0bda:2832 / 0bda:2838).
    count = 0
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        if _read(os.path.join(dev, "idVendor")) == "0bda" and _read(os.path.join(dev, "idProduct")) in ("2832", "2838"):
            count += 1
    out["sdr_dongles"] = count
    return out


# --------------------------------------------------------- Maintenance --

# Services dont on peut lire le journal depuis l'appli (liste fermée :
# l'appli ne peut pas demander n'importe quelle commande au Pi).
LOG_UNITS = {
    "readsb": "ADS-B (readsb)", "direwolf": "APRS (Direwolf)", "ais-catcher": "AIS (AIS-catcher)",
    "svxlink": "SvxLink", "aprs-api": "API APRS", "svxlink-api": "API SvxLink", "sdr-switch": "Bascule de clé",
    "station-monitor": "Surveillance / notifications", "pat@f4jcf": "Winlink (Pat)", "docker:openwebrx": "OpenWebRX",
    "beacon406": "Balises 406 MHz", "rtl433": "Capteurs 433/868 MHz", "direwolf-iss": "APRS ISS (145,825)",
    "elt121": "Veille 121,5 MHz",
    "pocsag": "POCSAG (multimon-ng)",
    "docker:radiosonde_auto_rx": "Radiosondes (auto_rx)",
    "meteor-api": "Satellites (planification)", "meteor-rx": "Satellites (réception)",
    "meteo-local": "Météo locale (METAR)", "station-api": "API des services",
}

# Fichiers de configuration inclus dans la sauvegarde.
BACKUP_PATHS = [
    "/etc/direwolf.conf", "/etc/systemd/system/direwolf.service.d",
    "/etc/svxlink", "/etc/default/svxlink",
    "/etc/AIS-catcher",
    "/etc/default/readsb",
    "/var/lib/sdr-switch", "/etc/station-monitor.json",
    "/home/f4jcf/.config/pat/config.json",
    "/etc/systemd/system/sdr-switch.service", "/etc/systemd/system/aprs-api.service",
    "/etc/systemd/system/svxlink-api.service", "/etc/systemd/system/station-monitor.service",
    "/var/lib/alsa/asound.state", "/etc/voicecard",
    "/etc/default/tar1090", "/var/lib/elt121/config.json", "/var/lib/pocsag/config.json",
    "/var/lib/station-monitor", "/etc/systemd/system/beacon406.service", "/etc/systemd/system/rtl433.service",
    "/etc/systemd/system/elt121.service", "/etc/systemd/system/pocsag.service",
    "/etc/systemd/system/direwolf-iss.service", "/etc/modprobe.d",
    "/var/lib/sdr-switch/feeds.json", "/var/lib/sdr-switch/feeder-uuid", "/opt/radiosonde/station.cfg",
    "/var/lib/meteor/config.json",
]


def _inventory() -> str:
    """État du Pi joint à la sauvegarde : ce qui est installé et comment,
    pour pouvoir tout reconstruire sur une carte SD neuve."""
    cmds = [
        ("Système", ["cat", "/etc/os-release"]), ("Noyau", ["uname", "-a"]),
        ("Services activés", ["systemctl", "list-unit-files", "--state=enabled", "--no-pager"]),
        ("Ports en écoute", ["ss", "-ltnp"]),
        ("Conteneurs Docker", ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Ports}}"]),
        ("Paquets installés à la main", ["apt-mark", "showmanual"]),
        ("Crontab root", ["crontab", "-l"]),
    ]
    out = [f"Inventaire de {os.uname().nodename} — {time.strftime('%d/%m/%Y %H:%M')}\n"]
    for title, cmd in cmds:
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            txt = res.stdout or res.stderr
        except (OSError, subprocess.TimeoutExpired) as exc:
            txt = f"(indisponible : {exc})"
        out.append(f"===== {title} : {' '.join(cmd)}\n{txt}\n")
    for c in ("openwebrx",):
        try:
            res = subprocess.run(["docker", "inspect", c], capture_output=True, text=True, timeout=20)
            if res.returncode == 0:
                out.append(f"===== docker inspect {c}\n{res.stdout}\n")
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "\n".join(out)


def _service_logs(unit: str, lines: int = 60) -> str:
    lines = max(10, min(300, lines))
    try:
        if unit.startswith("docker:"):
            res = _docker("logs", "--tail", str(lines), unit[7:])
            return (res.stdout + res.stderr)[-60000:]
        if unit == "svxlink" and os.path.exists("/var/log/svxlink"):
            res = subprocess.run(["tail", "-n", str(lines), "/var/log/svxlink"], capture_output=True, text=True, timeout=10)
            return res.stdout[-60000:]
        res = subprocess.run(["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"],
                             capture_output=True, text=True, timeout=15)
        return (res.stdout or res.stderr)[-60000:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Lecture impossible : {exc}"


def _backup_tar() -> bytes:
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path in BACKUP_PATHS:
            if os.path.exists(path):
                try:
                    tar.add(path, arcname=path.lstrip("/"))
                except OSError:
                    pass
        inv = _inventory().encode("utf-8")
        ii = tarfile.TarInfo("INVENTAIRE.txt")
        ii.size, ii.mtime = len(inv), time.time()
        tar.addfile(ii, io.BytesIO(inv))
        info = tarfile.TarInfo("LISEZMOI.txt")
        txt = ("Sauvegarde des configurations de F4JCF-SDR-STATION ("
               + time.strftime("%d/%m/%Y %H:%M") + ").\nRestauration sur une carte neuve : script "
               "reinstall_station.sh (voir le dépôt), qui réinstalle tout puis remet ces fichiers.\n"
               "INVENTAIRE.txt décrit ce qui était installé sur le Pi.\n"
               "Attention : contient des mots de passe (Winlink, EchoLink) : à garder en lieu sûr.\n").encode("utf-8")
        info.size = len(txt)
        info.mtime = time.time()
        tar.addfile(info, io.BytesIO(txt))
    return buf.getvalue()


# --------------------------------------------------- Mise à jour du Pi --
#
# L'appli demande d'installer les scripts de SA version (tag vX.Y.Z du
# dépôt public). Liste de fichiers fermée : rien d'autre ne peut être
# téléchargé ou écrit par ce biais.

REPO_RAW = "https://raw.githubusercontent.com/F4JCF/STATION-SDR"
PI_FILES = [
    # (fichier du dépôt, destination sur le Pi, mode)
    ("raspberry/sdr_switch.py", "/usr/local/bin/sdr_switch.py", 0o755),
    ("raspberry/station_monitor.py", "/usr/local/bin/station_monitor.py", 0o755),
    ("raspberry/svxlink_api.py", "/usr/local/bin/svxlink_api.py", 0o755),
    ("raspberry/aprs_api.py", "/home/f4jcf/aprs_api.py", 0o755),
    ("raspberry/sdr-switch.service", "/etc/systemd/system/sdr-switch.service", 0o644),
    ("raspberry/station-monitor.service", "/etc/systemd/system/station-monitor.service", 0o644),
    ("raspberry/svxlink-api.service", "/etc/systemd/system/svxlink-api.service", 0o644),
    ("raspberry/aprs-api.service", "/etc/systemd/system/aprs-api.service", 0o644),
    ("raspberry/direwolf-sdr.conf", "/etc/systemd/system/direwolf.service.d/sdr.conf", 0o644),
    ("raspberry/beacon406_api.py", "/usr/local/bin/beacon406_api.py", 0o755),
    ("raspberry/beacon406.service", "/etc/systemd/system/beacon406.service", 0o644),
    ("raspberry/rtl433_api.py", "/usr/local/bin/rtl433_api.py", 0o755),
    ("raspberry/rtl433.service", "/etc/systemd/system/rtl433.service", 0o644),
    ("raspberry/direwolf-iss.service", "/etc/systemd/system/direwolf-iss.service", 0o644),
    ("raspberry/elt121_api.py", "/usr/local/bin/elt121_api.py", 0o755),
    ("raspberry/elt121.service", "/etc/systemd/system/elt121.service", 0o644),
    ("raspberry/pocsag_api.py", "/usr/local/bin/pocsag_api.py", 0o755),
    ("raspberry/pocsag.service", "/etc/systemd/system/pocsag.service", 0o644),
    ("raspberry/meteor_api.py", "/usr/local/bin/meteor_api.py", 0o755),
    ("raspberry/meteor_rx.py", "/usr/local/bin/meteor_rx.py", 0o755),
    ("raspberry/sstv_decode.py", "/usr/local/bin/sstv_decode.py", 0o755),
    ("station_sdr/wefax.py", "/usr/local/bin/wefax_decode.py", 0o755),
    ("raspberry/listen_api.py", "/usr/local/bin/listen_api.py", 0o755),
    ("raspberry/nextion_station.py", "/usr/local/bin/nextion_station.py", 0o755),
    ("raspberry/listen.service", "/etc/systemd/system/listen.service", 0o644),
    ("raspberry/meteo_local.py", "/usr/local/bin/meteo_local.py", 0o755),
    ("raspberry/station_api.py", "/usr/local/bin/station_api.py", 0o755),
    ("raspberry/meteo-local.service", "/etc/systemd/system/meteo-local.service", 0o644),
    ("raspberry/station-api.service", "/etc/systemd/system/station-api.service", 0o644),
    ("raspberry/meteor-api.service", "/etc/systemd/system/meteor-api.service", 0o644),
    ("raspberry/meteor-rx.service", "/etc/systemd/system/meteor-rx.service", 0o644),
]
# Fichiers apparus après coup dans un module : installés si le module l'est
PI_COMPANIONS = {"/usr/local/bin/sstv_decode.py": "/usr/local/bin/meteor_rx.py",
                 "/usr/local/bin/wefax_decode.py": "/usr/local/bin/meteor_rx.py",
                 # écoute à distance : seulement rtl_fm, déjà là avec les modules de base
                 "/usr/local/bin/listen_api.py": "/usr/local/bin/elt121_api.py",
                 "/etc/systemd/system/listen.service": "/usr/local/bin/elt121_api.py"}
PI_VERSION_FILE = os.path.join(STATE_DIR, "pi_version")


def _heal_companions():
    """Au démarrage : récupère un fichier compagnon manquant (mise à jour faite
    par une version précédente de ce service, qui ne le connaissait pas)."""
    import urllib.request
    ref = _read_pi_version()
    if not ref:
        return
    new_unit = False
    for src, dest, mode in PI_FILES:
        need = PI_COMPANIONS.get(dest)
        if not need or os.path.exists(dest) or not os.path.exists(need):
            continue
        try:
            with urllib.request.urlopen(f"{REPO_RAW}/{ref}/{src}", timeout=30) as resp:
                data = resp.read()
            if src.endswith(".py"):
                compile(data, src, "exec")
            with open(dest + ".new", "wb") as f:
                f.write(data)
            os.chmod(dest + ".new", mode)
            os.replace(dest + ".new", dest)
            log.info("Fichier compagnon installé : %s", dest)
            new_unit |= dest.endswith(".service")
        except Exception as exc:
            log.warning("Fichier compagnon %s : %s", dest, exc)
    if new_unit:                       # nouveau service : le faire connaître (redémarrage de ce service)
        _systemctl("daemon-reload")
        log.info("Nouveau service installé : redémarrage de la bascule de clé")
        subprocess.run(["systemctl", "--no-block", "restart", "sdr-switch.service"], timeout=10)
_update_state = {"running": False, "log": [], "result": None}


def _read_pi_version():
    try:
        with open(PI_VERSION_FILE, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def _update_pi(ref: str) -> None:
    import urllib.request
    log_lines = _update_state["log"]
    log_lines.clear()

    def say(msg):
        log.info("Mise à jour : %s", msg)
        log_lines.append(msg)

    try:
        say(f"Téléchargement des scripts de la version {ref}")
        fetched = []
        for src, dest, mode in PI_FILES:
            companion = PI_COMPANIONS.get(dest)
            if companion and os.path.exists(companion):
                pass
            elif not os.path.exists(dest) and "sdr_switch" not in dest and "sdr-switch" not in dest:
                continue  # composant jamais installé sur ce Pi : on ne l'ajoute pas
            url = f"{REPO_RAW}/{ref}/{src}"
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
            if not data:
                raise RuntimeError(f"fichier vide : {src}")
            if src.endswith(".py"):
                compile(data, src, "exec")  # refuse un script illisible
            fetched.append((data, dest, mode))
            say(f"  {src} téléchargé ({len(data)} octets)")
        for data, dest, mode in fetched:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".new"
            with open(tmp, "wb") as f:
                f.write(data)
            os.chmod(tmp, mode)
            if dest.startswith("/home/f4jcf/"):
                try:
                    import pwd
                    pw = pwd.getpwnam("f4jcf")
                    os.chown(tmp, pw.pw_uid, pw.pw_gid)
                except (KeyError, OSError):
                    pass
            os.replace(tmp, dest)
        say(f"{len(fetched)} fichier(s) installé(s)")
        _systemctl("daemon-reload")
        for unit in ("aprs-api", "svxlink-api", "station-monitor", "meteor-api", "nextion-station",
                     "meteo-local", "station-api"):
            if _systemctl("is-enabled", f"{unit}.service").stdout.strip() == "enabled":
                _systemctl("restart", f"{unit}.service")
                say(f"  {unit} redémarré")
        for unit in ("beacon406", "rtl433", "elt121", "pocsag", "listen"):
            if _systemctl("is-active", f"{unit}.service").stdout.strip() == "active":
                _systemctl("restart", f"{unit}.service")
                say(f"  {unit} redémarré")
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(PI_VERSION_FILE, "w", encoding="utf-8") as f:
            f.write(ref)
        _update_state["result"] = {"ok": True, "version": ref, "time": time.time()}
        say("Terminé. Le service de bascule redémarre (quelques secondes).")
        time.sleep(1)
        subprocess.run(["systemctl", "--no-block", "restart", "sdr-switch.service"], timeout=10)
    except Exception as exc:
        say(f"ÉCHEC : {exc}")
        _update_state["result"] = {"ok": False, "error": str(exc), "time": time.time()}
    finally:
        _update_state["running"] = False


def _power_action(action: str) -> None:
    time.sleep(2)  # laisse le temps à la réponse HTTP de partir
    subprocess.run(["systemctl", "reboot" if action == "reboot" else "poweroff"], timeout=30)


# --------------------------------------------------------------- Serveur --

# ------------------------------------------- Installation des modules --
#
# L'appli peut installer un module en un clic : le script d'installation
# du dépôt (tag de la version de l'appli) est lancé dans une unité systemd
# séparée, pour survivre au redémarrage de ce service en fin d'installation.

INSTALLERS = {
    # clé : (script, libellé, modes fournis, fichier témoin)
    "extras": ("install_extras.sh", "Capteurs 433 MHz, APRS ISS et veille 121,5 MHz", ["433", "iss", "elt121"], None),
    "beacon": ("install_beacon406.sh", "Balises de détresse 406 MHz (dec406)", ["beacon"], None),
    "pocsag": ("install_pocsag.sh", "POCSAG (multimon-ng)", ["pocsag"], None),
    "ais": ("install_ais.sh", "AIS (AIS-catcher)", ["ais"], None),
    "radiosonde": ("install_radiosonde.sh", "Radiosondes (radiosonde_auto_rx)", ["radiosonde"], None),
    "meteor": ("install_meteor.sh", "Images satellites : Meteor-M, SSTV de l'ISS, bruit radio", ["meteor"], None),
    "nextion": ("install_nextion.sh", "Écran Nextion : résumé de la station", [], "/etc/systemd/system/nextion-station.service"),
    "protect": ("protect_sd.sh", "Protection de la carte SD et chien de garde", [], "/etc/systemd/journald.conf.d/station-sdr.conf"),
}
INSTALL_LOG = os.path.join(STATE_DIR, "install.log")
INSTALL_STATE = os.path.join(STATE_DIR, "install.json")
INSTALL_UNIT = "station-install"


def _install_status() -> dict:
    global UNITS
    try:
        with open(INSTALL_STATE, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    running = _systemctl("is-active", f"{INSTALL_UNIT}.service").stdout.strip() in ("active", "activating")
    log_txt = ""
    try:
        with open(INSTALL_LOG, encoding="utf-8", errors="replace") as f:
            log_txt = f.read()[-12000:]
    except OSError:
        pass
    code = None
    for line in reversed(log_txt.splitlines()):
        if line.startswith("FIN-INSTALLATION="):
            code = int(line.split("=", 1)[1] or 1)
            break
    if not running and st.get("module") and not st.get("done"):
        st["done"] = True
        st["exit_code"] = code
        UNITS = _detect_units()
        try:
            with open(INSTALL_STATE, "w", encoding="utf-8") as f:
                json.dump(st, f)
        except OSError:
            pass
    return {**st, "running": running, "log": log_txt, "exit_code": code if not running else None}


def _modules_status() -> list:
    out = []
    for key, (script, label, modes, marker) in INSTALLERS.items():
        if modes:
            installed = all(UNITS.get(m) for m in modes)
        else:
            installed = bool(marker and os.path.exists(marker))
        out.append({"key": key, "label": label, "installed": installed, "modes": modes})
    return out


def _start_install(module: str, ref: str):
    script = INSTALLERS[module][0]
    os.makedirs(STATE_DIR, exist_ok=True)
    path = f"/var/lib/sdr-switch/{script}"
    import urllib.request
    with urllib.request.urlopen(f"{REPO_RAW}/{ref}/raspberry/{script}", timeout=30) as resp:
        data = resp.read()
    if not data.startswith(b"#!/bin/bash"):
        raise RuntimeError("script d'installation invalide")
    with open(path, "wb") as f:
        f.write(data)
    with open(INSTALL_STATE, "w", encoding="utf-8") as f:
        json.dump({"module": module, "label": INSTALLERS[module][1], "ref": ref, "started": time.time(),
                   "done": False}, f)
    _systemctl("reset-failed", f"{INSTALL_UNIT}.service")
    cmd = (f"echo '== Installation : {INSTALLERS[module][1]} ({ref})'; "
           f"DEBIAN_FRONTEND=noninteractive bash {path} {ref}; echo FIN-INSTALLATION=$?")
    res = subprocess.run(["systemd-run", f"--unit={INSTALL_UNIT}", "--collect",
                          f"--property=StandardOutput=truncate:{INSTALL_LOG}",
                          "bash", "-c", cmd], capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "systemd-run a échoué")


# ------------------------------------------- Partage vers les réseaux --
#
# ADS-B : readsb envoie lui-même ses données (« beast_reduce_plus ») aux
# agrégateurs choisis. AIS : sorties UDP et partage communautaire
# d'AIS-catcher. APRS : Direwolf en iGate réception seule vers APRS-IS.

FEEDS_FILE = os.path.join(STATE_DIR, "feeds.json")
UUID_FILE = os.path.join(STATE_DIR, "feeder-uuid")
ADSB_AGGREGATORS = {
    "adsbx": ("ADS-B Exchange", "feed1.adsbexchange.com", 30004),
    "adsblol": ("adsb.lol", "in.adsb.lol", 30004),
    "airplaneslive": ("airplanes.live", "feed.airplanes.live", 30004),
}
FEEDS_DEFAULT = {"adsbx": False, "adsblol": False, "airplaneslive": False, "ais_share": False,
                 "ais_share_key": "", "ais_udp": [], "aprs_igate": False, "igate_call": "F4JCF-1",
                 "lat": 43.590541, "lon": 7.002072}
DW_BEGIN, DW_END = "# --- STATION-SDR iGate (géré par l'appli) ---", "# --- fin STATION-SDR iGate ---"


def _feeds_read() -> dict:
    cfg = dict(FEEDS_DEFAULT)
    try:
        with open(FEEDS_FILE, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def _feeder_uuid() -> str:
    try:
        with open(UUID_FILE, encoding="utf-8") as f:
            u = f.read().strip()
            if u:
                return u
    except OSError:
        pass
    import uuid
    u = str(uuid.uuid4())
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(UUID_FILE, "w", encoding="utf-8") as f:
        f.write(u + "\n")
    return u


def aprs_passcode(call: str) -> int:
    h = 0x73E2
    for i, c in enumerate(call.split("-")[0].upper()):
        h ^= ord(c) << (8 if i % 2 == 0 else 0)
    return h & 0x7FFF


def _dm(v: float, pos: str, neg: str, width: int) -> str:
    h = pos if v >= 0 else neg
    v = abs(v)
    d = int(v)
    return f"{d:0{width}d}^{(v - d) * 60:05.2f}{h}"


def _apply_readsb(cfg) -> str:
    import re as _re
    path = "/etc/default/readsb"
    try:
        txt = open(path, encoding="utf-8").read()
    except OSError:
        return "readsb non installé"
    m = _re.search(r'^NET_OPTIONS="([^"]*)"', txt, _re.M)
    if not m:
        return "NET_OPTIONS introuvable dans /etc/default/readsb"
    opts = m.group(1)
    hosts = "|".join(_re.escape(h) for _n, h, _p in ADSB_AGGREGATORS.values())
    opts = _re.sub(rf"\s*--net-connector[ =](?:{hosts}),\S+", "", opts)
    opts = _re.sub(r"\s*--uuid-file[ =]\S+", "", opts)
    chosen = [k for k in ADSB_AGGREGATORS if cfg.get(k)]
    if chosen:
        _feeder_uuid()
        opts += f" --uuid-file {UUID_FILE}"
        for k in chosen:
            _n, host, port = ADSB_AGGREGATORS[k]
            opts += f" --net-connector {host},{port},beast_reduce_plus_out"
    new = txt[:m.start(1)] + opts.strip() + txt[m.end(1):]
    if new != txt:
        if not os.path.exists(path + ".avant-partage"):
            shutil.copy(path, path + ".avant-partage")
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
        if _is_active("readsb"):
            _systemctl("restart", "readsb.service")
    return "ADS-B : " + (", ".join(ADSB_AGGREGATORS[k][0] for k in chosen) if chosen else "aucun partage")


def _apply_ais(cfg) -> str:
    path = "/etc/AIS-catcher/config.json"
    try:
        with open(path, encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return "AIS-catcher non installé"
    udp = []
    for item in cfg.get("ais_udp") or []:
        host, _, port = str(item).strip().rpartition(":")
        if host and port.isdigit():
            udp.append({"active": True, "host": host, "port": int(port)})
    if udp:
        conf["udp"] = udp
    else:
        conf.pop("udp", None)
    conf["sharing"] = bool(cfg.get("ais_share"))
    if cfg.get("ais_share_key"):
        conf["sharing_key"] = str(cfg["ais_share_key"]).strip()
    else:
        conf.pop("sharing_key", None)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(conf, f, indent=2)
    for u in UNITS.get("ais", []):
        if _is_active(u):
            _start(u)
    parts = [f"{len(udp)} sortie(s) UDP"] + (["partage aiscatcher.org"] if conf["sharing"] else [])
    return "AIS : " + ", ".join(parts)


def _apply_direwolf(cfg) -> str:
    path = "/etc/direwolf.conf"
    try:
        txt = open(path, encoding="utf-8").read()
    except OSError:
        return "Direwolf non installé"
    if DW_BEGIN in txt:
        a = txt.index(DW_BEGIN)
        b = txt.find(DW_END, a)
        txt = txt[:a].rstrip("\n") + "\n" + (txt[b + len(DW_END):].lstrip("\n") if b >= 0 else "")
    if cfg.get("aprs_igate"):
        call = str(cfg.get("igate_call") or "F4JCF-1").upper().strip()
        lat, lon = float(cfg.get("lat")), float(cfg.get("lon"))
        block = (f"\n{DW_BEGIN}\n"
                 f"# iGate réception seule : les trames reçues sont envoyées sur Internet (APRS-IS), rien n'est émis.\n"
                 f"IGSERVER euro.aprs2.net\n"
                 f"IGLOGIN {call} {aprs_passcode(call)}\n"
                 f"# Pas de balise de position : l'indicatif de l'iGate LoRa (F4JCF-10) garde la sienne.\n"
                 f"# Position de l'iGate VHF : {_dm(lat, 'N', 'S', 2)} {_dm(lon, 'E', 'W', 3)}\n"
                 f"{DW_END}\n")
        txt = txt.rstrip("\n") + "\n" + block
    if not os.path.exists(path + ".avant-partage"):
        shutil.copy(path, path + ".avant-partage")
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    for u in ("direwolf", "direwolf-iss"):
        if _is_active(u):
            _systemctl("restart", f"{u}.service")
    return "APRS : " + (f"iGate réception {cfg.get('igate_call')}" if cfg.get("aprs_igate") else "pas d'iGate")


def _apply_feeds(cfg) -> list:
    with _lock:
        return [_apply_readsb(cfg), _apply_ais(cfg), _apply_direwolf(cfg)]


# ---------------------------------------------- Chien de garde de la clé --
#
# Toutes les minutes : si le service du module qui détient la clé est
# tombé, on le relance ; si la clé a disparu de l'USB, on la fait
# réénumérer. Chaque action est notée (visible dans l'appli).

_watch = {"events": collections.deque(maxlen=50), "missing": 0, "fails": 0, "last_bus_reset": 0.0}


# Redémarrage automatique du Pi si la clé SDR disparaît de l'USB plus de 2 min
# (souvent une clé ou un concentrateur USB bloqué que seul un redémarrage
# relance). Garde-fous : jamais dans les 10 min qui suivent un démarrage, et
# au plus 3 redémarrages automatiques par 24 h (au-delà : panne matérielle
# probable, on prévient sans redémarrer en boucle).
WATCH_CONF = os.path.join(STATE_DIR, "watchdog.json")
REBOOT_LOG = os.path.join(STATE_DIR, "auto_reboots.json")
REBOOT_AFTER_MIN = 2
REBOOT_MAX_PER_DAY = 3


def _watch_conf() -> dict:
    try:
        with open(WATCH_CONF, encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"reboot_on_dongle_loss": bool(c.get("reboot_on_dongle_loss", True))}


def _reboot_log() -> list:
    try:
        with open(REBOOT_LOG, encoding="utf-8") as f:
            return [r for r in json.load(f) if isinstance(r, dict)][-50:]
    except (OSError, ValueError):
        return []


def _uptime() -> float:
    try:
        return float((_read("/proc/uptime") or "0").split()[0])
    except ValueError:
        return 0.0


def _notify_phone(title: str, text: str) -> None:
    """Prévient le téléphone (ntfy) par le service de surveillance, si configuré."""
    import urllib.request
    try:
        body = json.dumps({"subject": title, "summary": text, "ntfy": True, "ntfy_file": False}).encode()
        req = urllib.request.Request("http://127.0.0.1:5008/api/monitor/send_document", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as exc:
        log.warning("Notification impossible : %s", exc)


def _auto_reboot_for_dongle(minutes: int) -> None:
    if not _watch_conf()["reboot_on_dongle_loss"]:
        return
    if _uptime() < 600:
        return
    recent = [r for r in _reboot_log() if time.time() - r.get("time", 0) < 86400]
    if len(recent) >= REBOOT_MAX_PER_DAY:
        if not _watch.get("reboot_suspended_notified"):
            _watch["reboot_suspended_notified"] = True
            msg = (f"clé SDR toujours absente après {len(recent)} redémarrages automatiques en 24 h : "
                   "redémarrages suspendus, vérifier la clé, le câble USB et l'alimentation")
            _watch_event(msg)
            _notify_phone("Clé SDR absente", msg)
        return
    msg = f"clé SDR absente de l'USB depuis plus de {REBOOT_AFTER_MIN} min ({minutes} min) : redémarrage automatique du Pi"
    _watch_event(msg)
    log_ = _reboot_log() + [{"time": time.time(), "reason": msg}]
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(REBOOT_LOG, "w", encoding="utf-8") as f:
            json.dump(log_[-50:], f)
        os.sync()
    except OSError:
        pass
    _notify_phone("Redémarrage automatique du Pi", msg + ".")
    time.sleep(3)
    subprocess.run(["systemctl", "reboot"], timeout=30)


def _watch_event(msg: str) -> None:
    log.warning("Chien de garde : %s", msg)
    _watch["events"].appendleft({"time": time.time(), "text": msg})


def _dongle_sysfs():
    base = "/sys/bus/usb/devices"
    try:
        for d in os.listdir(base):
            if (_read(f"{base}/{d}/idVendor") or "") == "0bda" and (_read(f"{base}/{d}/idProduct") or "") in ("2838", "2832"):
                return f"{base}/{d}"
    except OSError:
        pass
    return None


def _reauthorize(dev: str) -> bool:
    try:
        with open(f"{dev}/authorized", "w") as f:
            f.write("0")
        time.sleep(2)
        with open(f"{dev}/authorized", "w") as f:
            f.write("1")
        time.sleep(3)
        return True
    except OSError:
        return False


def _watchdog_loop() -> None:
    last = (_reboot_log() or [None])[-1]
    if last and time.time() - _uptime() - last.get("time", 0) < 900:
        _watch_event("redémarrage automatique effectué (clé SDR absente) ; clé " +
                     ("revenue sur l'USB" if _dongle_sysfs() else "toujours absente"))
    time.sleep(120)  # laisse le démarrage se faire
    while True:
        try:
            mode = _read_mode()
            busy = _update_state.get("running") or _install_status().get("running")
            if mode != OFF and not busy and _lock.acquire(blocking=False):
                try:
                    dev = _dongle_sysfs()
                    if dev is None:
                        _watch["missing"] += 1
                        if _watch["missing"] == 2:
                            _watch_event("clé SDR absente de l'USB depuis 2 minutes")
                        if _watch["missing"] > REBOOT_AFTER_MIN:     # plus de 2 min d'absence
                            _auto_reboot_for_dongle(_watch["missing"] - 1)
                    else:
                        if _watch["missing"] >= 2:
                            _watch_event("clé SDR revenue sur l'USB : relance du module")
                            for u in UNITS.get(mode, []):
                                _start(u)
                        _watch["missing"] = 0
                        _watch["reboot_suspended_notified"] = False
                        down = [u for u in UNITS.get(mode, []) if not _is_active(u)]
                        if down:
                            _watch["fails"] += 1
                            if _watch["fails"] >= 3:
                                _watch_event(f"{', '.join(down)} relancé 3 fois sans succès : réinitialisation USB de la clé")
                                _reauthorize(dev)
                                _watch["fails"] = 0
                            else:
                                _watch_event(f"{', '.join(down)} arrêté : relance")
                            for u in down:
                                _start(u)
                        else:
                            _watch["fails"] = 0
                finally:
                    _lock.release()
        except Exception:
            log.exception("Chien de garde")
        time.sleep(60)


def _mode_status() -> dict:
    mode = _read_mode()
    sched = _read_schedule()
    return {
        "mode": mode,
        "label": LABELS.get(mode, mode),
        "units": UNITS,
        "active": {m: any(_is_active(u) for u in us) for m, us in UNITS.items()},
        "schedule": sched,
        "hold_until": _sched_state["hold_until"] or None,
        "next_change": _sched_state["next_change"],
        "sticky": mode in STICKY_MODES,
        "labels": LABELS,
        "last_mode": _read_last_mode(),
        "pi_version": _read_pi_version(),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _path(self):
        return self.path.split("?", 1)[0].rstrip("/")

    def do_GET(self):
        path = self._path()
        if path == "/api/sdr/mode":
            self._send(200, _mode_status())
        elif path == "/api/system/health":
            self._send(200, _health())
        elif path == "/api/adsb/stats":
            # Qualité de réception ADS-B (readsb) sur la dernière minute.
            try:
                with open("/run/readsb/stats.json", encoding="utf-8") as f:
                    st = json.load(f)
                loc = (st.get("last1min") or {}).get("local") or {}
                acc = loc.get("accepted")
                self._send(200, {"time": st.get("now"), "signal": loc.get("signal"), "noise": loc.get("noise"),
                                 "peak_signal": loc.get("peak_signal"), "strong_signals": loc.get("strong_signals"),
                                 "gain_db": st.get("gain_db", loc.get("gain_db")),
                                 "messages_1min": sum(acc) if isinstance(acc, list) else acc,
                                 "samples_dropped": loc.get("samples_dropped")})
            except (OSError, ValueError) as exc:
                self._send(404, {"error": f"statistiques readsb indisponibles ({exc})"})
        elif path == "/api/system/logs":
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            unit = (q.get("unit") or [""])[0]
            if unit not in LOG_UNITS:
                self._send(400, {"error": "service non autorisé", "units": LOG_UNITS})
                return
            try:
                lines = int((q.get("lines") or ["60"])[0])
            except ValueError:
                lines = 60
            self._send(200, {"unit": unit, "label": LOG_UNITS[unit], "text": _service_logs(unit, lines)})
        elif path == "/api/system/update":
            self._send(200, {**_update_state, "pi_version": _read_pi_version()})
        elif path == "/api/system/install":
            self._send(200, _install_status())
        elif path == "/api/system/modules":
            self._send(200, {"modules": _modules_status(), "install": _install_status()})
        elif path == "/api/feeds":
            cfg = _feeds_read()
            cfg["uuid"] = _feeder_uuid() if any(cfg.get(k) for k in ADSB_AGGREGATORS) else None
            cfg["aggregators"] = {k: v[0] for k, v in ADSB_AGGREGATORS.items()}
            self._send(200, cfg)
        elif path == "/api/system/watchdog":
            self._send(200, {"events": list(_watch["events"]), "dongle_present": _dongle_sysfs() is not None,
                             "config": _watch_conf(), "auto_reboots": _reboot_log()[-10:]})
        elif path == "/api/system/log-units":
            self._send(200, LOG_UNITS)
        elif path == "/api/system/backup":
            data = _backup_tar()
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Disposition",
                             f'attachment; filename="station-sdr-config-{time.strftime("%Y%m%d-%H%M")}.tar.gz"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._send(404, {"error": "introuvable"})

    def do_POST(self):
        path = self._path()
        if path == "/api/system/watchdog":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                c = _watch_conf()
                if "reboot_on_dongle_loss" in body:
                    c["reboot_on_dongle_loss"] = bool(body["reboot_on_dongle_loss"])
                os.makedirs(STATE_DIR, exist_ok=True)
                with open(WATCH_CONF, "w", encoding="utf-8") as f:
                    json.dump(c, f)
                self._send(200, {"ok": True, "config": c})
            except (ValueError, OSError) as exc:
                self._send(400, {"error": str(exc)})
            return
        if path in ("/api/system/reboot", "/api/system/shutdown"):
            action = "reboot" if path.endswith("reboot") else "shutdown"
            log.warning("Demande de %s depuis %s", action, self.address_string())
            self._send(200, {"ok": True, "action": action})
            threading.Thread(target=_power_action, args=(action,), daemon=True).start()
            return
        if path == "/api/system/update":
            from urllib.parse import parse_qs, urlparse
            import re as _re
            ref = (parse_qs(urlparse(self.path).query).get("ref") or [""])[0]
            if not _re.fullmatch(r"v\d+\.\d+\.\d+", ref):
                self._send(400, {"error": "version invalide (attendu vX.Y.Z)"})
                return
            if _update_state["running"]:
                self._send(409, {"error": "mise à jour déjà en cours"})
                return
            _update_state.update(running=True, result=None)
            threading.Thread(target=_update_pi, args=(ref,), daemon=True).start()
            self._send(200, {"started": True, "ref": ref})
            return
        if path == "/api/feeds":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                self._send(400, {"error": "JSON invalide"})
                return
            cfg = _feeds_read()
            for k, default in FEEDS_DEFAULT.items():
                if k in data:
                    v = data[k]
                    cfg[k] = (bool(v) if isinstance(default, bool) else
                              [str(x)[:80] for x in v][:4] if isinstance(default, list) else
                              float(v) if isinstance(default, float) else str(v)[:40])
            import re as _re
            if not _re.fullmatch(r"[A-Z0-9]{3,7}(-\d{1,2})?", str(cfg["igate_call"]).upper()):
                self._send(400, {"error": "indicatif d'iGate invalide (ex. F4JCF-1)"})
                return
            if str(cfg["igate_call"]).upper() == "F4JCF-10" and cfg.get("aprs_igate"):
                self._send(400, {"error": "F4JCF-10 est déjà l'iGate LoRa : choisissez un autre SSID (ex. F4JCF-1)"})
                return
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(FEEDS_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False)
            try:
                result = _apply_feeds(cfg)
            except Exception as exc:
                self._send(500, {"error": str(exc)})
                return
            self._send(200, {"ok": True, "result": result, "uuid": _feeder_uuid() if any(
                cfg.get(k) for k in ADSB_AGGREGATORS) else None})
            return
        if path == "/api/system/install":
            from urllib.parse import parse_qs, urlparse
            import re as _re
            q = parse_qs(urlparse(self.path).query)
            module = (q.get("module") or [""])[0]
            ref = (q.get("ref") or [""])[0]
            if module not in INSTALLERS or not _re.fullmatch(r"v\d+\.\d+\.\d+", ref):
                self._send(400, {"error": "module ou version invalide"})
                return
            if _install_status().get("running") or _update_state["running"]:
                self._send(409, {"error": "une installation ou une mise à jour est déjà en cours"})
                return
            try:
                _start_install(module, ref)
            except Exception as exc:
                self._send(500, {"error": str(exc)})
                return
            self._send(200, {"started": True, "module": module})
            return
        if path == "/api/sdr/schedule":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, OSError):
                self._send(400, {"error": "JSON invalide"})
                return
            sched = _validate_schedule(data if isinstance(data, dict) else {})
            _write_schedule(sched)
            self._send(200, _mode_status())
            return
        prefix = "/api/sdr/mode/"
        if not path.startswith(prefix):
            self._send(404, {"error": "introuvable"})
            return
        mode = path[len(prefix):].strip("/")
        if mode == OFF:
            self._send(200, switch_to(OFF))
            return
        if mode not in CANDIDATES:
            self._send(400, {"error": f"mode inconnu : {mode}"})
        elif not UNITS.get(mode):
            self._send(404, {"error": f"aucun service installé pour {LABELS.get(mode, mode)}"})
        else:
            sched = _read_schedule()
            # « auto=1 » : bascule faite par un automate du Pi (passage de
            # satellite) : pas de pause du planning.
            if sched["type"] != "manual" and "auto=1" not in self.path:
                # Bascule manuelle : le planning attend avant de reprendre la main.
                _sched_state["hold_until"] = time.time() + sched["hold_minutes"] * 60
                if sched["type"] == "rotation":
                    for i, (m, _mins) in enumerate(sched["rotation"]):
                        if m == mode:
                            _sched_state.update(rotation_index=i, rotation_started=time.time())
                            break
            result = switch_to(mode)
            result["hold_until"] = _sched_state["hold_until"] or None
            self._send(200, result)

    def log_message(self, fmt, *args):
        log.info("%s - %s", self.address_string(), fmt % args)


def _apply_boot_mode():
    try:
        boot_mode = _read_mode()
        if boot_mode == OFF or UNITS.get(boot_mode):
            switch_to(boot_mode)
    except Exception:
        log.exception("Échec de la bascule au démarrage")


if __name__ == "__main__":
    log.info("Services détectés : %s", UNITS)
    # Le serveur répond tout de suite ; la bascule de démarrage se fait
    # en parallèle (elle peut prendre plusieurs secondes).
    threading.Thread(target=_apply_boot_mode, daemon=True).start()
    threading.Thread(target=_scheduler_loop, daemon=True).start()
    threading.Thread(target=_watchdog_loop, daemon=True).start()
    threading.Thread(target=_heal_companions, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
