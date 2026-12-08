"""Simulation de charge : des électeurs fictifs votent en même temps sur le site en ligne.

    python scripts/simulation_charge.py --flux 700 --debit 8 --pic 400 --double 100

Passe par le site public (comme le téléphone d'un étudiant) : page d'accueil, ouverture du bulletin
(/api/backend/vote/session), puis dépôt du bulletin (/api/backend/vote/ballot).
- flux   : électeurs qui arrivent régulièrement (« --debit » par seconde), avec un temps de réflexion ;
- pic    : électeurs qui votent tous au même instant (juste après l'envoi des e-mails) ;
- double : électeurs qui envoient leur bulletin deux fois en même temps (un seul doit être accepté).
Les liens viennent de rapports/simulation-jetons.txt (créé par simulation_preparer.py).
"""

import argparse
import asyncio
import json
import random
import statistics
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TOKENS = ROOT / "rapports" / "simulation-jetons.txt"


class Mesures:
    def __init__(self) -> None:
        self.data: dict[str, list[tuple[int, float]]] = defaultdict(list)
        self.serveur: dict[str, list[float]] = defaultdict(list)  # temps passé dans l'API (en-tête Server-Timing)

    def add(self, name: str, status: int, seconds: float, server: float | None = None) -> None:
        self.data[name].append((status, seconds))
        if server is not None:
            self.serveur[name].append(server)

    def rapport(self, titre: str, duree: float) -> dict:
        print(f"\n=== {titre} ({duree:.0f} s) ===")
        print(f"{'requête':22} {'nb':>5} {'p50':>7} {'p95':>7} {'p99':>7} {'max':>7}  {'API p50/p95':>13}  codes")
        out = {}
        for name, rows in self.data.items():
            lat = sorted(s for _, s in rows)
            q = lambda p: lat[min(len(lat) - 1, int(p * len(lat)))]  # noqa: E731
            codes = defaultdict(int)
            for st, _ in rows:
                codes[st] += 1
            srv = sorted(self.serveur.get(name, []))
            api = f"{srv[len(srv) // 2] * 1000:.0f}/{srv[int(.95 * len(srv))] * 1000:.0f} ms" if srv else "-"
            print(f"{name:22} {len(rows):>5} {q(.5):>6.2f}s {q(.95):>6.2f}s {q(.99):>6.2f}s {lat[-1]:>6.2f}s  {api:>13}  {dict(codes)}")
            out[name] = {"nb": len(rows), "p50": q(.5), "p95": q(.95), "p99": q(.99), "max": lat[-1],
                         "moyenne": statistics.mean(lat), "codes": dict(codes),
                         "api_p50": srv[len(srv) // 2] if srv else None, "api_p95": srv[int(.95 * len(srv))] if srv else None}
        return out


async def call(client: httpx.AsyncClient, m: Mesures, name: str, method: str, url: str, **kw) -> httpx.Response | None:
    t = time.perf_counter()
    try:
        res = await client.request(method, url, **kw)
        timing = res.headers.get("server-timing", "")
        server = float(timing.split("dur=")[1].split(",")[0]) / 1000 if "dur=" in timing else None
        m.add(name, res.status_code, time.perf_counter() - t, server)
        return res
    except httpx.HTTPError:
        m.add(name, 0, time.perf_counter() - t)  # 0 = erreur réseau ou délai dépassé
        return None


def bulletin(session: dict) -> list[dict]:
    return [
        {"positionId": p["id"], "candidateId": random.choice([c["id"] for c in session["candidates"] if c["positionId"] == p["id"]] + [None])}
        for p in session["positions"]
    ]


API_DIRECTE = False  # --api : « base » est l'adresse de l'API (ex. Railway), sans passer par le site Next.js


async def voter(client, m, base, token, accueil=True, reflexion=(0, 0), double=False) -> None:
    api = f"{base}/api/vote" if API_DIRECTE else f"{base}/api/backend/vote"
    if accueil:
        # Sans le site, l'équivalent de la page d'accueil est la lecture de l'élection publique.
        await call(client, m, "page d'accueil", "GET", f"{base}/api/election" if API_DIRECTE else f"{base}/")
    res = await call(client, m, "ouvrir le bulletin", "POST", f"{api}/session", json={"token": token})
    if res is None or res.status_code != 200:
        return
    await asyncio.sleep(random.uniform(*reflexion))
    body = {"token": token, "choices": bulletin(res.json())}
    if double:
        await asyncio.gather(*(call(client, m, "bulletin envoyé 2 fois", "POST", f"{api}/ballot", json=body) for _ in range(2)))
    else:
        await call(client, m, "déposer le bulletin", "POST", f"{api}/ballot", json=body)


async def main(args) -> None:
    tokens = TOKENS.read_text(encoding="utf-8").split()
    random.seed(7)
    random.shuffle(tokens)
    need = args.flux + args.pic + args.double
    if need > len(tokens):
        raise SystemExit(f"{need} électeurs demandés mais {len(tokens)} liens disponibles.")
    flux, pic, double = tokens[: args.flux], tokens[args.flux: args.flux + args.pic], tokens[args.flux + args.pic: need]
    limits = httpx.Limits(max_connections=args.connexions, max_keepalive_connections=args.connexions)
    resultats = {}
    async with httpx.AsyncClient(timeout=30, limits=limits, headers={"User-Agent": "simulation-charge-iai"}) as client:
        if flux:
            m, t0 = Mesures(), time.perf_counter()
            tasks = []
            for tok in flux:
                tasks.append(asyncio.create_task(voter(client, m, args.base, tok, accueil=True, reflexion=(2, 6))))
                await asyncio.sleep(1 / args.debit)
            await asyncio.gather(*tasks)
            resultats["flux"] = m.rapport(f"Flux régulier : {len(flux)} électeurs à {args.debit}/s", time.perf_counter() - t0)
        if pic:
            m, t0 = Mesures(), time.perf_counter()
            await asyncio.gather(*(voter(client, m, args.base, tok, accueil=False) for tok in pic))
            resultats["pic"] = m.rapport(f"Pic : {len(pic)} électeurs au même instant", time.perf_counter() - t0)
        if double:
            m, t0 = Mesures(), time.perf_counter()
            await asyncio.gather(*(voter(client, m, args.base, tok, accueil=False, double=True) for tok in double))
            resultats["double"] = m.rapport(f"Double envoi : {len(double)} électeurs", time.perf_counter() - t0)
    out = ROOT / "rapports" / f"simulation-resultats-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(resultats, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nRésultats détaillés : {out.relative_to(ROOT)}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(prog="python scripts/simulation_charge.py")
    p.add_argument("--base", default="https://iai-togo-elections.vercel.app")
    p.add_argument("--flux", type=int, default=700)
    p.add_argument("--debit", type=float, default=8, help="électeurs qui arrivent par seconde (flux)")
    p.add_argument("--pic", type=int, default=400)
    p.add_argument("--double", type=int, default=100)
    p.add_argument("--connexions", type=int, default=500)
    p.add_argument("--api", action="store_true", help="--base est l'adresse de l'API (ex. API de test sur Railway), pas celle du site")
    args = p.parse_args()
    API_DIRECTE = args.api
    asyncio.run(main(args))
