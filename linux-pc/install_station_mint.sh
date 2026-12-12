#!/bin/bash
# Installation complète de la station STATION-SDR sur un PC Linux Mint
# (ou Ubuntu / Debian) dédié, allumé en continu, à la place du Raspberry Pi.
#
# Mêmes modules que sur le Pi : ADS-B, AIS, APRS VHF et ISS, balises 406 MHz,
# veille 121,5 MHz, POCSAG, capteurs 433/868 MHz, radiosondes, satellites
# Meteor-M et SSTV, OpenWebRX, SvxLink, Winlink, météo METAR, surveillance.
#
# Dans un terminal du PC (clé RTL-SDR branchée) :
#   curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/vX.Y.Z/linux-pc/install_station_mint.sh \
#        | sudo bash -s vX.Y.Z [~/station-sdr-config-AAAAMMJJ-HHMM.tar.gz]
#
# Le deuxième argument (facultatif) est une sauvegarde faite par l'appli :
# elle remet la configuration du Pi (indicatifs, notifications, Winlink…).
# Durée : 30 à 60 minutes (compilations). Chaque étape est indépendante :
# si l'une échoue, les suivantes continuent et un bilan s'affiche à la fin.
# Relancer le script ne casse rien.
set -u
[ "$(id -u)" -eq 0 ] || { echo "Lancer avec sudo."; exit 1; }
REF="${1:-main}"
BACKUP="${2:-}"
BASE="https://raw.githubusercontent.com/F4JCF/STATION-SDR/$REF/raspberry"
# Les services de la station utilisent le compte « f4jcf », comme sur le Pi
# (API APRS, Winlink). Il est créé s'il n'existe pas.
STATION_USER="f4jcf"
LOG="/var/log/station-sdr-install.log"
OK=() KO=()
exec > >(tee -a "$LOG") 2>&1

. /etc/os-release
echo "Système : ${PRETTY_NAME:-inconnu} — version STATION-SDR : $REF"
case "${ID:-}:${ID_LIKE:-}" in
    *ubuntu*|*debian*) ;;
    *) echo "Ce script est prévu pour Linux Mint, Ubuntu ou Debian."; exit 1 ;;
esac
[ "$(dpkg --print-architecture)" = "amd64" ] || echo "Attention : PC non 64 bits Intel/AMD, non testé."

step() {  # step "titre" commande...
    local title="$1"; shift
    echo; echo "=================== $title"
    if "$@" </dev/null; then OK+=("$title"); else KO+=("$title"); echo "!!! Échec : $title (on continue)"; fi
}
run_remote() {  # run_remote script.sh [args]
    local s="$1"; shift
    curl -fsSL "$BASE/$s" -o "/tmp/$s" && bash "/tmp/$s" "$@"
}

station_user() {
    if id "$STATION_USER" >/dev/null 2>&1; then
        echo "Compte $STATION_USER : déjà présent"
    else
        useradd -m -s /bin/bash -c "Services STATION-SDR" "$STATION_USER" && passwd -l "$STATION_USER" >/dev/null
        echo "Compte de service $STATION_USER créé (sans mot de passe, pas de connexion)"
    fi
    usermod -aG plugdev,audio,dialout "$STATION_USER" 2>/dev/null || true
}
base_packages() {
    apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y \
        curl git python3 python3-flask python3-requests python3-numpy python3-serial \
        rtl-sdr librtlsdr-dev direwolf sox build-essential openssh-server
    systemctl enable --now ssh >/dev/null 2>&1 || true
}
dvb_blacklist() {
    mkdir -p /etc/modprobe.d &&
    printf 'blacklist dvb_usb_rtl28xxu\nblacklist rtl2832\nblacklist rtl2830\nblacklist rtl2832_sdr\n' \
        > /etc/modprobe.d/blacklist-rtlsdr.conf
    # Libère la clé tout de suite si le pilote TV l'avait prise.
    modprobe -r dvb_usb_rtl28xxu rtl2832_sdr rtl2832 rtl2830 2>/dev/null || true
}
direwolf_base() {
    # Sur le Pi, la configuration venait de la sauvegarde ; ici on en pose une
    # minimale si elle manque (la sauvegarde la remplacera si fournie).
    if [ ! -f /etc/direwolf.conf ]; then
        cat > /etc/direwolf.conf <<'CONF'
# Direwolf de la station (son reçu de rtl_fm, voir direwolf.service.d/sdr.conf)
ADEVICE stdin null
CHANNEL 0
MYCALL F4JCF-10
MODEM 1200
AGWPORT 8000
KISSPORT 8001
CONF
        echo "/etc/direwolf.conf créé (F4JCF-10, KISS 8001)"
    fi
    if ! systemctl cat direwolf.service >/dev/null 2>&1; then
        cat > /etc/systemd/system/direwolf.service <<'UNIT'
[Unit]
Description=Direwolf (APRS)
After=network.target

[Service]
ExecStart=/usr/bin/direwolf -c /etc/direwolf.conf
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
        echo "direwolf.service créé"
    fi
    systemctl daemon-reload
}
docker_pkg() {
    # L'installateur get.docker.com ne reconnaît pas Linux Mint : on prend
    # le paquet docker.io des dépôts Ubuntu.
    command -v docker >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io
    systemctl enable --now docker >/dev/null 2>&1
    docker --version
}
adsb() {
    bash -c "$(curl -fsSL https://github.com/wiedehopf/adsb-scripts/raw/master/readsb-install.sh)" &&
    bash -c "$(curl -fsSL https://github.com/wiedehopf/tar1090/raw/master/install.sh)"
}
aprs_api() {
    curl -fsSL "$BASE/aprs_api.py" -o "/home/$STATION_USER/aprs_api.py" &&
    chown "$STATION_USER:$STATION_USER" "/home/$STATION_USER/aprs_api.py" &&
    curl -fsSL "$BASE/aprs-api.service" -o /etc/systemd/system/aprs-api.service &&
    systemctl daemon-reload && systemctl enable --now aprs-api.service
}
openwebrx() {
    docker inspect openwebrx >/dev/null 2>&1 || docker create --name openwebrx --restart=no \
        --device /dev/bus/usb -p 8073:8073 -v openwebrx-settings:/var/lib/openwebrx \
        -v openwebrx-etc:/etc/openwebrx jketterl/openwebrx:stable
}
svxlink_pkg() {
    DEBIAN_FRONTEND=noninteractive apt-get install -y svxlink-server alsa-utils
}
restore_backup() {
    [ -n "$BACKUP" ] || { echo "Pas de sauvegarde indiquée : configuration par défaut."; return 0; }
    [ -f "$BACKUP" ] || { echo "Sauvegarde introuvable : $BACKUP"; return 1; }
    # Réglages propres au matériel du Pi (carte son Seeed, mixeur, modules
    # du Pi) : ils ne s'appliquent pas à un PC et sont laissés de côté.
    tar -xzf "$BACKUP" -C / --exclude LISEZMOI.txt --exclude INVENTAIRE.txt \
        --exclude 'etc/voicecard' --exclude 'etc/voicecard/*' \
        --exclude 'var/lib/alsa/asound.state' --exclude 'etc/modprobe.d/raspi*' &&
    tar -xzf "$BACKUP" -C /root INVENTAIRE.txt 2>/dev/null
    chown -R "$STATION_USER:$STATION_USER" "/home/$STATION_USER/.config" 2>/dev/null
    true
}
pc_always_on() {
    # PC dédié : jamais de mise en veille, couvercle fermé sans effet
    # (portable), redémarrage automatique en cas de blocage du noyau.
    systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null
    mkdir -p /etc/systemd/logind.conf.d
    cat > /etc/systemd/logind.conf.d/station-sdr.conf <<'CONF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
CONF
    printf 'kernel.panic = 10\nkernel.panic_on_oops = 1\n' > /etc/sysctl.d/90-station-sdr.conf
    sysctl -p /etc/sysctl.d/90-station-sdr.conf >/dev/null
    # Journaux limités pour ne pas remplir le disque.
    mkdir -p /etc/systemd/journald.conf.d
    printf '[Journal]\nSystemMaxUse=300M\n' > /etc/systemd/journald.conf.d/station-sdr.conf
    systemctl restart systemd-journald
    echo "Mise en veille désactivée, couvercle ignoré, redémarrage auto si blocage."
}

