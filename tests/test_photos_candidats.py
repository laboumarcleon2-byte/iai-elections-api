"""Les photos des candidats sont servies à part, avec cache, au lieu d'alourdir chaque réponse JSON."""

import base64
import uuid

from .test_ceei import PNG

RAW = base64.b64decode(PNG.split(",", 1)[1])


def _avec_photo(db, scrutin):
    c1 = scrutin["c1"]
    c1.photo_url = PNG
    db.commit()
    return c1


def _photo_de(client, candidat):
    candidates = client.get("/api/election").json()["candidates"]
    return next(c["photoUrl"] for c in candidates if c["id"] == str(candidat.id))


def test_le_json_ne_contient_plus_l_image(client, db, scrutin):
    c1 = _avec_photo(db, scrutin)
    photo = _photo_de(client, c1)
    assert photo.startswith(f"/api/candidats/{c1.id}/photo?v=")
    assert "base64" not in photo
    assert _photo_de(client, scrutin["c2"]) is None


def test_la_photo_est_servie_avec_un_long_cache(client, db, scrutin):
    c1 = _avec_photo(db, scrutin)
    res = client.get(_photo_de(client, c1))
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content == RAW
    assert "immutable" in res.headers["cache-control"]


def test_la_version_change_avec_la_photo(client, db, scrutin):
    from app.elections import _content_cache

    c1 = _avec_photo(db, scrutin)
    avant = _photo_de(client, c1)
    c1.photo_url = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x01" * 40).decode()
    db.commit()
    _content_cache.clear()
    assert _photo_de(client, c1) != avant


def test_photo_absente_ou_inconnue(client, db, scrutin):
    assert client.get(f"/api/candidats/{scrutin['c2'].id}/photo").status_code == 404
    assert client.get(f"/api/candidats/{uuid.uuid4()}/photo").status_code == 404
    assert client.get("/api/candidats/pas-un-uuid/photo").status_code == 404
