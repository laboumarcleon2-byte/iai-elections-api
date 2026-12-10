"""Envoi des invitations par e-mail (cahier des charges §6.1, §6.5).

Gmail (smtp.gmail.com:587, STARTTLS) avec un mot de passe d'application, ou l'API HTTPS de Brevo
(app.mail_brevo) quand BREVO_API_KEY est défini : obligatoire chez les hébergeurs qui bloquent le SMTP (Railway).
Limite Gmail : environ 500 destinataires par jour pour un compte gratuit, suffisant pour un tour,
mais à surveiller si un second tour a lieu le même jour.
"""

import smtplib
import ssl
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import make_msgid
from html import escape

from app import mail_brevo
from app.config import get_settings

LOME = UTC  # heure du Togo = UTC+0, sans heure d'été (§17.5)
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def logo_html() -> str:
    """Logo de la CEEI chargé depuis le site (aucune pièce jointe dans l'e-mail)."""
    url = f"{get_settings().frontend_url.rstrip('/')}/logo-email.png"
    return (
        f'<img src="{escape(url)}" width="72" height="72" alt="CEEI IAI-Togo" '
        'style="display:block;margin:0 auto 12px;width:72px;height:72px;border:0">'
    )


class MailNotConfigured(RuntimeError):
    pass


def format_date(dt: datetime) -> str:
    d = dt.astimezone(LOME)
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]} {d.year} à {d:%H:%M}"


def invitation_link(token: str) -> str:
    # Le jeton est dans le fragment (#) : il n'est jamais envoyé au serveur ni écrit dans les journaux.
    return f"{get_settings().frontend_url.rstrip('/')}/vote#{token}"


