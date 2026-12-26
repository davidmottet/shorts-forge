#!/usr/bin/env bash
# Importe et publie les workflows du site contes (jeton CONTES_TOKEN pris dans ../.env), puis redémarre n8n :
#   - ShortsContesDuJour  : lot API à 20 h (lit http://contes:8000/config ; ne part que si source = api), webhook contes-lancer
#   - ShortsContesImporter : webhook contes-importer (contes écrits par la tâche du Mac, vérifiés par le site) -> lignes Grist + ntfy
# NE PAS LANCER entre 23 h et la fin des rendus de la nuit, ni à 10 h-10 h 30 (publication YouTube) : le redémarrage
# de n8n coupe les exécutions en cours.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo ".env manquant (copier .env.example)"; exit 1; }
set -a; . ./.env; set +a
[ -n "${CONTES_TOKEN:-}" ] && [ "$CONTES_TOKEN" != CHANGE_ME ] || { echo "CONTES_TOKEN non renseigné dans .env"; exit 1; }
running=$(docker exec tools-shorts-runner-1 python -c "import urllib.request,json;print(len(json.load(urllib.request.urlopen('http://localhost:8000/health'))['running']))")
[ "$running" = 0 ] || { echo "un rendu est en cours sur le runner : attendre la fin avant de redémarrer n8n"; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
n8n() { docker exec -e N8N_RUNNERS_BROKER_PORT=5680 tools-n8n-1 n8n "$@"; }
for f in shorts-contes-du-jour.json shorts-contes-importer.json; do
  sed -e "s|__CONTES_TOKEN__|$CONTES_TOKEN|g" "n8n/$f" > "$tmp/$f"
  chmod a+r "$tmp/$f"
  docker cp "$tmp/$f" "tools-n8n-1:/tmp/$f"
  n8n import:workflow --input="/tmp/$f"
  id=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['id'])" "n8n/$f")
  n8n publish:workflow --id="$id"
  docker exec tools-n8n-1 rm -f "/tmp/$f"
  cp "n8n/$f" "/srv/stack/shorts/n8n/$f"
  echo "workflow $id importé et publié (référence : /srv/stack/shorts/n8n/$f, jeton masqué)"
done
docker compose -f /srv/stack/tools/compose.yaml restart n8n
echo "n8n redémarré à $(date +%H:%M)."
