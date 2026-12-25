# Objectif foudre

Touche la carte de France : l'app mesure la vue depuis cet endroit.

- **Champ de vision (°)** : le plus grand secteur d'un seul tenant où l'on voit à plus de 5 km.
- **Profondeur (m)** : la distance du sol visible le plus lointain, jusqu'à 200 km.
- **Dénivelé (m)** : l'altitude du lieu au-dessus du point bas visible à moins de 10 km.

Le calcul cherche le meilleur endroit dégagé à moins de 60 m du point touché. Les arbres et
bâtiments sont pris en compte jusqu'à 10 km (LiDAR HD de l'IGN), puis seul le terrain nu compte.

## Fichiers

- `viewpoint.py` : téléchargement du relief et calcul des mesures.
- `store.py` : mémoire des points déjà calculés (SQLite).
- `app.py` : serveur FastAPI.
- `static/` : carte et fiche.

## Lancer

```bash
pip install -r requirements.txt
uvicorn app:app --port 8000
python -m unittest discover tests   # demande aussi httpx
```

## Railway

- `DATA_DIR` : dossier du volume, par exemple `/data`. Sans volume, les points sont recalculés après chaque déploiement.
- `MALLOC_ARENA_MAX=2` : limite la mémoire facturée.

L'ancienne app (météo, orages, étoiles) reste sur la branche `feat/horizon-spots`.
