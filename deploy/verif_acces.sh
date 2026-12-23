#!/usr/bin/env bash
# =============================================================================
# Contrôle d'accès de la passerelle Osirion (lot 1 du PLAN_CORRECTIONS_SECURITE.md)
# =============================================================================
# Vérifie, depuis l'extérieur, que le Core (/core) et la vidéo (/webrtc) ne
# répondent qu'à une session valide, avec les bons droits.
#
#   deploy/verif_acces.sh https://osirion.qwipercloud.com
#
# Jetons optionnels (jetons d'ACCÈS JWT, valables 30 min) passés par variables
# d'environnement, jamais en argument (ils apparaîtraient dans `ps`) :
#   OSIRION_JETON_VIEWER  → contrôles d'un compte « viewer »
#   OSIRION_JETON_ALERTS  → contrôles du poste de veille « alerts »
# Pour en obtenir un : se connecter dans le navigateur, puis copier la valeur du
# cookie `access_token` (outils de développement → Stockage → Cookies).
#
# Code de sortie : 0 si tout est conforme, 1 sinon.
set -uo pipefail

BASE="${1:?usage : $0 <url de base, ex. https://osirion.qwipercloud.com>}"
BASE="${BASE%/}"
ECHECS=0

# appel <attendu> <libellé> <méthode> <chemin> [jeton] [options curl…]
appel() {
  local attendu="$1" libelle="$2" methode="$3" chemin="$4" jeton="${5:-}"
  shift 5 2>/dev/null || shift $#
  local args=(--silent --output /dev/null --write-out '%{http_code}' --max-time 8
              --request "$methode")
  [ -n "$jeton" ] && args+=(--cookie "access_token=$jeton")
  local code
  code=$(curl "${args[@]}" "$@" "$BASE$chemin")
  if [ "$code" = "$attendu" ]; then
    printf '  ok    %-3s  %s\n' "$code" "$libelle"
  else
    printf '  ÉCHEC %-3s  %s (attendu %s)\n' "$code" "$libelle" "$attendu"
    ECHECS=$((ECHECS + 1))
  fi
}

SDP=(--header 'Content-Type: application/sdp' --data-binary 'v=0')
WS=(--http1.1 --header 'Connection: Upgrade' --header 'Upgrade: websocket'
    --header 'Sec-WebSocket-Version: 13' --header 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==')

echo "Sans session — tout doit être refusé (401) :"
appel 401 "liste des caméras"              GET    /core/api/cameras ""
appel 401 "effectif des postes"            GET    /core/api/staffing ""
appel 401 "santé des caméras"              GET    /core/api/cameras/health ""
appel 401 "Socket.IO (polling)"            GET    "/core/socket.io/?EIO=4&transport=polling" ""
appel 401 "Socket.IO (WebSocket)"          GET    "/core/socket.io/?EIO=4&transport=websocket" "" "${WS[@]}"
appel 401 "création d'une prévisualisation" POST  /core/api/cameras/1/preview ""
appel 401 "lecture vidéo WHEP"             POST   /webrtc/cam1/whep "" "${SDP[@]}"
appel 401 "publication vidéo WHIP"         POST   /webrtc/cam1/whip "" "${SDP[@]}"
appel 401 "capture d'événement"            GET    "/api/images?path=snapshots%2F0123456789abcdef0123456789abcdef.jpg" ""

if [ -n "${OSIRION_JETON_VIEWER:-}" ]; then
  J="$OSIRION_JETON_VIEWER"
  echo "Compte viewer — lecture autorisée, gestion et publication refusées :"
  appel 200 "liste des caméras"              GET  /core/api/cameras "$J"
  appel 200 "effectif des postes"            GET  /core/api/staffing "$J"
  appel 200 "Socket.IO (polling)"            GET  "/core/socket.io/?EIO=4&transport=polling" "$J"
  appel 101 "Socket.IO (WebSocket)"          GET  "/core/socket.io/?EIO=4&transport=websocket" "$J" "${WS[@]}"
  appel 403 "création d'une prévisualisation" POST /core/api/cameras/1/preview "$J"
  appel 403 "publication vidéo WHIP"         POST /webrtc/cam1/whip "$J" "${SDP[@]}"
  appel 403 "page HTML de MediaMTX"          GET  /webrtc/cam1/ "$J"
  appel 403 "chemin encodé vers la prévisualisation" POST /core/api/cameras/1/%70review "$J"
  appel 400 "proxy d'images hors captures (openapi.json)" GET "/api/images?path=openapi.json" "$J"
  appel 400 "proxy d'images, traversée" GET "/api/images?path=snapshots%2F..%2Fapp%2Fmain.py" "$J"
fi

if [ -n "${OSIRION_JETON_ALERTS:-}" ]; then
  J="$OSIRION_JETON_ALERTS"
  echo "Poste de veille — ni Core ni vidéo :"
  appel 403 "liste des caméras"              GET  /core/api/cameras "$J"
  appel 403 "lecture vidéo WHEP"             POST /webrtc/cam1/whep "$J" "${SDP[@]}"
fi

echo
if [ "$ECHECS" -eq 0 ]; then
  echo "Conforme."
  exit 0
fi
echo "$ECHECS contrôle(s) en échec."
exit 1
