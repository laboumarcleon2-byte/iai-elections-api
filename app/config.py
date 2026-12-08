"""Configuration de l'API, lue dans les variables d'environnement (ou le fichier .env en local)."""

import os
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Base de données Neon (PostgreSQL). Adresse « pooled » (…-pooler…) pour l'API,
    # adresse directe pour les migrations Alembic. Toujours avec sslmode=require.
    database_url: str = "sqlite:///./dev.db"
    database_url_direct: str | None = None
    # Connexions ouvertes par copie de l'API (voir app/db.py). Le « pooler » de Neon en accepte des milliers.
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Clé de signature des sessions de l'administrateur CEEI (longue chaîne aléatoire, jamais commitée).
    session_secret: str = "a-changer-en-production"

    # Origines autorisées à appeler l'API depuis un navigateur (le frontend).
    cors_origins: list[str] = ["http://localhost:3000"]

    environment: str = "development"

    # Envoi des e-mails (Gmail : mot de passe d'application, jamais le mot de passe du compte).
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    # Envoi par l'API HTTPS de Brevo, prioritaire sur le SMTP quand elle est définie : nécessaire sur les
    # hébergeurs qui bloquent le SMTP sortant (Railway hors offre Pro). L'expéditeur MAIL_FROM doit être validé dans Brevo.
    brevo_api_key: str | None = None

    @field_validator("smtp_password")
    @classmethod
    def _sans_espaces(cls, v: str | None) -> str | None:
        # Google affiche le mot de passe d'application par groupes de 4 (« abcd efgh … ») : on retire les espaces.
        return v.replace(" ", "").strip("\"'") if v else v
    mail_from: str = "CEEI IAI-Togo <noreply@example.com>"
    # Gmail gratuit : environ 500 destinataires par 24 h, au-delà le compte est bloqué un jour (codes de
    # connexion compris). Les invitations s'arrêtent à cette limite et reprennent le lendemain.
    mail_daily_limit: int = 450
    # Clé des tâches planifiées (Vercel Cron l'envoie dans « Authorization: Bearer … »). Absente : tâches désactivées.
    cron_secret: str | None = None
    # Secret partagé avec le relais Next.js (même valeur que RELAY_SECRET côté frontend) : le relais le joint
    # à chaque appel avec l'adresse IP du visiteur. Obligatoire en production hors Vercel.
    relay_secret: str | None = None
    # Adresse du site, utilisée pour construire les liens d'invitation.
    frontend_url: str = "http://localhost:3000"

    @property
    def mail_enabled(self) -> bool:
        return bool(self.brevo_api_key) or bool(self.smtp_host and self.smtp_user and self.smtp_password)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def check_production(self) -> None:
        """Refuse de démarrer en production avec une configuration dangereuse."""
        if not self.is_production:
            return
        problems = []
        if self.session_secret == "a-changer-en-production" or len(self.session_secret) < 32:
            problems.append("SESSION_SECRET absent ou trop court (32 caractères minimum)")
        if any(o == "*" or o.startswith("http://") for o in self.cors_origins):
            problems.append("CORS_ORIGINS doit lister des adresses https précises")
        if self.database_url.startswith("sqlite"):
            problems.append("DATABASE_URL pointe vers SQLite")
        if not os.environ.get("VERCEL") and len(self.relay_secret or "") < 32:
            # Sans lui, tous les visiteurs ont l'adresse du relais : la limitation anti-abus bloquerait tout le monde.
            problems.append("RELAY_SECRET absent ou trop court (32 caractères minimum, même valeur que le frontend)")
        if problems:
            raise RuntimeError("Configuration de production refusée : " + " ; ".join(problems))

    @property
    def sqlalchemy_url(self) -> str:
        """Neon fournit des adresses « postgresql:// » : on force le pilote psycopg 3."""
        return _with_psycopg(self.database_url)

    @property
    def sqlalchemy_url_direct(self) -> str:
        return _with_psycopg(self.database_url_direct or self.database_url)


def _with_psycopg(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
