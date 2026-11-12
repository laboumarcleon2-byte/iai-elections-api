"""Lance l'API en local sur la VRAIE base (celle de backend/.env, c'est-à-dire Neon).

    python scripts/serveur.py

Pour tester avec des données fictives sans toucher à Neon : python scripts/local.py serveur.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # backend/.env est lu depuis le dossier courant
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
