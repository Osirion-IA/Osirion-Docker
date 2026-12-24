# Déploiement d'Osirion — serveur de production

Guide d'exploitation du serveur qui sert **https://osirion.qwipercloud.com**. Il
décrit l'architecture en place, l'installation complète d'une machine, les mises
à jour courantes, et les pièges déjà rencontrés.

> **Aucun secret dans ce document ni dans le dépôt.** Les identifiants (mots de
> passe, clés, IP du serveur) vivent dans le `.env` du serveur et sur la machine
> de déploiement (`~/.ssh/config`, copie privée du `.env`). Voir [§ Secrets](#secrets).

---

## 1. Architecture

```
                 HTTPS (443)                       boucle locale du serveur
Navigateur ──► Cloudflare ──► Caddy :443 ─┬─ /          → frontend  127.0.0.1:3000 (Next.js)
               (proxy, TLS)   (TLS origine,├─ /core/*    → core      127.0.0.1:5000 (API + Socket.IO)
                               Let's Encrypt)└─ /webrtc/*  → mediamtx  127.0.0.1:8889 (signalisation WHEP)

Navigateur ◄──── média vidéo WebRTC (ICE, UDP/TCP 8189, IP publique) ──── mediamtx
                 (direct, NE passe PAS par Cloudflare)

réseau Docker interne : frontend → backend :8000 → db (PostgreSQL)
                        core → backend ; core → mediamtx (RTSP 8554, API 9997)
sortant               : backend / core → passerelle HikCentral ; backend → SMTP
```

- **Un seul point d'entrée : le domaine.** Cloudflare (proxy activé) ne relaie
  ni le 5000 ni le 8889 : tout passe par le 443, sous des préfixes de chemin que
  Caddy retire. Le frontend le sait : servi sans port explicite, il vise `/core`
  et `/webrtc` (`app/lib/publicUrls.js`, « mode passerelle ») ; servi sur `:3000`
  (LAN, développement), il garde l'accès direct aux ports 5000/8889.
- **Le média ne passe pas par Cloudflare** : seule la négociation WHEP y transite,
  les images vont du serveur au navigateur en UDP 8189 (TCP 8189 en repli).
- **Pas de GPU** : surcharge `docker-compose.cpu.yml` (torch CPU, YOLO sur CPU).

### Fichiers propres au serveur (dans le dépôt)

| Fichier | Rôle |
|---|---|
| `docker-compose.server.yml` | Surcharge serveur : frontend, core et backend publiés sur `127.0.0.1` seulement ; backend sans rechargement à chaud ; MediaMTX épinglé (1.19.2) et configuré par `mediamtx.server.yml` ; service `caddy`. |
| `mediamtx.server.yml` | MediaMTX durci : API limitée à la boucle locale et aux réseaux Docker, publication réservée aux relais locaux **avec l'identifiant `relais`** (mot de passe `MEDIAMTX_PUBLISH_PASS` du `.env`), lecture réservée à Caddy et au Core, aucun chemin hors de ceux créés par le Core (pas de `all_others`), RTSP en TCP seul, WHEP sur `127.0.0.1:8889`, MoQ coupé, journal sur stdout. |
| `Caddyfile.server` | En-tête HTTPS du serveur : domaine, certificat, proxys de confiance = plages Cloudflare. Importe `Caddyfile.commun`. |
| `Caddyfile.commun` | Routes communes au serveur et au LAN : `/core` et `/webrtc` derrière le contrôle d'accès (`forward_auth` → backend `/auth/gateway`, liste blanche par rôle dans `app/services/gateway_policy.py`), interface sur `/`. |
| `deploy/server.env.example` | Modèle du `.env` serveur, sans aucun secret. |
| `deploy/backup-db.sh` | Sauvegarde quotidienne de la base (cron). |

Commande compose utilisée partout ci-dessous (sur le serveur, dans `/opt/osirion`) :

```bash
C="docker compose -f docker-compose.yml -f docker-compose.cpu.yml -f docker-compose.server.yml"
```

---

## 2. Le serveur

- Hébergeur LWS, **conteneur LXC** (pas une VM) sous Ubuntu 24.04 ; quota de
  6 vCPU (Xeon E5-2660 v4 à 2,0 GHz), 12 Go de RAM, 196 Go de disque, sans GPU.
  Docker y fonctionne (imbrication activée chez l'hébergeur).
- Accès SSH **par clé uniquement**, depuis la machine de déploiement :
  - `ssh osirion-vps-app` → utilisateur de service `osirion` (groupe `docker`,
    mot de passe verrouillé, propriétaire de `/opt/osirion`) : **tous les
    déploiements** ;
  - `ssh osirion-vps` → `root`, pour la machine seulement (paquets, pare-feu).
  Les deux alias, l'IP et la clé (`~/.ssh/osirion_vps`) sont dans `~/.ssh/config`
  de la machine de déploiement, pas ici.
- Mises à jour de sécurité Ubuntu automatiques (`unattended-upgrades`, origines
  Ubuntu seulement : Docker n'est pas mis à jour à l'improviste, aucun
  redémarrage automatique).
- Le pare-feu du panneau LWS est **désactivé** : **ufw est la seule barrière**
  (§ 5). Ne jamais le désactiver.
- `/opt/osirion/DEPLOYED_VERSION` indique le commit déployé : à tenir à jour.

---

## 3. Installation complète d'une machine

### 3.1 Système (en root)

```bash
apt-get update && apt-get install -y ca-certificates curl ufw unattended-upgrades rsync
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
docker run --rm hello-world          # en LXC : vérifie que l'imbrication est active

useradd -m -s /bin/bash osirion && usermod -aG docker osirion && passwd -l osirion
install -d -m 700 -o osirion -g osirion /home/osirion/.ssh   # y déposer la clé publique (authorized_keys)
install -d -m 750 -o osirion -g osirion /opt/osirion /opt/osirion/backups
```

Puis le pare-feu (§ 5) — **SSH autorisé avant d'activer ufw**.

### 3.2 Code (depuis la machine de déploiement)

On déploie un **commit**, pas un dossier de travail : `git archive` n'embarque
que le contenu versionné. Rien n'est à ajouter à la main : le backend n'a plus de
modèle, et les modèles YOLO du Core sont téléchargés au build.

```bash
COMMIT=$(git rev-parse --short HEAD)
git archive --format=tar HEAD -o /tmp/osirion-$COMMIT.tar
gzip -f /tmp/osirion-$COMMIT.tar
scp /tmp/osirion-$COMMIT.tar.gz osirion-vps-app:/opt/osirion/
ssh osirion-vps-app "cd /opt/osirion && tar -xzf osirion-$COMMIT.tar.gz && rm osirion-$COMMIT.tar.gz \
  && echo '$COMMIT — déployé le $(date +%F)' > DEPLOYED_VERSION"
```

### 3.3 Secrets

Copier `deploy/server.env.example` en `/opt/osirion/.env`, remplir chaque `<…>`,
puis `chmod 600 .env`. Garder une copie du `.env` **hors du serveur et hors du
dépôt** (gestionnaire de mots de passe ou dossier privé) : la perte du serveur
précédent a emporté son `.env`, donc sa `FERNET_KEY`. Voir [§ Secrets](#secrets).

### 3.4 Images et base

```bash
cd /opt/osirion && $C config --quiet          # la configuration fusionnée est valide
$C pull db mediamtx && $C build               # ~10 min (torch CPU du Core, build Next.js)
$C up -d db backend                           # le backend applique les migrations alembic
docker exec osirion-backend sh -c "cd /app && alembic current"   # doit finir par (head)
```

**Restaurer une configuration sauvegardée** (caméras, groupes, zones, régimes,
règles, comptes) : le dump « config seule » ne contient que 9 tables. Le
restaurer tel quel laisserait le schéma incomplet ; on laisse donc les
migrations créer le schéma, puis on n'injecte que les **données** :

```bash
# Sur la machine de déploiement : extraire les lignes du dump.
DUMP=osirion-config-seule-AAAAMMJJ-HHMMSS.sql
{
  echo "BEGIN;"
  echo "SET session_replication_role = replica;"   # l'ordre des COPY ne suit pas les clés étrangères
  echo 'TRUNCATE public.camera_group_link, public.zone, public.rule, public.camera, public.cameragroup, public.work_schedule, public.notification_config, public."user" RESTART IDENTITY CASCADE;'
  awk '/^COPY public\./ && !/alembic_version/ {p=1} p {print} /^\\\.$/ {p=0}' "$DUMP"
  grep -E "^SELECT pg_catalog.setval" "$DUMP"
  echo "SET session_replication_role = origin;"
  echo "COMMIT;"
} > restore_config.sql
scp restore_config.sql osirion-vps-app:/opt/osirion/backups/

# Sur le serveur : backend ARRÊTÉ (sa synchro HikCentral écrit dans `camera`).
docker stop osirion-backend
docker exec -i osirion-db psql -U postgres -d Osirion-AI -v ON_ERROR_STOP=1 < backups/restore_config.sql
rm backups/restore_config.sql
```

⚠ `docker exec` **avec `-i`** : sans lui, psql reçoit une entrée vide et sort
sans rien faire, silencieusement. Vérifier les comptages ensuite.

### 3.5 Démarrage

```bash
$C up -d       # le Core attend un backend sain ; Caddy obtient le certificat tout seul
$C ps          # tout « healthy » (mediamtx et caddy n'ont pas de sonde)
```

Le certificat Let's Encrypt s'obtient par le défi **HTTP-01** : Cloudflare relaie
`/.well-known/acme-challenge/` en HTTP vers l'origine sans rediriger (vérifié).
Le défi TLS-ALPN est désactivé dans `Caddyfile.server` (impossible derrière
Cloudflare, qui termine le TLS). Renouvellement automatique.

Côté Cloudflare : enregistrement `osirion` **proxifié** (nuage orange) vers l'IP
du serveur, mode SSL/TLS « Full (strict) ».

### 3.6 Sauvegardes

```bash
cp deploy/backup-db.sh /opt/osirion/backup-db.sh && chmod 750 /opt/osirion/backup-db.sh
( crontab -l 2>/dev/null; echo "15 3 * * * /opt/osirion/backup-db.sh >> /opt/osirion/backups/backup.log 2>&1" ) | crontab -
/opt/osirion/backup-db.sh                     # première sauvegarde immédiate
```

Voir § 6 pour la restauration et le rapatriement.

---

## 4. Mises à jour courantes

Toujours partir d'un commit propre, puis mettre à jour `DEPLOYED_VERSION`.

| Ce qui change | Comment le déployer |
|---|---|
| **Backend** (Python) | `rsync -rc --delete --exclude __pycache__` de `app/`, `scripts/`, `alembic/` vers les mêmes chemins sous `/opt/osirion/Osirion-backend-main/Osirion-backend-main/` (`-c` : seuls les fichiers dont le contenu change sont touchés), **puis toujours** `docker restart osirion-backend`. Pas de rechargement à chaud en production (`UVICORN_RELOAD=false`, `docker-compose.server.yml`) : le redémarrage applique les migrations alembic PUIS démarre uvicorn. Vérifier ensuite `alembic current` s'il y avait une migration. |
| **Core** (Python) | Même principe pour `config/ core/ services/ utils/ person_detection.py main_refactored.py`, puis `docker restart osirion-core` (pas de rechargement automatique, volontairement). |
| **Frontend** | `rsync -a --delete` de `app/` et `public/` (+ fichiers de config modifiés), puis `$C build frontend && $C up -d --no-deps --force-recreate frontend`. Le frontend n'est PAS monté en volume : sans rebuild, rien ne change. `--no-deps` évite de reconstruire le backend. |
| **Dépendances** (`requirements*.txt`, `package*.json`) | Rebuild de l'image concernée : `$C build <service> && $C up -d <service>`. |
| **`.env`** | `$C up -d` (RECRÉE les conteneurs touchés). Un `docker restart` garde l'ancien environnement. |
| **`Caddyfile.server`**, **`Caddyfile.commun`** | Réécrire le fichier **en place** (`ssh … "cat > fichier" < fichier`, sinon le conteneur garde l'ancien contenu : montage d'un fichier seul), puis `docker exec osirion-caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile`. |
| **`mediamtx.server.yml`** | Réécrire en place, puis `docker restart osirion-mediamtx` : le Core recrée ses chemins caméra au cycle suivant (≈ 15 s). |
| **`MEDIAMTX_PUBLISH_PASS`** (`.env`) | `$C up -d mediamtx core` : les deux doivent repartir ensemble (même mot de passe des deux côtés). |
| **`docker-compose*.yml`** | `$C config --quiet`, puis `$C up -d` (global : après un changement réseau d'un service, compose peut recréer le réseau et arrêter les autres). |

---

## 5. Pare-feu (ufw)

Ouvert au public : **SSH (22)** et **ICE WebRTC (8189 tcp+udp)**. Le 80/443
n'accepte **que Cloudflare** : personne ne peut contourner le proxy en visant
l'IP. RTSP interne (8554) et API MediaMTX (9997) : réseaux Docker seulement.

```bash
ufw default deny incoming && ufw default allow outgoing
ufw allow 22/tcp comment "SSH"
ufw allow 8189 comment "MediaMTX ICE tcp+udp"
ufw allow from 172.16.0.0/12 to any port 8554 proto tcp comment "RTSP interne, conteneurs Docker"
ufw allow from 172.16.0.0/12 to any port 9997 proto tcp comment "API MediaMTX, Core uniquement"
for net in $(curl -s https://www.cloudflare.com/ips-v4) $(curl -s https://www.cloudflare.com/ips-v6); do
  ufw allow proto tcp from "$net" to any port 80,443 comment "Cloudflare -> Caddy"
done
ufw --force enable && ufw status verbose
```

- **Les ports publiés par Docker contournent ufw.** C'est pourquoi frontend,
  core et backend sont publiés sur `127.0.0.1` dans `docker-compose.server.yml`.
  Tout nouveau port publié doit l'être sur `127.0.0.1`, sauf intention explicite.
- MediaMTX et Caddy tournent en réseau hôte : leurs ports, eux, passent par ufw.
- **Si Cloudflare publie de nouvelles plages** (https://www.cloudflare.com/ips) :
  relancer la boucle ci-dessus ET mettre à jour `trusted_proxies` dans
  `Caddyfile.server`.

Contrôle depuis l'extérieur (une machine qui n'est pas Cloudflare) : seuls le 22
et le 8189 doivent répondre ; 80, 443, 3000, 5000, 8000, 8554, 8889, 9997 fermés.

---

## 6. Sauvegardes et restauration

- `deploy/backup-db.sh` (cron 03:15) : `pg_dump -Fc` dans `/opt/osirion/backups/`,
  14 jours conservés.
- **Ces copies restent sur le serveur** : les rapatrier régulièrement, sinon la
  perte du serveur emporte aussi les sauvegardes (c'est arrivé en 12/2026) :
  ```bash
  rsync -a osirion-vps-app:/opt/osirion/backups/ ~/Documents/osirion-backups/serveur/
  ```
- Restaurer une sauvegarde complète :
  ```bash
  docker stop osirion-core osirion-backend      # tous deux écrivent en continu
  docker exec -i osirion-db pg_restore -U postgres -d Osirion-AI --clean --if-exists < backups/osirion-AAAAMMJJ-HHMMSS.dump
  docker restart osirion-mediamtx && docker start osirion-backend osirion-core
  ```

---

## 7. Vérifications après déploiement

```bash
D=https://osirion.qwipercloud.com
curl -s -o /dev/null -w "%{http_code}\n" $D/                    # 200
# Contrôle d'accès de /core et /webrtc (Caddy forward_auth → backend /auth/gateway).
# Sans jeton : tout doit répondre 401. Jetons = valeur du cookie access_token
# d'une session viewer / alerts ouverte dans le navigateur (valables 30 min).
deploy/verif_acces.sh $D
OSIRION_JETON_VIEWER=… OSIRION_JETON_ALERTS=… deploy/verif_acces.sh $D
# CORS du Core, derrière la session : origine étrangère refusée (400).
curl -s -o /dev/null -w "%{http_code}\n" --cookie "access_token=$OSIRION_JETON_VIEWER" \
  -H "Origin: https://exemple.invalid" "$D/core/socket.io/?EIO=4&transport=polling"   # 400
```

Publication vidéo : seuls les relais du Core publient, avec l'identifiant `relais`.
Sur le serveur, une publication sans identifiant doit être refusée, même depuis
127.0.0.1 (l'adresse que MediaMTX voit pour Caddy) :

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST -H "Content-Type: application/sdp" \
  --data-binary x http://127.0.0.1:8889/cam1/whip        # 401 (MediaMTX en réseau hôte)
docker logs --since 5m osirion-mediamtx 2>&1 | grep -c "is publishing"                # > 0
```

Puis dans un navigateur : connexion, **Mur de caméras** (vidéo + cadres de
détection), **Santé caméras**. Sur le serveur : `$C ps`, et
`docker exec osirion-core curl -s http://host.docker.internal:9997/v3/paths/list`
pour voir les flux prêts.

---

## 8. Pièges rencontrés

- **Pare-feu en amont chez l'hébergeur** : au départ, seuls 22/80/443/8080 TCP
  atteignaient la machine (aucun UDP). Symptôme : des ports « ouverts » dans ufw
  qui ne répondent pas, et 0 paquet en `tcpdump`. Désactivé depuis le panneau LWS.
- **Cloudflare ne relaie que certains ports** (443, 2053, 2083, 2087, 2096, 8443
  en HTTPS) : d'où le passage par chemins sur le 443.
- **MoQ** est activé par défaut depuis MediaMTX 1.19 et écoute sur 8892 :
  coupé (`moq: no`). L'image MediaMTX est épinglée : le schéma de configuration
  change d'une version à l'autre.
- **L'API MediaMTX permet d'exécuter des commandes** (chemins `runOnDemand`) :
  elle ne doit jamais être joignable depuis Internet. `mediamtx.yml` (dev) l'ouvre
  à toute IP — ne jamais l'utiliser sur un serveur public.
- **LXC** : `lscpu` voit les 28 CPU de l'hôte, le quota réel est de 6 (`nproc`,
  `/sys/fs/cgroup/cpu.max`).
- **Charge CPU** : environ 0,38 vCPU par caméra (détection + transcodage
  HEVC→H.264 continu) ; 15 caméras ≈ la limite des 6 vCPU.
- **Cookie `os_role`** : il doit être effacé à la déconnexion, sinon un écran sans
  session est traité comme un poste de veille et « patiente » au lieu de revenir
  à la connexion (corrigé dans `app/api/auth/logout`).
- **Restaurer un dump partiel tel quel** laisse un schéma incomplet (§ 3.4).
- **Caddy voit tout le monde comme 127.0.0.1 pour MediaMTX** : une règle MediaMTX
  fondée sur l'adresse 127.0.0.1 (publication) s'applique donc aussi à tout ce qui
  passe par `/webrtc`. C'est le filtre `forward_auth` de Caddy qui n'y laisse
  passer que la lecture WHEP.
- **`forward_auth` et WebSocket** : sans `header_up -Connection` et
  `header_up -Upgrade`, la requête d'autorisation part au backend comme une
  poignée de main WebSocket, refusée en 403 ; Socket.IO retombe alors en polling.
- **Ordre de déploiement du contrôle d'accès** : le backend (`/auth/gateway`)
  doit être à jour AVANT de recharger Caddy, sinon toute la vidéo est refusée.
- **Mot de passe des relais MediaMTX** : il arrive par
  `MTX_AUTHINTERNALUSERS_0_PASS`, donc l'utilisateur `relais` doit rester le
  PREMIER de `authInternalUsers`. Lettres et chiffres seulement
  (`openssl rand -hex 24`) : ffmpeg ne transmet pas un mot de passe encodé dans
  l'URL, et la publication échoue sans message clair côté MediaMTX.
- **Plusieurs workers backend** : les tâches périodiques (synchro HikCentral,
  statut caméra, rétention, reprise des notifications, péremption des alertes)
  prennent chacune un verrou Postgres (`app/services/task_lock.py`) : un seul
  processus les exécute. Chaque processus garde jusqu'à 5 connexions dédiées.
- **Page Live sur une ligne lente** : chaque flux pèse 0,4 à 0,9 Mb/s, soit
  ≈ 7 Mb/s pour 11 caméras. Sous ce débit, une partie des tuiles reste sur
  « Connexion vidéo… » et MediaMTX journalise `reader is too slow` et
  `deadline exceeded`. Ce n'est pas une panne du serveur : vérifier d'abord le
  débit du poste (constaté le 2026-12-23 depuis une ligne à ≈ 1,2 Mb/s).
- **Statistiques lentes** : la base n'est presque jamais en cause (moins de
  0,1 s par bloc). Ce qui coûte, c'est de charger des objets `Event` complets
  en Python pour n'en lire que deux champs. Lire seulement les colonnes utiles
  et extraire les champs de `meta` en base (`_event_values`, `_meta_text` dans
  `analytics_routes.py`) : le Cockpit est passé de 1,5 s à 0,6 s hors cache le
  2026-12-23. Même remède le 2026-12-24 pour les files d'attente (la base
  renvoie en plus le dernier comptage de chaque file, `_last_event_values`) :
  affluence sur 30 jours 6,4 s → 1,8 s, performance sur 30 jours 2,4 s → 1,1 s.

---

## Secrets

- Le `.env` du serveur (`/opt/osirion/.env`, `chmod 600`) est la **seule** source
  des secrets en production. Il est ignoré par git, comme toutes ses variantes
  (`.env.*`, `*.env`), les clés (`*.pem`, `*.key`), les sauvegardes de base
  (`*.sql`, `*.dump`, `backups/`) et les journaux MediaMTX (qui contiennent les
  URL RTSP avec identifiants). Seuls les modèles `*.env.example` sont versionnés.
- **`FERNET_KEY` ne se change pas** sur une base existante : elle déchiffre les
  URL RTSP et le mot de passe SMTP stockés en base.
- **Aucun mot de passe par défaut dans le code** : le compte admin n'est créé au
  premier démarrage que si `AUTH_PASSWORD` fait au moins 12 caractères.
- Avant tout `git push`, vérifier que rien de sensible n'est indexé :
  `git status --short` puis `git diff --cached`.

---

## 9. Points ouverts

- **Dépôt GitHub `Osirion-IA/Osirion-Docker` PUBLIC** (API GitHub, 2026-12-23) :
  sa branche `main` contient l'ancien mot de passe admin par défaut. Ce mot de
  passe a été changé en production le 2026-12-23 (sessions admin fermées), mais
  ne rien pousser de ce dépôt tant qu'il est public : le guide et le plan de
  sécurité décrivent le serveur.
- Dépendances Python avec vulnérabilités connues (pip-audit du 2026-12-23) :
  backend, `starlette` 0.50 (correctif en 1.x, exige une montée de FastAPI) ;
  Core, `python-socketio` 5.10, `python-engineio` 4.13.1, `werkzeug` 3.1.6,
  `requests` 2.31, `python-dotenv` 1.2.1 (montée = reconstruction de l'image du
  Core).
- Rapatrier régulièrement les sauvegardes hors du serveur.
- Statistiques encore lentes : `camera-status/stats?days=30` ≈ 0,9 s (mesuré le
  2026-12-23). `footfall`, `insights`, `by-camera`, `incidents`, `post-absence` et
  `staffing` chargent encore des objets `Event` complets (non mesurés) ; même
  remède que les files si les pages Analytique et Rapports restent lentes.
- Capacité CPU pour 15 caméras : piste = faire lire au Core le flux HEVC
  d'origine et ne transcoder que pour le navigateur, à la demande.
- L'objet de l'e-mail de test des notifications mentionne encore « Qwiper
  Sentinel » (backend, `notifications_routes.py`).

---

## 10. Installation LAN (chez un client)

Même pile, sans la surcharge serveur : `docker compose up -d` (avec
`-f docker-compose.cpu.yml` sans GPU). Entrée unique : **http://<hôte>/**
(Caddy, port 80, `Caddyfile.lan` + `Caddyfile.commun`), avec le même contrôle
d'accès qu'en production. Les ports 3000, 5000, 8000 et 8889 n'écoutent que sur
`127.0.0.1` ; sur la machine elle-même, `http://localhost:3000` reste disponible
pour le développement. Le `.env` doit contenir `MEDIAMTX_PUBLISH_PASS`
(compose refuse de démarrer sans). Contrôle : `deploy/verif_acces.sh http://<hôte>`.