def build_invitation(
    to: str,
    first_name: str,
    token: str,
    election_title: str,
    round_number: int,
    closes_at: datetime,
    reissue: bool = False,
    opens_at: datetime | None = None,
    sent_at: datetime | None = None,
) -> EmailMessage:
    settings = get_settings()
    link = invitation_link(token)
    tour = "second tour" if round_number == 2 else "premier tour"
    subject = f"Votre invitation à voter : {election_title}" + (" (second tour)" if round_number == 2 else "")
    if reissue:
        subject = f"Nouvelle invitation à voter : {election_title}"
    # Jetons envoyés avant l'ouverture (envoi par niveau, quelques jours avant le vote).
    before_opening = opens_at is not None and opens_at > (sent_at or datetime.now(UTC))
    ouverture = format_date(opens_at) if opens_at else ""
    if reissue:
        intro = "Suite à votre demande auprès de la CEEI, voici votre nouveau lien personnel. L'ancien lien ne fonctionne plus."
    elif before_opening:
        intro = f"Vous êtes invité(e) à voter au {tour} du scrutin « {election_title} » sur la plateforme IAI-Togo Élections."
    else:
        intro = f"Le {tour} du scrutin « {election_title} » est ouvert sur la plateforme IAI-Togo Élections."
    avis = (
        f"Ce message ne vous servira qu'à partir de l'ouverture du scrutin, le {ouverture} (heure du Togo). "
        "Avant cette date, le bouton ne permet pas encore de voter : conservez ce message jusque-là."
        if before_opening
        else ""
    )
    cloture = format_date(closes_at)
    privacy_url = f"{settings.frontend_url.rstrip('/')}/donnees-personnelles"

    text = f"""Bonjour {first_name},

{intro}
{f"""
À NOTER : {avis}
""" if avis else ""}
Pour voter, appuyez sur le bouton « Accéder à mon bulletin » de ce message
(affichez-le dans votre messagerie habituelle si vous ne voyez pas le bouton).

Le scrutin se clôture le {cloture} (heure du Togo).

IMPORTANT : NE TRANSFÉREZ PAS CE MESSAGE. Le bouton est votre accès personnel au vote :
la personne qui l'utilise vote à votre place, et vous ne pourrez plus voter ensuite.
Il ne permet de voter qu'une seule fois. Céder ou vendre son vote est contraire au règlement électoral.
Ouvrir le lien n'enregistre pas votre vote : vous pourrez consulter les candidats, faire vos choix,
vérifier le récapitulatif, puis confirmer.

La CEEI ne vous demandera jamais votre mot de passe ni d'informations bancaires.
En cas de problème, contactez la CEEI.

Vos données personnelles (nom, prénoms, e-mail, téléphone, filière, niveau) servent uniquement
à organiser ce scrutin (loi n° 2019-014 du 29 octobre 2019). Votre vote reste secret : il n'est
jamais relié à votre nom. Les liens de vote sont supprimés à la clôture du tour, les données des
étudiants au plus tard 3 mois après les résultats définitifs. Vous pouvez consulter ou faire
corriger vos informations auprès de la CEEI ({settings.smtp_user or "CEEI"}).
Détails : {privacy_url}

Commission Électorale Estudiantine Indépendante de l'IAI-Togo
"""

    html = f"""<!doctype html>
<html lang="fr"><body style="margin:0;background:#fcfaf6;font-family:Arial,Helvetica,sans-serif;color:#0c1a32">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fcfaf6;padding:24px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#fffdfa;border:1px solid #dfd7c5;border-radius:12px">
<tr><td align="center" style="background:#08173f;border-radius:12px 12px 0 0;padding:20px 24px;color:#fbf4e6">
{logo_html()}
<div style="font-size:12px;letter-spacing:2px;color:#eab444;font-weight:bold">CEEI · IAI-TOGO ÉLECTIONS</div>
<div style="font-size:20px;font-weight:bold;margin-top:6px">{escape(election_title)}</div>
</td></tr>
<tr><td style="padding:24px">
<p style="margin:0 0 12px">Bonjour {escape(first_name)},</p>
<p style="margin:0 0 20px">{escape(intro)}</p>
{f'<p style="margin:0 0 20px;padding:12px 14px;border-left:4px solid #eab444;background:#fdf3dc;font-size:14px;color:#0c1a32"><strong>À noter :</strong> {escape(avis)}</p>' if avis else ""}
<p style="margin:0 0 24px;text-align:center">
<a href="{escape(link)}" style="display:inline-block;background:#eab444;color:#08173f;text-decoration:none;font-weight:bold;padding:14px 28px;border-radius:8px">Accéder à mon bulletin</a>
</p>
<p style="margin:0 0 12px">Clôture du scrutin : <strong>{escape(cloture)}</strong> (heure du Togo).</p>
<p style="margin:0 0 12px;padding:12px 14px;border-left:4px solid #b42318;background:#fdecea;font-size:14px;color:#5c1410"><strong>Ne transférez pas ce message.</strong> Le bouton est votre accès personnel au vote : la personne qui l'utilise vote à votre place, et vous ne pourrez plus voter ensuite. Céder ou vendre son vote est contraire au règlement électoral.</p>
<p style="margin:0;font-size:13px;color:#545e6f">Il ne permet de voter qu'une seule fois. Ouvrir le bulletin n'enregistre pas votre vote. En cas de problème, demandez une nouvelle invitation à la CEEI.</p>
</td></tr>
<tr><td style="padding:16px 24px;border-top:1px solid #dfd7c5;font-size:12px;color:#545e6f">
La CEEI ne vous demandera jamais votre mot de passe ni d'informations bancaires.<br><br>
<strong>Données personnelles.</strong> Vos nom, prénoms, e-mail, téléphone, filière et niveau servent uniquement à organiser
ce scrutin (loi n° 2019-014 du 29 octobre 2019). Votre vote reste secret : il n'est jamais relié à votre nom. Les liens de
vote sont supprimés à la clôture du tour, les données des étudiants au plus tard 3 mois après les résultats définitifs.
Vous pouvez consulter ou faire corriger vos informations auprès de la CEEI.
<a href="{escape(privacy_url)}" style="color:#545e6f">En savoir plus</a><br><br>
Commission Électorale Estudiantine Indépendante de l'IAI-Togo
</td></tr>
</table></td></tr></table></body></html>"""

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.mail_from
    msg["To"] = to
    msg["Message-ID"] = make_msgid(domain=(settings.smtp_user or "ceei").split("@")[-1])
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def build_login_code(to: str, first_name: str, code: str, minutes: int) -> EmailMessage:
    """Code de connexion à l'espace CEEI (double authentification par e-mail)."""
    settings = get_settings()
    text = f"""Bonjour {first_name},

Votre code de connexion à l'espace CEEI : {code}

Il est valable {minutes} minutes et ne sert qu'une fois.
Si vous n'êtes pas à l'origine de cette connexion, changez votre mot de passe sans attendre :
quelqu'un connaît le mot de passe actuel.

Ne communiquez jamais ce code, même à un membre de la CEEI.

Commission Électorale Estudiantine Indépendante de l'IAI-Togo
"""
    html = f"""<!doctype html>
<html lang="fr"><body style="margin:0;background:#fcfaf6;font-family:Arial,Helvetica,sans-serif;color:#0c1a32">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#fffdfa;border:1px solid #dfd7c5;border-radius:12px">
<tr><td align="center" style="background:#08173f;border-radius:12px 12px 0 0;padding:16px 24px;color:#eab444;font-size:12px;letter-spacing:2px;font-weight:bold">{logo_html()}CEEI · ESPACE D'ADMINISTRATION</td></tr>
<tr><td style="padding:24px">
<p style="margin:0 0 12px">Bonjour {escape(first_name)},</p>
<p style="margin:0 0 16px">Votre code de connexion :</p>
<p style="margin:0 0 16px;text-align:center;font-size:32px;font-weight:bold;letter-spacing:8px;color:#08173f">{escape(code)}</p>
<p style="margin:0 0 12px;font-size:14px;color:#545e6f">Valable {minutes} minutes, utilisable une seule fois. Ne le communiquez à personne.</p>
<p style="margin:0;font-size:13px;color:#545e6f">Si vous n'êtes pas à l'origine de cette connexion, changez votre mot de passe sans attendre.</p>
</td></tr></table></td></tr></table></body></html>"""
    msg = EmailMessage()
    msg["Subject"] = f"Code de connexion CEEI : {code}"
    msg["From"] = settings.mail_from
    msg["To"] = to
    msg["Message-ID"] = make_msgid(domain=(settings.smtp_user or "ceei").split("@")[-1])
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def deliver_login_code(to: str, first_name: str, code: str, minutes: int) -> bool:
    """Envoie le code de connexion. Hors production et sans SMTP configuré, l'affiche dans la console du serveur."""
    settings = get_settings()
    if not settings.mail_enabled:
        if settings.is_production:
            return False
        print(f"[développement] Code de connexion CEEI pour {to} : {code}", flush=True)
        return True
    try:
        ((_, error),) = send_all([build_login_code(to, first_name, code, minutes)], pause_seconds=0)
    except (MailNotConfigured, OSError, smtplib.SMTPException):
        return False
    return error is None


