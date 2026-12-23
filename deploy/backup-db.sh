#!/bin/sh
# Sauvegarde quotidienne de la base Osirion (cron de l'utilisateur osirion).
# Format custom pg_dump (compressé, restaurable table par table avec pg_restore).
# Conserve 14 jours. Ces copies restent SUR le serveur : les rapatrier
# régulièrement ailleurs (scp/rsync), sinon la perte du serveur emporte aussi
# les sauvegardes — c'est exactement ce qui s'est produit en 12/2026.
set -eu
DIR=/opt/osirion/backups
KEEP_DAYS=14
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$DIR/osirion-$STAMP.dump"

docker exec osirion-db pg_dump -U postgres -Fc Osirion-AI > "$OUT.part"
mv "$OUT.part" "$OUT"
find "$DIR" -name 'osirion-*.dump' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -name '*.part' -mmin +120 -delete
echo "$(date -Is) OK $(du -h "$OUT" | cut -f1) $OUT"
