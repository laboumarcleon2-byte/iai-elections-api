"""Déclenche une tâche planifiée de l'API (utilisé par les services Cron de Railway).

    python scripts/tache_planifiee.py relance-invitations
    python scripts/tache_planifiee.py conservation

Variables : API_PUBLIC_URL (ex. https://xxx.up.railway.app, sans /api) et CRON_SECRET (la même que l'API).
Bibliothèque standard uniquement. Code de sortie 0 si l'API répond « ok », 1 sinon (visible dans Railway).
"""

import json
import os
import sys
import urllib.error
import urllib.request

TACHES = ("relance-invitations", "conservation")
TIMEOUT_SECONDES = 120


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in TACHES:
        print(f"Usage : tache_planifiee.py {{{'|'.join(TACHES)}}}", file=sys.stderr)
        return 2
    base = os.environ.get("API_PUBLIC_URL", "").strip().rstrip("/")
    if base and "://" not in base:  # Railway fournit le domaine seul (RAILWAY_PUBLIC_DOMAIN)
        base = f"https://{base}"
    secret = os.environ.get("CRON_SECRET", "")
    if not base or not secret:
        print("API_PUBLIC_URL et CRON_SECRET doivent être définies.", file=sys.stderr)
        return 2

    request = urllib.request.Request(
        f"{base}/api/taches/{argv[0]}",
        headers={"Authorization": f"Bearer {secret}", "User-Agent": "tache-planifiee"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDES) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"Tâche {argv[0]} : HTTP {exc.code}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"Tâche {argv[0]} : échec de l'appel ({exc.__class__.__name__})", file=sys.stderr)
        return 1

    print(f"Tâche {argv[0]} : {json.dumps(body, ensure_ascii=False)}")
    return 0 if body.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
