"""Envoi des e-mails par l'API HTTPS de Brevo (https://developers.brevo.com/reference/sendtransacemail).

Utilisé quand BREVO_API_KEY est défini. Sert sur les hébergeurs qui bloquent le SMTP sortant
(Railway hors offre Pro). Les messages sont construits par app.mailer (EmailMessage) et convertis ici.
Bibliothèque standard uniquement (urllib) : aucune dépendance de plus.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr

API = "https://api.brevo.com/v3"
TIMEOUT_SECONDS = 20


class BrevoConfigError(RuntimeError):
    """Clé API refusée ou expéditeur non validé : inutile d'essayer les messages suivants."""


class BrevoRejected(Exception):
    """Destinataire refusé définitivement (adresse invalide)."""


class BrevoTemporaryError(Exception):
    """Échec passager (quota, serveur indisponible, réseau) : un nouvel essai peut réussir."""


def _parts(msg: EmailMessage) -> tuple[str, str]:
    text = msg.get_body(preferencelist=("plain",))
    html = msg.get_body(preferencelist=("html",))
    return (text.get_content() if text else ""), (html.get_content() if html else "")


def payload_of(msg: EmailMessage) -> dict:
    sender_name, sender_email = parseaddr(str(msg["From"]))
    text, html = _parts(msg)
    body: dict = {
        "sender": {"name": sender_name, "email": sender_email} if sender_name else {"email": sender_email},
        "to": [{"email": str(msg["To"])}],
        "subject": str(msg["Subject"]),
        "textContent": text,
    }
    if html:
        body["htmlContent"] = html
    return body


def _request(api_key: str, path: str, data: dict | None = None) -> dict:
    request = urllib.request.Request(
        f"{API}{path}",
        data=json.dumps(data).encode("utf-8") if data is not None else None,
        method="POST" if data is not None else "GET",
        headers={"api-key": api_key, "accept": "application/json", "content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        _raise_for(exc)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BrevoTemporaryError(exc.__class__.__name__) from exc
    return json.loads(raw) if raw else {}


def _raise_for(exc: urllib.error.HTTPError) -> None:
    try:
        detail = json.loads(exc.read() or b"{}")
    except (ValueError, OSError):
        detail = {}
    message = str(detail.get("message", "")).lower()
    if exc.code in (401, 403) or (exc.code == 400 and "sender" in message):
        raise BrevoConfigError(
            "Brevo refuse la clé API (BREVO_API_KEY) ou l'adresse d'expéditeur (MAIL_FROM) : "
            "vérifiez la clé et que l'expéditeur est validé dans Brevo (Expéditeurs et IP)."
        ) from exc
    if exc.code == 429 or exc.code >= 500:
        raise BrevoTemporaryError(f"HTTP {exc.code}") from exc
    raise BrevoRejected(f"HTTP {exc.code}") from exc


def check_key(api_key: str) -> None:
    """Vérifie la clé avant un envoi en masse (évite de créer des jetons si rien ne peut partir)."""
    _request(api_key, "/account")


def send(api_key: str, msg: EmailMessage) -> None:
    _request(api_key, "/smtp/email", payload_of(msg))