step "Compte de service $STATION_USER" station_user
step "Paquets de base" base_packages
step "Clé RTL-SDR : pilote TV désactivé" dvb_blacklist
step "PC allumé en continu (pas de veille)" pc_always_on
step "Docker" docker_pkg
step "Direwolf (configuration de base)" direwolf_base
step "ADS-B (readsb + tar1090)" adsb
step "Service de bascule de la clé" run_remote install_sdr_switch.sh
step "Surveillance et notifications" run_remote install_station_monitor.sh "$REF"
step "Météo METAR et API des services" run_remote install_meteo_services.sh "$REF"
step "API APRS (Direwolf)" aprs_api
step "AIS (AIS-catcher)" run_remote install_ais.sh
step "Capteurs 433, APRS ISS, veille 121,5" run_remote install_extras.sh "$REF"
step "Balises 406 MHz (compilation)" run_remote install_beacon406.sh "$REF"
step "POCSAG" run_remote install_pocsag.sh "$REF"
step "Satellites Meteor-M, SSTV, bruit radio" run_remote install_meteor.sh "$REF"
step "Radiosondes (Docker)" run_remote install_radiosonde.sh "$REF"
step "OpenWebRX (Docker)" openwebrx
step "SvxLink (paquet)" svxlink_pkg
step "Restauration de la sauvegarde" restore_backup
step "SvxLink : API d'activité" run_remote install_svxlink_api.sh "$REF"
step "SvxLink : voix française" run_remote install_svxlink_fr.sh
step "Winlink (Pat)" run_remote install_winlink.sh
# SvxLink sans carte son réglée tournerait en boucle d'erreurs : on l'arrête
# jusqu'au réglage de la carte son (il sera relancé par « systemctl enable --now svxlink »).
if systemctl cat svxlink.service >/dev/null 2>&1 && ! systemctl is-active --quiet svxlink; then
    systemctl disable --now svxlink >/dev/null 2>&1
    echo "SvxLink arrêté en attendant le réglage de la carte son."
fi
# Mise à jour depuis l'appli : la bascule note la version installée.
mkdir -p /var/lib/sdr-switch && echo "$REF" > /var/lib/sdr-switch/pi_version
systemctl daemon-reload
systemctl restart sdr-switch.service station-monitor.service 2>/dev/null

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "=================== Bilan"
for s in "${OK[@]}"; do echo "  OK     $s"; done
for s in "${KO[@]}"; do echo "  ÉCHEC  $s"; done
cat <<FIN

Adresse de cette station : ${IP:-inconnue}
Dans l'appli STATION-SDR : Réglages → adresse du Pi = ${IP:-<adresse du PC>}
(ou réservez l'ancienne adresse du Pi pour ce PC dans la Freebox).

SvxLink : sur un PC, la carte son n'est pas celle du Pi : réglez-la dans
/etc/svxlink/svxlink.conf (AUDIO_DEV) avant de l'utiliser.
Écran Nextion : non installé (prévu pour le port série du Pi).
Journal complet de l'installation : $LOG
Redémarrez ensuite le PC : sudo reboot
FIN