# Échecs temporaires (Gmail occupé, connexion coupée) : nouvel essai après ces pauses, en secondes.
RETRY_DELAYS = (2, 5)


def _connect(settings):
    smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)  # type: ignore[arg-type]
    try:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(settings.smtp_user, settings.smtp_password)  # type: ignore[arg-type]
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as exc:
        # Gmail coupe parfois la connexion au lieu de répondre 535 quand le mot de passe est refusé.
        raise MailNotConfigured(
            "Gmail refuse l'identifiant ou le mot de passe d'application (SMTP_USER / SMTP_PASSWORD dans .env). "
            "Vérifiez la validation en deux étapes du compte et créez un nouveau mot de passe d'application."
        ) from exc
    return smtp


def _close(smtp) -> None:
    try:
        smtp.quit()
    except Exception:  # connexion déjà coupée : rien à fermer
        pass


def send_all(messages: Iterable[EmailMessage], pause_seconds: float = 1.0) -> list[tuple[EmailMessage, str | None]]:
    """Envoie les messages par une seule connexion. Renvoie (message, erreur ou None) pour chacun.

    - « rejetee » : refus définitif (adresse inexistante, code 5xx), inutile de réessayer ;
    - échec temporaire (code 4xx, connexion coupée, délai dépassé) : nouvel essai automatique après
      RETRY_DELAYS, en se reconnectant si besoin ; au-delà, « erreur: … » (relancé plus tard).
    La pause entre deux envois évite d'être bloqué par Gmail comme expéditeur de masse.
    """
    settings = get_settings()
    if not settings.mail_enabled:
        raise MailNotConfigured("BREVO_API_KEY, ou SMTP_HOST, SMTP_USER et SMTP_PASSWORD, doivent être définis dans .env")
    if settings.brevo_api_key:
        return _send_all_brevo(settings.brevo_api_key, messages, pause_seconds)
    results: list[tuple[EmailMessage, str | None]] = []
    smtp = _connect(settings)
    try:
        for i, msg in enumerate(messages):
            if i and pause_seconds:
                time.sleep(pause_seconds)
            outcome: str | None = None
            for attempt in range(len(RETRY_DELAYS) + 1):
                try:
                    if smtp is None:
                        smtp = _connect(settings)
                    refused = smtp.send_message(msg)
                    outcome = "rejetee" if refused else None
                    break
                except smtplib.SMTPRecipientsRefused:
                    outcome = "rejetee"
                    break
                except smtplib.SMTPResponseException as exc:
                    if 500 <= exc.smtp_code < 600:
                        outcome = "rejetee"
                        break
                    outcome = f"erreur: {exc.__class__.__name__}"
                except (smtplib.SMTPServerDisconnected, OSError) as exc:
                    if smtp is not None:
                        _close(smtp)
                    smtp = None  # reconnexion au prochain essai
                    outcome = f"erreur: {exc.__class__.__name__}"
                except smtplib.SMTPException as exc:
                    outcome = f"erreur: {exc.__class__.__name__}"
                if attempt < len(RETRY_DELAYS):
                    time.sleep(RETRY_DELAYS[attempt])
            results.append((msg, outcome))
    finally:
        if smtp is not None:
            _close(smtp)
    return results


