# Plan de corrections — sécurité et dette technique

**Origine.** Revue, le 23 décembre 2026, de l'analyse technique d'Osirion (commit `1f5c51e`),
contre-vérifiée dans le code. Les tests de départ passent : backend 40/40, Core 47/47, plus les
7 invariants de `test_counting_robustness.py`.

**Objectif.** Plus aucun accès anonyme à la vidéo, aux métadonnées temps réel ni aux captures.
Ensuite seulement, réduire la dette (dépendances, CI, dates) sans alourdir le système.

**Principe directeur.** Un seul point de contrôle d'accès : la passerelle Caddy. La politique
(qui peut voir quoi) est écrite une seule fois, dans le backend, et couverte par des tests
unitaires. Le Core et MediaMTX n'ajoutent pas leur propre authentification : on les rend
injoignables autrement que par la passerelle.

**Règle.** Un lot n'est terminé que lorsque sa porte de vérification passe intégralement. Un
critère non vérifié compte comme non satisfait.

---

## Vue d'ensemble

| Lot | Contenu | Gravité | Taille | Effet en production |
|---|---|---|---|---|
| 1 | Fermer `/core` et `/webrtc` aux anonymes | P0 | M | vidéo coupée ≈ 15 s (redémarrage MediaMTX) |
| 2 | Captures authentifiées | P1 | S | aucun |
| 3 | Comptes, CORS, rechargement à chaud | P1 | S | backend indisponible quelques secondes |
| 4 | Passerelle unique aussi en LAN | P1 | M | aucun (concerne le LAN) |
| 5 | Allègement du backend, restes facial/LPR | P1 | M | backend reconstruit |
| 6 | Intégration continue | P2 | M | aucun |
| 7 | Tâches périodiques, dates UTC | P2 | S | redémarrage du backend |
| 8 | Tests de bout en bout, pré-agrégation (si déclencheur atteint) | P2 | L | à définir |

Les lots 1 à 3 partent dans **une seule fenêtre de déploiement**. Le lot 4 réutilise la politique
du lot 1. Les lots 5 à 7 sont indépendants. Le lot 8 ne démarre que si son déclencheur est atteint.

---

## Lot 1 — Fermer l'accès anonyme au Core et à la vidéo (P0)

**Constat.** Caddy publie `/core/*` et `/webrtc/*` sans aucun contrôle
([Caddyfile.server](Caddyfile.server)). Aujourd'hui, un inconnu sur Internet peut :

- regarder toute caméra configurée (WHEP `/webrtc/cam<id>/whep`, numéros qui se suivent) ;
- faire créer la prévisualisation de **n'importe quelle caméra du catalogue HikCentral**, même
  non configurée, puis la regarder (`POST /core/api/cameras/<id>/preview` →
  `/webrtc/preview<id>/whep`). Chaque appel lance en plus un transcodage `libx264` sur le
  processeur du serveur ;
- savoir en temps réel quels postes sont vacants (`/core/api/staffing`), lister les caméras avec
  leurs emplacements, lire leur santé et l'état du processeur graphique ;
- écrire dans le fichier de mesures (`POST /core/api/measure/*`), quand la mesure est activée ;
- **publier une vidéo** en WHIP (`POST /webrtc/<nom>/whip`) : `mediamtx.server.yml` déclare
  `all_others`, donc tout nom de chemin existe, et la publication est permise depuis 127.0.0.1,
  justement l'adresse que MediaMTX voit pour tout ce qui passe par Caddy. Avec
  `overridePublisher` (actif par défaut), cela permettrait aussi de remplacer le flux d'une
  caméra, et donc de tromper à la fois l'opérateur et l'analyse du Core.

**Choix technique.** Caddy `forward_auth` vers le backend. Le navigateur envoie **déjà** le cookie
`access_token` (`httpOnly`, `path: "/"`) à `/core` et `/webrtc` : c'est la même origine. Le
parcours normal ne demande donc aucun changement dans le front.

### 1.1 Backend — `GET /auth/gateway/{core|webrtc}`

