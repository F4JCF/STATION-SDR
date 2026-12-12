# STATION-SDR

Tableau de bord Windows pour le Raspberry Pi multi-fonctions **F4JCF-SDR-STATION**
(ADS-B, météo locale, services système, récepteurs SDR).

## Fonctionnalités

- **Météo** — relevé local (`meteo_local.py`, port 5001), carte avec calque
  radar pluie en direct au choix, via l'API publique et gratuite
  [RainViewer](https://www.rainviewer.com/), sans clé requise — nécessite
  une connexion Internet sur le PC ; le zoom de la carte est
  automatiquement réduit pendant l'affichage du radar (RainViewer ne
  documente ses tuiles que jusqu'au zoom 7)
- **Vignette « Météo du moment »** sur l'accueil — température, ressenti, humidité,
  point de rosée, vent (rose + rafales), pluie du jour, pression avec tendance
  3 h et courbe 24 h, UV, rayonnement, min/max du jour, pour la position de la
  station active, via l'API publique et gratuite [Open-Meteo](https://open-meteo.com)
  (sans clé, valeurs de modèle rafraîchies toutes les 10 min). Affichable ou
  masquable par le menu STATION-SDR ; un clic ouvre la page Météo
- **Trafic aérien (ADS-B)** — liste des avions détectés (`readsb`/`tar1090`, port 8504),
  carte interactive avec icônes orientées/colorées par altitude, traînées de
  vol, recherche par indicatif/hex, et fiche détaillée au clic façon
  tar1090 : vitesse sol (kt/km-h), altitude baro./géo., vitesse verticale,
  cap, position, distance à la station, source (ADS-B/MLAT/TIS-B), RSSI,
  messages, ancienneté, squawk, plus compagnie, type d'appareil,
  immatriculation et photo via les services publics
  [hexdb.io](https://hexdb.io) et [planespotters.net](https://www.planespotters.net) —
  nécessite une connexion Internet sur le PC qui fait tourner l'application
- **Services** — état des services système : AIS, Direwolf, météo locale, OpenWebRX,
  readsb, gestionnaire SDR, SvxLink (`station_api.py`, port 5003)
- **Récepteurs SDR** — quel récepteur est utilisé par quelle fonction
  (`sdr_manager.py`, port 5002)
- **APRS** — stations entendues (position, distance/direction, commentaire)
  décodées depuis le flux KISS de Direwolf (`aprs_api.py`, port 5004 — voir
  ci-dessous pour le déployer sur le Pi) + état du service avec redémarrage
- **AIS** et **SvxLink** — pages informatives avec statut (en cours/arrêté,
  remonté automatiquement depuis `station_api.py` si le service est présent
  dans sa réponse) ; liste détaillée (navires AIS, activité SvxLink) non
  disponible pour l'instant faute d'API dédiée côté Pi
- **Winlink** — module informatif : non installé sur le Raspberry pour
  l'instant
- **OpenWebRX** — vignette qui ouvre directement l'interface web OpenWebRX
  du Pi dans le navigateur par défaut (port configurable dans Paramètres)
- Écran d'accueil en vignettes avec pictogramme par module, et menu
  **Modules** (barre de menus) listant tous les modules pour y accéder
  directement sans repasser par l'accueil
- **Mise à jour automatique** — au démarrage, l'application vérifie s'il existe
  une version plus récente sur GitHub (Releases), propose de l'installer et,
  une fois le téléchargement terminé, **se ferme puis se relance
  automatiquement** avec la nouvelle version (aucune action manuelle requise)

Écran d'accueil en vignettes cliquables, une par module. Rafraîchissement
automatique toutes les 15 secondes (réglable).

## Déployer le module APRS sur le Raspberry Pi

Le dossier `raspberry/` contient le service à installer sur
**F4JCF-SDR-STATION** pour que l'onglet APRS affiche les stations
réellement entendues par Direwolf (sans ça, l'onglet affiche juste l'état
du service Direwolf, sans liste de stations) :

1. Copier les deux fichiers sur le Pi (remplacer `F4JCF-SDR-STATION` par
   son IP si besoin) :
   ```
   scp raspberry/aprs_api.py f4jcf@F4JCF-SDR-STATION:/home/f4jcf/
   scp raspberry/aprs-api.service f4jcf@F4JCF-SDR-STATION:/tmp/
   ```
2. Se connecter en SSH sur le Pi, installer Flask si nécessaire, puis
   installer et démarrer le service :
   ```
   pip3 install flask --break-system-packages   # si pas déjà installé
   sudo mv /tmp/aprs-api.service /etc/systemd/system/aprs-api.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now aprs-api
   sudo systemctl status aprs-api
   ```
3. Vérifier que ça décode bien quelque chose :
   ```
   curl http://localhost:5004/api/aprs/health
   curl http://localhost:5004/api/aprs/stations
   ```

Par défaut, `aprs_api.py` se connecte au port KISS TCP `8001` de Direwolf
en local (`127.0.0.1`). Si votre `direwolf.conf` utilise un autre port
(ligne `KISSPORT`), ajuster la variable d'environnement
`DIREWOLF_KISS_PORT` dans `aprs-api.service` avant de l'installer.

Le décodeur reconnaît les paquets de position APRS au format
non-compressé (le plus courant). Les formats Mic-E et position compressée
ne sont pas décodés pour l'instant : ces stations apparaîtront comme
entendues mais sans position sur la carte.

## Installation

1. Télécharger `STATION-SDR_Installation-x.y.z.exe` depuis les
   [Releases](https://github.com/F4JCF/STATION-SDR/releases) du dépôt,
   le lancer et laisser cochée la case « Créer une icône sur le Bureau ».
   L'installation se fait sans droits administrateur, dans
   `%LOCALAPPDATA%\Programs\STATION-SDR`, avec un raccourci dans le menu
   Démarrer et une désinstallation dans les Paramètres Windows.
   (`STATION-SDR.exe` seul reste disponible pour une utilisation sans
   installation.) Aucune installation de Python n'est nécessaire.
2. Lancer STATION-SDR depuis l'icône du Bureau.
3. Dans le menu **STATION-SDR → Paramètres**, vérifier/ajuster :
   - l'adresse IP du Raspberry Pi (par défaut `192.168.1.229`)
   - (optionnel) un jeton GitHub personnel, voir ci-dessous

## Mise à jour automatique

Le dépôt `F4JCF/STATION-SDR` est **public** : la vérification et le
téléchargement des mises à jour fonctionnent sans jeton GitHub. Le champ
**Paramètres → Jeton GitHub** ne reste utile que si le dépôt redevenait
privé un jour.

Au démarrage, l'application compare sa version à la dernière release
GitHub ; si une nouvelle version existe, elle propose de l'installer, puis
se ferme et se relance automatiquement une fois le téléchargement terminé.

### En cas d'échec du redémarrage automatique

Le remplacement du fichier `.exe` se fait via un petit script qui attend la
fermeture de l'application puis déplace le nouveau fichier en place
(plusieurs tentatives si un antivirus retient momentanément le fichier). Si
ça échoue malgré tout :

- un fichier journal détaillé est écrit dans
  `%TEMP%\station_sdr_update.log` ;
- l'application affiche un avertissement au démarrage suivant si le
  remplacement a échoué, avec un lien vers ce journal ;
- en attendant, on peut toujours télécharger et remplacer
  `STATION-SDR.exe` manuellement depuis les
  [Releases](https://github.com/F4JCF/STATION-SDR/releases/latest).

Autre cas possible : la fenêtre s'ouvre puis se referme aussitôt juste
après un redémarrage automatique (nouvelle version qui plante dès le
démarrage, ou une erreur imprévue pendant l'utilisation). Comme
l'exécutable est compilé en mode `--windowed` (sans console), ce genre
d'erreur serait normalement totalement invisible. Pour éviter ça,
l'application :

- enregistre toute erreur de ce type dans
  `%TEMP%\station_sdr_crash.log` ;
- affiche une boîte de dialogue d'erreur au moment du plantage si
  possible, et sinon le signale automatiquement au prochain démarrage
  réussi (une seule fois).

## Publier une nouvelle version (pour le mainteneur)

Entièrement automatique — une seule étape :

1. Mettre à jour `__version__` dans `station_sdr/version.py`, committer et
   pousser sur `main`.

Le commit déclenche `.github/workflows/tag-on-version.yml`, qui crée et
pousse automatiquement le tag `vX.Y.Z` correspondant. Ce tag déclenche à son
tour `.github/workflows/build.yml`, qui compile `STATION-SDR.exe` avec
PyInstaller et publie une Release GitHub avec l'exécutable en pièce jointe.
Aucune action manuelle sur github.com n'est nécessaire.

## Développement local

```
pip install -r requirements.txt
python run.py
```

## Licence

MIT — voir [LICENSE](LICENSE).

## Clé SDR unique : bascule automatique entre modules

Avec une seule clé RTL-SDR, ouvrir un module dans l'appli (Trafic aérien,
AIS, APRS, OpenWebRX) arrête le module précédent et donne la clé au
nouveau. Côté Pi, installation en une commande :

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_sdr_switch.sh | sudo bash
```

Le script installe `sdr_switch.py` (port 5006), fait recevoir à Direwolf
le son de `rtl_fm` sur 144,800 MHz (sauvegarde : `/etc/direwolf.conf.avant-sdr`)
et désactive le démarrage automatique des modules : au boot, c'est le
dernier module choisi qui reprend la clé.

## SvxLink : activité en direct

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_svxlink_api.sh | sudo bash
```

Installe `svxlink_api.py` (port 5007), qui suit `/var/log/svxlink` : émission,
squelch, module actif, stations EchoLink connectées, journal d'activité et
avertissements (saturation audio, annonces vocales manquantes).

## Winlink (Pat)

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_winlink.sh | sudo bash
```

Installe Pat (client Winlink, paquet officiel), configure l'indicatif et le
locator, ouvre son interface web et son API sur le port 8080 (réseau local).
Le mot de passe Winlink se saisit dans Pat (navigateur → Settings), jamais
dans STATION-SDR.

## Surveillance : statistiques, notifications, vigilance

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_station_monitor.sh | sudo bash
```

Installe `station_monitor.py` (port 5008) : historique 30 jours (SQLite),
polaires de portée ADS-B / AIS, notifications ntfy / e-mail des événements
de sécurité, vigilance Météo-France (clé API gratuite à saisir dans l'appli).
Met aussi à jour `sdr_switch.py` (redémarrage / arrêt du Pi, journaux,
sauvegarde des configurations, mode « clé arrêtée »).

## Balises de détresse 406 MHz (SATER)

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_beacon406.sh | sudo bash
```

Compile le décodeur dec406 (Fabrice Morel, MIT) pour RTL-SDR et installe
`beacon406_api.py` (port 5009). Le module « Balise 406 » s'ajoute à la
bascule de clé SDR : ouvrir la page « Balises de détresse » écoute
406,0–406,1 MHz et décode les balises 1G et 2G (ELT, EPIRB, PLB, essais).
Écoute seule : rien n'est émis.

## Capteurs 433 MHz et APRS via l'ISS

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_extras.sh | sudo bash
```

Installe rtl_433 (paquet Debian) et `rtl433_api.py` (port 5010), ainsi que
`direwolf-iss.service` (APRS sur 145,825 MHz, même port KISS que l'APRS
144,800). Deux nouveaux modules dans la bascule de clé : « Capteurs 433 »
et « APRS ISS ». Les passages de satellites sont calculés par l'appli
(SGP4, éléments CelesTrak) ; elle peut basculer seule sur l'ISS pendant
ses passages. L'iGate LoRa F4JCF-10 est lu directement depuis le PC
(`received-packets.json`, `stations.json`).

## Veille 121,5 MHz et goniométrie (SATER)

La même commande `install_extras.sh` installe `elt121_api.py` (port 5011) :
écoute AM du 121,5 MHz (ou 243 MHz) par rtl_fm, reconnaissance de la
sirène des balises (tonalité balayée 1600 → 300 Hz, 2 à 4 fois par
seconde), niveau au-dessus du bruit, enregistrements audio des détections.
Dans l'appli, la vignette « Balises de détresse » a trois onglets :
406 MHz, 121,5 MHz et Goniométrie (relèvements des équipes, tracé sur la
carte, zone probable, compte rendu à copier).

## Station sur un PC Linux Mint (à la place du Raspberry Pi)

Toute la partie « station » (ce qui tourne habituellement sur le Pi) peut
être installée sur un PC dédié, allumé en continu, sous **Linux Mint 22**
(ou Ubuntu 24.04 / Debian 12), avec les mêmes modules : ADS-B, AIS, APRS VHF
et ISS, balises 406 MHz, veille 121,5 MHz, POCSAG, capteurs 433/868 MHz,
radiosondes, satellites Meteor-M / SSTV, OpenWebRX, SvxLink, Winlink,
météo METAR et surveillance.

1. Brancher la clé RTL-SDR sur le PC.
2. (Conseillé) Copier sur le PC la dernière sauvegarde faite par l'appli
   (`Documents\STATION-SDR\Sauvegardes\station-sdr-config-….tar.gz`).
3. Ouvrir un terminal et lancer (remplacer `vX.Y.Z` par la dernière version) :

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/vX.Y.Z/linux-pc/install_station_mint.sh \
     | sudo bash -s vX.Y.Z ~/station-sdr-config-AAAAMMJJ-HHMM.tar.gz
```

Sans sauvegarde, ne pas mettre le dernier argument. Durée : 30 à 60 minutes.
Un bilan s'affiche à la fin ; le journal complet est dans
`/var/log/station-sdr-install.log`. Redémarrer ensuite le PC.

Le script crée un compte de service `f4jcf` s'il n'existe pas, désactive la
mise en veille (et l'effet du couvercle sur un portable), installe le serveur
SSH, et fait démarrer la station avec le PC. Dans l'appli, mettre l'adresse
du PC à la place de celle du Pi (ou réserver l'ancienne adresse du Pi pour ce
PC dans la Freebox). Différences avec le Pi : la carte son de SvxLink est à
régler (`AUDIO_DEV` dans `/etc/svxlink/svxlink.conf`, SvxLink reste arrêté
jusque-là), l'écran Nextion n'est pas pris en charge, l'indicateur
« Alimentation » (sous-tension du Pi) affiche « — ».

## Linux

Chaque version publie aussi un exécutable Linux prêt à lancer (aucune
installation de Python) :

- `STATION-SDR-linux-x86_64` : PC (Ubuntu, Mint, Debian…) ;
- `STATION-SDR-linux-arm64` : Raspberry Pi OS 64 bits avec bureau, autres cartes ARM 64 bits.

```
chmod +x STATION-SDR-linux-x86_64
./STATION-SDR-linux-x86_64
```

Ranger d'abord le fichier dans un dossier où il restera (ex. `~/Applications`).
Au premier lancement, une icône « STATION-SDR » est posée sur le Bureau et
ajoutée au menu des applications (une icône supprimée n'est pas recréée). Réglages dans `~/.config/STATION-SDR`. La mise à jour
automatique remplace le fichier sur place. Son des alertes et des
enregistrements : `paplay` (PulseAudio / PipeWire) ou `aplay`.

## POCSAG (radiomessagerie)

```
curl -fsSL https://raw.githubusercontent.com/F4JCF/STATION-SDR/main/raspberry/install_pocsag.sh | sudo bash
```

Installe multimon-ng et le service POCSAG (port 5012) : écoute FM par rtl_fm,
décodage POCSAG 512 / 1200 / 2400 bauds. Fréquence par défaut : DAPNET
439,9875 MHz (radiomessagerie radioamateur). Alerte (appli et téléphone)
quand un message contient l'indicatif ou un mot surveillé. Les messages
restent en mémoire sur le Pi.

## Maintenance depuis l'appli

- **Santé du Pi → « Modules du Pi… »** : installation des modules en un clic
  (le script du dépôt tourne dans une unité systemd à part, journal affiché).
- **Chien de garde de la clé** : toutes les minutes, relance du module tombé ;
  réinitialisation USB de la clé après 3 échecs ; interventions listées.
- **Sauvegarde automatique** chaque semaine dans Documents\STATION-SDR\Sauvegardes
  (8 conservées), avec un inventaire du Pi (`INVENTAIRE.txt`).
- `protect_sd.sh` : journaux en mémoire, pas d'échange sur la carte, noatime,
  /tmp en mémoire, chien de garde matériel.
- `reinstall_station.sh vX.Y.Z sauvegarde.tar.gz` : reconstruit la station sur une
  carte SD neuve puis remet la configuration.

## Partage, radiosondes, missions

- **Partage vers les réseaux** (Santé du Pi) : readsb envoie aux agrégateurs choisis
  (ADS-B Exchange, adsb.lol, airplanes.live) ; AIS-catcher vers aiscatcher.org et
  sorties UDP (AISHub, MarineTraffic) ; Direwolf en iGate réception seule (APRS-IS).
- **Radiosondes** : radiosonde_auto_rx (Project Horus) en conteneur Docker, piloté
  par la bascule ; la vignette affiche sondes, trajectoires et alerte de descente proche.
- **Mission / Exercice** : journal horodaté automatique (détections, relèvements,
  alertes, bascules) et notes ; compte rendu HTML imprimable avec carte, zone
  probable, relèvements, détections et journal (Documents\STATION-SDR\Missions).

## Images satellites Meteor-M

Module installé depuis « Modules du Pi… » : compilation de meteor_demod et
meteor_decode (dbdexter-dev), service `meteor-api` (port 5013) qui calcule les
passages de Meteor-M N2-3 et N2-4 (SGP4, éléments CelesTrak), prend la clé
pendant les passages assez hauts (mode « meteor », réception rtl_sdr →
meteor_demod OQPSK 72k → meteor_decode, en direct), puis rend la clé au module
précédent. Images PNG (redressées selon le sens du passage) et vignettes dans
/var/lib/meteor/images (40 conservées), affichées par la vignette « Images satellites ».

### SSTV de l'ISS (événements ARISS)

Même service : pendant un événement ARISS (case « toujours » ou date de fin),
chaque passage de l'ISS assez haut est enregistré (rtl_fm FM 145,800 MHz,
11 025 Hz, en RAM) puis décodé au coucher par `sstv_decode.py` (modes PD90,
PD120, PD160, PD180, PD240, PD290 ; en-tête VIS ou, à défaut, tops de synchro :
une image prise en cours est décodée aussi). Images rangées avec les Meteor
(40 conservées), filtre « SSTV ISS » dans la galerie.

### Bruit radio

Chaque nuit (03:30 par défaut) ou sur demande, le service prend la clé deux
minutes et mesure le bruit de fond (`rtl_power`, gain fixe 30 dB) sur 118-137,
144-146, 156-163, 400-406, 430-440 et 1088-1092 MHz : médiane et 90e centile,
historique dans /var/lib/meteor/noise.json. Fenêtre « Bruit radio… » (pages
Images satellites et Statistiques) : courbes et écart à la médiane des 30 jours.

## Stations météo 433 / 868 MHz → APRS-WX

Page Météo, carte « Stations météo 433 / 868 MHz » : rtl_433 décode les stations
météo domestiques du voisinage (Oregon, LaCrosse, Bresser, Fine Offset…). Cases
« Bandes écoutées » : 433,92 MHz et/ou 868,3 MHz ; avec les deux, rtl_433
alterne toutes les 30 s (`-H 30`), réglage dans `/var/lib/rtl433/bands.json`
(POST `/api/wx/bands` sur station_monitor ; rtl433_api relance rtl_433 tout
seul). Bouton « Voisinage (N) » : tableau de toutes les stations reçues (bande,
température, humidité, vent, pluie, pile, signal) ; double-clic pour choisir la
sienne. Seule la station choisie peut être publiée. Si la publication est activée, `station_monitor` envoie toutes les
10 min un paquet météo APRS (`F4JCF-13`, position de la station) sur APRS-IS
(rotate.aprs2.net:14580), uniquement si les valeurs ont moins de 30 min.

## Messages APRS (APRS-IS)

Page APRS, bouton « Messages APRS… » : messagerie texte par Internet (aucune
émission radio), indicatif réglable (F4JCF par défaut, jamais F4JCF-1 ni
F4JCF-10), accusés de réception et réémissions (30 s, 1, 2, 4 min), historique
local (aprs_messages.json dans le dossier de configuration).

## Plusieurs stations

Puce « Station : … ▾ » du bandeau : bascule entre profils (adresse du Pi, iGate
LoRa, position) ; « Gérer les stations… » pour en ajouter (Pi emporté en mission).

## Envoi du compte rendu de mission

Bouton « Envoyer… » de la page Mission : le Pi (`station_monitor`,
POST /api/monitor/send_document) envoie le compte rendu HTML en pièce jointe par
e-mail (SMTP configuré + destinataires supplémentaires) et/ou sur le téléphone
par ntfy (résumé + fichier, case à décocher pour une mission sensible).

## Écoute à distance (téléphone)

Tableau de bord du téléphone (`http://192.168.1.229:5008/`, à la maison ou par
le VPN), carte « Écoute à distance » : choix d'une fréquence (FM ou AM) et
écoute en direct dans le navigateur. La clé passe sur le module « ecoute »
(service `listen`, port 5014, son WAV 16 kHz) et revient seule au module
précédent 5 min après le dernier auditeur. Pendant la veille 121,5 MHz, le
bouton « Écouter la veille » diffuse le son du module elt121 sans interrompre
la détection (`/api/elt121/stream.wav`).

## Spots HF (PSKReporter)

Vignette « Spots HF » : qui entend vos émissions (VarAC, FT8, WSPR…) et celles
des indicatifs suivis, ou ce qu'ils entendent, sur 1 h / 6 h / 24 h, avec carte
et distances. Interrogation de PSKReporter au plus toutes les 5 minutes.

## Écran Nextion

Module « Écran Nextion » (Modules du Pi…) : service `nextion-station` qui dessine
directement sur l'écran (aucune modification du projet Nextion) : station,
alertes, passages de satellites ; un appui change d'écran. Remplace
`nextion-bridge` (désactivé, réversible). Réglages : /etc/nextion-station.json.

## Foudre

Page Météo, case « ⚡ Foudre » : impacts en temps réel (Blitzortung.org, usage
privé) sur la carte, distance du plus proche, alerte quand un impact tombe à
moins de N km (25 par défaut).

## WEFAX (cartes météo HF)

Vignette « WEFAX ». Sur le PC : le son du FT-991A (carte son USB) est décodé
en direct (`station_sdr/wefax.py` : porteuse 1900 Hz, noir 1500 / blanc 2300 Hz,
IOC 576, 120 lignes/min, tonalités de départ 300 Hz et d'arrêt 450 Hz, phasage
pour caler les lignes et corriger la dérive de la carte son) ; « Régler la
radio » envoie la fréquence (USB 1,9 kHz sous la fréquence publiée) par CAT.
Cartes dans Documents/STATION-SDR/Wefax, redressables à la main. Sur le Pi
(convertisseur HF requis) : créneaux quotidiens dans meteor_api (tâche
« wefax », rtl_fm USB avec le décalage du convertisseur), décodage au
coucher du créneau par /usr/local/bin/wefax_decode.py.

Par Internet, sans radio : bouton « Télécharger la dernière carte » (et case
« Automatique », vérification toutes les heures). L'analyse en surface
Atlantique Nord – Europe du DWD (`ana_bwkman_dwdna`, la même que le fax de
Hambourg) est prise sur https://opendata.dwd.de/weather/charts/analysis/ et
rangée avec les autres cartes (fichiers `DWD_AAAAMMJJ-HHMM.png`, 12 gardées).