def _send_one_brevo(api_key: str, msg: EmailMessage) -> str | None:
    """Un message, avec les mêmes nouveaux essais que le SMTP. Renvoie None, « rejetee » ou « erreur: … »."""
    outcome: str | None = None
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            mail_brevo.send(api_key, msg)
            return None
        except mail_brevo.BrevoRejected:
            return "rejetee"
        except mail_brevo.BrevoTemporaryError as exc:
            outcome = f"erreur: {exc}"
        if attempt < len(RETRY_DELAYS):
            time.sleep(RETRY_DELAYS[attempt])
    return outcome


def _send_all_brevo(api_key: str, messages: Iterable[EmailMessage], pause_seconds: float) -> list[tuple[EmailMessage, str | None]]:
    """Comme send_all en SMTP, par l'API HTTPS de Brevo. Clé ou expéditeur refusés : MailNotConfigured."""
    messages = list(messages)
    try:
        if not messages:
            mail_brevo.check_key(api_key)  # appel « à vide » : vérifie la clé avant de créer des jetons
            return []
        results: list[tuple[EmailMessage, str | None]] = []
        for i, msg in enumerate(messages):
            if i and pause_seconds:
                time.sleep(pause_seconds)
            results.append((msg, _send_one_brevo(api_key, msg)))
        return results
    except mail_brevo.BrevoConfigError as exc:
        raise MailNotConfigured(str(exc)) from exc
    except mail_brevo.BrevoTemporaryError as exc:  # vérification de la clé impossible (réseau)
        raise OSError(str(exc)) from exc


def deliver_invitations(db, round_, issued, election_title: str, pause_seconds: float = 1.0) -> dict[str, int]:
    """Envoie les invitations générées et enregistre le statut de chaque envoi (§6.5)."""
    from app.elections import _aware, now
    from app.models import VotingToken
    from app.security import hash_voting_token

    messages = {
        token: build_invitation(
            s.email,
            s.first_names.split(" ")[0],
            token,
            election_title,
            round_.number,
            _aware(round_.closes_at),
            opens_at=_aware(round_.opens_at),
        )
        for s, token in issued
    }
    by_message = {id(m): t for t, m in messages.items()}
    counts = {"envoyee": 0, "rejetee": 0, "erreur": 0}
    for msg, error in send_all(messages.values(), pause_seconds):
        token = by_message[id(msg)]
        vt = db.query(VotingToken).filter(VotingToken.token_hash == hash_voting_token(token)).one()
        status = "envoyee" if error is None else ("rejetee" if error == "rejetee" else "erreur")
        vt.email_status, vt.sent_at = status, now()
        counts[status] += 1
    db.commit()
    return counts