- Lit le cookie `access_token`, vérifie la signature, le type `access` et l'expiration. **Pas
  d'accès à la base** : l'endpoint est appelé à chaque requête Socket.IO en polling et à chaque
  négociation WHEP.
- Décide à partir de `X-Forwarded-Method` et de `X-Forwarded-Uri` (chemin envoyé au service,
  préfixe retiré). **Liste blanche** : tout ce qui n'y figure pas est refusé, administrateur
  compris.

  | Service, chemin | Rôles autorisés |
  |---|---|
  | Core : `/socket.io/`, `GET /api/cameras`, `/api/cameras/health`, `/api/staffing`, `/api/stats`, `/api/gpu` | `admin`, `user`, `viewer` |
  | Core : `POST`/`DELETE /api/cameras/<id>/preview` | `admin`, `user` (comme `can_manage_cameras`, l'édition des zones) |
  | Core : `/api/measure/*` | `admin` |
  | MediaMTX : lecture WHEP `cam<id>` (`POST …/whep`, `PATCH`/`DELETE …/whep/<session>`) | `admin`, `user`, `viewer` |
  | MediaMTX : lecture WHEP `preview<id>` | `admin`, `user` |
  | MediaMTX : publication WHIP, pages HTML, tout autre chemin | **personne** |
  | rôle `alerts`, quel que soit le chemin | **personne** : l'écran de veille n'utilise ni le Core ni la vidéo, et son jeton de rafraîchissement dure 10 ans sur un poste exposé |

- Le chemin est décodé une fois, comme le font Flask et MediaMTX. Un chemin non canonique
  (`//`, `.`, `..`, `\`, encodage résiduel) est refusé.

- Répond `204` avec `X-Osirion-User` et `X-Osirion-Role`, `401` sans jeton valide, `403` si le
  rôle ne suffit pas. Pas de limitation de débit sur cet endpoint.
- Tests unitaires : un tableau de cas (chemin, méthode, rôle) → code attendu.
- **Limite acceptée** : un compte désactivé garde l'accès vidéo jusqu'à l'expiration de son
  jeton d'accès, soit 30 minutes au plus.

### 1.2 Caddy — `Caddyfile.server`

- Un `forward_auth` **dans** chaque `handle_path` (`/core/*` et `/webrtc/*`), vers
  `127.0.0.1:8000`, `uri /auth/gateway/core` ou `/auth/gateway/webrtc`.
- Placé là, il voit exactement le chemin qui partira vers le service, et aucune requête ne peut
  atteindre le service sans passer par lui. Un matcher au niveau du site aurait pu diverger de
  `handle_path` sur un chemin inhabituel.

### 1.3 Core — routes de mesure

- Les routes `/api/measure/*` ne sont enregistrées que si la mesure est activée.
- En production, `MEASURE_ENABLED` vaut déjà `"false"` (`docker-compose.yml`) : les routes y
  disparaissent. Elles restent disponibles pour les campagnes d'observation.

### 1.4 MediaMTX — `mediamtx.server.yml`

- La permission `read` se limite à `127.0.0.1`, `::1` et `172.16.0.0/12` (Caddy et le Core).
  Si le port 8889 se retrouvait exposé par erreur, personne ne pourrait lire depuis l'extérieur.
- Suppression de `all_others` : un chemin que le Core n'a pas créé n'existe plus, ni en lecture
  ni en publication.
- **Ne pas** définir `webrtcTrustedProxies` : MediaMTX doit continuer à voir l'adresse de Caddy
  (127.0.0.1), pas celle du visiteur.

### 1.5 Front — reprise après expiration du jeton

- Le rafraîchissement proactif existe déjà : il se déclenche 5 minutes avant l'expiration
  (`app/Osirion/admin/layout.js`).
- À vérifier au retour de veille du poste :
  - le `connect_error` 401 de Socket.IO doit réessayer après le rafraîchissement ;
  - `CameraStream` ne doit pas abandonner après un 401 sur WHEP.
- Code à toucher seulement si l'un de ces scénarios échoue.

### 1.6 Contrôle d'accès scripté — `deploy/verif_acces.sh <url>`

- **Sans session**, chaque requête doit renvoyer `401` : liste des caméras, effectif, santé,
  Socket.IO (polling et WebSocket), création d'une prévisualisation, lecture WHEP, publication
  WHIP.
- **Avec un jeton `viewer`** (variable `OSIRION_JETON_VIEWER`) :
  - `200` en lecture et `101` pour l'ouverture du WebSocket ;
  - `403` sur la prévisualisation, la publication WHIP, la page HTML de MediaMTX et un chemin
    encodé (`%70review`).
- **Avec un jeton `alerts`** (variable `OSIRION_JETON_ALERTS`) : `403` partout.
- Le lot 2 y ajoutera `/api/images`.

**Porte de vérification**

- [x] tests unitaires de `/auth/gateway` verts ;
- [x] `verif_acces.sh` entièrement vert sur `https://osirion.qwipercloud.com` ;
- [x] page Live avec un compte `viewer` : la vidéo et le calque temps réel fonctionnent ; *(Chrome sans interface, voir Suivi ; à revoir dans un vrai navigateur)*
- [ ] page Zones : la prévisualisation fonctionne en `admin` et en `user`, et renvoie `403` en `viewer` ;
- [ ] poste mis en veille plus de 30 minutes puis réveillé : la vidéo et le calque reprennent
  sans recharger la page.

**Déploiement**, dans cet ordre :

1. Backend : rsync de `app/` (le rechargement à chaud charge la nouvelle route). Vérifier sur le
   serveur que `curl -s -o /dev/null -w '%{http_code}' 127.0.0.1:8000/auth/gateway/core`
   répond `401`. L'endpoint doit exister **avant** que Caddy l'appelle, sinon toute la vidéo est
   refusée.
2. `Caddyfile.server`, puis rechargement de Caddy : c'est cette étape qui ferme l'accès anonyme.
3. `mediamtx.server.yml`, puis redémarrage de MediaMTX (vidéo coupée ≈ 15 s, le Core recrée ses
   chemins).
4. Core (`core/web_streaming.py`) : peut attendre le prochain redémarrage du Core. Les routes de
   mesure sont déjà réservées à `admin` par la passerelle.
5. `deploy/verif_acces.sh`, sans jeton puis avec des jetons `viewer` et `alerts`.

---

## Lot 2 — Captures authentifiées (P1)

**Constat.**

- `/api/images` (route Next) ne vérifie aucune session et accepte n'importe quel chemin. Le
  backend étant appelé sans en-tête `Authorization`, ce chemin atteint toutes ses routes
  publiques : `/snapshots`, `/uploads`, `/cropped`, `/docs` et `/openapi.json`.
- Les réponses partent avec `Cache-Control: public, immutable`.
- Le backend sert `/snapshots` en fichiers statiques, sans authentification.
- Plus aucun code n'écrit dans `/uploads` ni dans `/cropped` : ce sont des restes du module facial.

**Correctifs**

- **2.1 Backend.**
  - Remplacer le montage statique `/snapshots` par une route `GET /snapshots/{nom}` authentifiée,
    ouverte à tous les rôles, `alerts` compris, car l'écran de veille affiche les captures.
  - Valider strictement le nom de fichier : `^[A-Za-z0-9_-]+\.(jpe?g|png|webp)$`.
  - Supprimer les montages `/uploads` et `/cropped`.
- **2.2 Front** (`app/api/images/route.js`) :
  - `401` sans cookie ;
  - n'accepter que `snapshots/<nom>` ;
  - transmettre `Authorization: Bearer` ;
  - passer en `Cache-Control: private, max-age=86400`.
- **2.3 Backend en production.** Désactiver `/docs` et `/openapi.json`.
- **2.4 Données héritées.** Inventaire du 23 décembre : `uploads_data` et `cropped_data` sont
  **vides**. Il suffit de les retirer du compose et de supprimer les deux volumes vides.
- **2.3 bis.** La documentation masquée suppose que le backend reçoive `OSIRION_ENV` : variable
  ajoutée au compose, effective à la recréation du conteneur backend (`$C up -d backend`).

**Porte de vérification**

- [ ] les pages Alertes, Présence et Veille affichent les captures ;
- [x] `/api/images?path=snapshots/<nom>` renvoie `401` sans session ;
- [x] `/api/images?path=openapi.json` renvoie `400` ;
- [ ] l'e-mail d'alerte contient toujours la capture en pièce jointe (lue sur le disque, sans passer
  par HTTP).

---

## Lot 3 — Comptes, CORS, rechargement (P1)

- **3.1 Supprimer `POST /auth/register`**, avec le schéma `UserRegister` et la limite
  `RATE_LIMITS["register"]`.
  - Aucune page du front ne l'utilise. Les comptes sont créés par un administrateur (`/users`,
    comptes pré-vérifiés) et le premier administrateur par l'entrypoint (`AUTH_PASSWORD`).
  - On n'impose **pas** `is_verified` à la connexion : cela risquerait de bloquer d'anciens comptes
    créés par cette route. Vérifier d'abord avec `SELECT email, role, is_verified FROM "user"`.
- **3.2 CORS du backend.** Passer le repli de `["*"]` à `[]`
  ([app/config.py:31](Osirion-backend-main/Osirion-backend-main/app/config.py#L31)). Avec
  `allow_credentials=True`, `"*"` revient à accepter n'importe quelle origine.
- **3.3 Rechargement à chaud.**
  - Mettre `UVICORN_RELOAD: "false"` dans `docker-compose.server.yml`.
  - Mettre à jour `DEPLOIEMENT.md` §4 : backend = rsync, puis **toujours**
    `docker restart osirion-backend`. Les migrations passent ainsi avant le démarrage, ce qui
    supprime la course rsync/alembic (colonnes manquantes transitoires).
- **3.4 Points ouverts de `DEPLOIEMENT.md` §9** à fermer dans la même fenêtre :
  - changer le mot de passe de `admin@osirion.app` (ancienne valeur par défaut, alors que le site
    est exposé) ;
  - désactiver l'authentification SSH par mot de passe.

**Porte de vérification**

- [x] `POST /auth/register` renvoie `404`, testé depuis le conteneur backend ;
- [ ] la connexion fonctionne pour chaque rôle ;
- [x] aucun processus de rechargement (`watchfiles`) dans le conteneur backend ;
- [x] l'ancien mot de passe admin est refusé ; *(changé le 2026-12-23)*
- [x] `ssh -o PubkeyAuthentication=no` est refusé.

---

## Lot 4 — Passerelle unique aussi en LAN (P1)

**Constat.** En mode LAN (`docker-compose.yml`), les ports 3000, 5000 et 8000 sont publiés sur
toutes les interfaces, et MediaMTX écoute sur 8889 sur toutes les interfaces. Les lots 1 et 2 ne
protègent donc pas ce mode, qui est pourtant celui d'un déploiement chez un client.

**Recommandation.** Le même point d'entrée que sur le serveur :

- un Caddy LAN en HTTP sur le port 80, avec le même `forward_auth` ;
- les règles communes dans un `Caddyfile.commun`, importé par les deux configurations : aucune
  politique dupliquée ;
- les ports 3000, 5000 et 8000 liés à `127.0.0.1` ;
- `webrtcAddress: 127.0.0.1:8889` et lecture restreinte dans `mediamtx.yml` ;
- le front passe tout seul en mode passerelle, puisque la page est servie sur le port par défaut
  (`app/lib/publicUrls.js`) : **aucun changement dans le front** ;
- on accède à l'interface par `http://<hôte>/` au lieu de `http://<hôte>:3000` ;
- le développement sur la machine elle-même garde `localhost:3000`, joignable seulement en local ;
- défense en profondeur, sur les deux configurations MediaMTX : un identifiant de publication
  pour les relais ffmpeg, afin que la publication ne repose plus sur la seule adresse
  127.0.0.1, que Caddy partage avec eux.

**Alternative écartée.** Une authentification dans le Core et dans MediaMTX (`authMethod: http`).
MediaMTX ne lit pas un cookie `httpOnly` : il faudrait des jetons de flux dédiés, et la même
logique dans deux services de plus.

**Porte de vérification**

- [x] depuis un autre poste du LAN, les ports 3000, 5000, 8000 et 8889 sont refusés ; *(testé par l'IP LAN du banc)*
- [x] `http://<hôte>/` fonctionne : connexion, vidéo, calque ;
- [x] `verif_acces.sh http://<hôte>` est entièrement vert.

---

## Lot 5 — Allègement du backend et restes facial/LPR (P1)

**Constat.**

- Le backend installe des bibliothèques lourdes que plus rien n'utilise :
  - torch, par le Dockerfile, lignes 48 à 56 ;
  - ultralytics, opencv, onnx, albumentations, matplotlib, scipy et polars ;
  - rapidfuzz, un reste du module LPR.
- Seuls trois services morts les importent : `detection_service.py`, `recognition_service.py` et
  `bytesToImage_service.py`, que plus aucun module n'importe.
- Le Dockerfile copie encore `yolov11n-face.pt`.

**Correctifs**

- **5.1** Supprimer les trois services morts. Dans le Dockerfile, retirer l'installation de torch,
  l'argument `GPU` et la copie du modèle facial.
- **5.2** Un seul `requirements.txt`, construit à partir des imports réels.
  - **On garde `pgvector` et numpy** : trois migrations historiques importent
    `pgvector.sqlalchemy`, et la base tourne sur `pgvector/pgvector:pg15`.
  - Les retirer obligerait à réécrire l'historique des migrations, ce qui est disproportionné.
- **5.3** Retirer les variables `ENROLL_FACE_*` et les commentaires facial/LPR de
  `docker-compose.yml`.
- **5.4** Dans le Core, supprimer les fichiers locaux `license_plate_detector.pt` et
  `yolov11n-face.pt` (ni suivis par Git, ni copiés dans l'image) ainsi que les quelques références
  restantes.

**Porte de vérification**

- [x] tests backend 40/40 ; *(63/63 aujourd'hui)*
- [x] `alembic upgrade head` réussit sur une base `pgvector:pg15` vide ;
- [x] taille de l'image mesurée avant et après, résultat noté ici ; *3,28 Go → 440 Mo*
- [x] démarrage et `verif_acces.sh` verts sur le serveur.

---

## Lot 6 — Intégration continue (P2)

**GitHub Actions** sur `Osirion-IA/Osirion-Docker`, à chaque push et à chaque PR :

| Tâche | Contenu |
|---|---|
| backend | Python 3.12 ; tests `app/tests` avec variables factices (`SECRET_KEY`, `FERNET_KEY`, `DATABASE_URL`) |
| migrations | service `pgvector/pgvector:pg15` ; `alembic upgrade head` sur une base vide |
| Core | `core/tests` (`API_URL` et `CORE_API_KEY` factices) **et** `test_counting_robustness.py`, un script que `unittest discover` ne trouve pas ; examiner aussi `test_security.py`. Si les dépendances CPU du Core rendent la tâche trop lente, remplacer `person_detection` par un bouchon dans les tests |
| front | `npm ci` ; `next build` ; `npm audit --omit=dev --audit-level=high` (rappel de l'incident Next.js d'octobre) |

**En local.** `npm ci` pour réparer `node_modules`.

**Porte de vérification**

- [ ] les quatre tâches passent sur `main` ;
- [ ] une régression volontaire, sur une branche jetable, fait échouer la bonne tâche.

---

## Lot 7 — Tâches périodiques et dates (P2)

- **7.1 Tâches périodiques.**
  - Les cinq tâches démarrées dans le processus FastAPI
    ([main.py:43-60](Osirion-backend-main/Osirion-backend-main/app/main.py#L43-L60)) prennent
    chacune un verrou Postgres (`pg_try_advisory_lock`) sur une connexion dédiée avant de
    travailler. Un processus qui n'obtient pas le verrou réessaie plus tard.
  - Plusieurs workers ou répliques deviennent ainsi sans danger, sans conteneur de plus.
  - Le cache des analytics reste propre à chaque processus : moins de réponses servies depuis le
    cache, mais aucun résultat faux.
- **7.2 Dates.**
  - `datetime.utcnow()` : 59 appels dans `app/`, plus les `default_factory` des modèles et 1 dans
    le Core.
  - Les remplacer par un utilitaire `utcnow()` qui renvoie de l'**UTC naïf**, identique au
    comportement actuel : la dépréciation disparaît sans aucun changement de comportement.
  - Le passage à `timestamptz` est un chantier à part (migration des données et de chaque
    comparaison). Il n'est pas dans ce plan.

**Porte de vérification**

- [x] avec deux workers uvicorn lancés en test, chaque tâche ne s'exécute qu'une fois par cycle ;
- [x] tests backend et Core verts ;
- [x] `grep -rn "utcnow()" app` ne trouve plus rien d'autre que l'utilitaire.

---

## Lot 8 — Sur déclencheur (P2)

- **8.1 Tests de bout en bout.**
  - Playwright, trois scénarios sur la pile locale :
    - connexion → Cockpit ;
    - alerte avec capture ;
    - caméra en direct (vidéo et calque).
  - Lancés avant chaque livraison, pas dans la CI : il faut des caméras.
- **8.2 Pré-agrégation des analytics.**
  - Aujourd'hui, les statistiques sont calculées à la volée, avec un cache de 30 à 300 s et
    l'endpoint `/analytics/cockpit`.
  - **Déclencheur**, mesuré chaque mois :
    - `/analytics/cockpit` met plus d'1 s à répondre hors cache ;
    - **ou** la table `event` dépasse 5 millions de lignes.
  - Réponse :
    - une table horaire, remplie par une tâche périodique protégée par le verrou du lot 7 ;
    - les heures closes sont lues dans cette table, l'heure en cours dans les événements bruts ;
    - `analytics_routes.py` est découpé par domaine à ce moment-là.
  - On ne restructure pas `event_engine.py` : il est critique et bien testé.
- **Réponse retenue le 2026-12-23**, après mesure : le temps ne venait pas du volume
  (136 190 lignes) mais du chargement d'objets `Event` complets en Python. Les blocs du
  Cockpit lisent désormais seulement les colonnes utiles (voir Suivi). La table horaire
  reste la réponse si la table `event` approche les 5 millions de lignes.

---

## Décisions validées (23 décembre 2026)

1. **Lot 4.** Passerelle unique en LAN, plutôt qu'une authentification dans chaque service.
2. **Rôle `alerts`.** Aucun accès à `/core` ni à `/webrtc` : l'écran de veille n'en a pas besoin.
3. **Lot 7.2.** Utilitaire en UTC naïf, plutôt qu'une migration vers `timestamptz`.
4. **Lot 2.4.** Purger les volumes `uploads` et `cropped` après inventaire, plutôt que les archiver.

## Suivi

| Lot | État | Date | Note |
|---|---|---|---|
| 1 | **déployé** (412d957) | 2026-12-23 | `verif_acces.sh` conforme en production, sans session, en `viewer` et en `alerts`. Piège trouvé sur banc : `forward_auth` cassait le WebSocket → `header_up -Connection/-Upgrade`. Page Live en `viewer` (Chrome sans interface, depuis mon poste) : les 11 caméras en ligne lues en WebRTC, calque affiché, mais 4 tuiles seulement en simultané, car ma ligne ne reçoit que ≈ 1,2 Mb/s pour 7,2 Mb/s de flux. **Reste** : contrôle dans un vrai navigateur sur une bonne connexion ; veille de plus de 30 min |
| 2 | **déployé** (115981d) | 2026-12-23 | Volumes `uploads` et `cropped` supprimés après contrôle (0 fichier, aucun conteneur). Capture réelle : `200 image/jpeg` en `viewer` et en `alerts` (compte non vérifié), `401` sans session. **Reste** : pages Alertes, Présence et Veille dans un navigateur ; e-mail d'alerte avec pièce jointe |
| 3 | **déployé** (115981d) | 2026-12-23 | `OSIRION_ENV=production`, uvicorn sans `--reload` ; `/auth/register`, `/docs` et `/openapi.json` → `404`. SSH : connexion par mot de passe refusée (`PasswordAuthentication no`, `PermitRootLogin prohibit-password`). Mot de passe de `admin@osirion.app` changé le 2026-12-23 : c'était encore l'ancienne valeur par défaut, publiée dans le dépôt GitHub, qui s'est révélé **public**. Nouveau mot de passe aléatoire (aussi dans `AUTH_PASSWORD` du `.env`), 12 sessions admin fermées, ancien refusé, connexion vérifiée |
| 4 | **déployé** (189bbde) | 2026-12-23 | `Caddyfile.commun` importé par `Caddyfile.server` (configuration compilée identique) et par `Caddyfile.lan` (port 80). Relais ffmpeg publiés avec l'identifiant `relais` (`MEDIAMTX_PUBLISH_PASS`, hexadécimal : ffmpeg ne décode pas un mot de passe encodé). Banc LAN : 3000, 5000, 8000 et 8889 refusés depuis l'IP LAN, page Live par la passerelle (vidéo et calque). Production : 11 chemins sur 11 prêts, 11 relais authentifiés, aucun échec d'authentification ; publication sans identifiant refusée (WHIP `401`, RTSP refusé) |
| 5 | **déployé** (360fa3a) | 2026-12-23 | Image backend 3,28 Go → 440 Mo (serveur : 3,4 Go → 438 Mo). Modèles retirés archivés hors du dépôt. Vulnérabilités Python corrigées, sauf starlette (passage à FastAPI/Starlette 1.x) et ecdsa/jose, sans correctif publié (ECDSA et JWE non utilisés) |
| 6 | **écrit, pas encore exécuté sur GitHub** (a3aff78) | 2026-12-23 | Quatre tâches simulées hors GitHub : backend 63/63, base (alembic et verrous), Core 51/51 plus les invariants, front (`next build`, `npm audit` : 0 vulnérabilité avec next 15.5.31 et postcss 8.5.35). La porte demande un push, suspendu tant que le dépôt GitHub est public |
| 7 | **déployé** (7cf1eaa) | 2026-12-23 | Test à 3 processus : chaque verrou n'est tenu qu'une fois, chaque transition de statut n'est enregistrée qu'une fois, et un autre processus reprend le verrou sans doublon. 76 `datetime.utcnow` remplacés dans 33 fichiers |
| 8 | **8.2 déployé** (10ba636, fa12798, puis b9769dc le 2026-12-24) ; 8.1 non commencé | 2026-12-23 | Déclencheur atteint : `/analytics/cockpit` hors cache ≈ 1,5 s, pour seulement 136 190 lignes dans `event`. Profil : Postgres répondait en 28 à 83 ms par bloc ; le reste servait à charger ≈ 10 000 objets `Event` par bloc. **Réponse retenue à la place de la table de pré-agrégation** : les 4 blocs du Cockpit ne lisent plus que les colonnes utiles, et les champs de `meta` sont extraits par la base (`->>`). Aucun écart sur 195 cas comparés en production (ancien et nouveau code, même instantané de la base). Cockpit hors cache : 1 545 → 619 ms (médiane). Test `test_cockpit_analytics.py` (7 tests). **2026-12-24, files d'attente** (b9769dc) : `queue-affluence` ne charge plus d'objets complets, `queue-performance` ne reçoit que le dernier comptage de chaque file, et ces lectures passent hors de la couche ORM. Aucun écart sur 180 cas en production. Files 7 j 1 008 → 602 ms, 30 j 2 390 → 1 083 ms ; affluence 7 j 3 126 → 628 ms, 30 j 6 384 → 1 763 ms. Restent : `camera-status/stats?days=30` ≈ 0,9 s, et les autres statistiques de la page Analytique (objets complets, non mesurées). 8.1 (Playwright) : à faire, avec des caméras sur la pile locale |

Charge du serveur, inchangée par ces lots : Core ≈ 200 % et relais ffmpeg ≈ 175 % (réencodage
x264 des 11 flux), soit ≈ 3,8 vCPU sur 6.
