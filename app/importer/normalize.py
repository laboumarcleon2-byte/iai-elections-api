"""Normalisation des valeurs saisies par les étudiants dans les fichiers Excel.

Les étudiants écrivent la même chose de mille façons (« glsi », « Génie logiciel », « L3 », « licence3 »…) :
ces fonctions ramènent chaque saisie à la valeur officielle du référentiel, ou renvoient None si c'est impossible.
"""

import re
import unicodedata

from email_validator import EmailNotValidError, validate_email

from app.referentiel import FILIERES, NIVEAUX


def simplify(value: object) -> str:
    """Minuscules, sans accents, sans ponctuation ni espaces superflus : « Génie-Logiciel » → « genie logiciel »."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def clean_spaces(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def normalize_last_name(value: object) -> str:
    return clean_spaces(value).upper()


def normalize_first_names(value: object) -> str:
    """« kossi  edem » → « Kossi Edem » (garde les traits d'union : « Jean-Marc »)."""
    words = clean_spaces(value).split(" ")
    return " ".join("-".join(p[:1].upper() + p[1:].lower() for p in w.split("-")) for w in words if w)


def normalize_email(value: object) -> str | None:
    raw = clean_spaces(value).lower()
    if not raw:
        return None
    try:
        return validate_email(raw, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return None


# Numéros togolais : 8 chiffres. Mobiles 70-79 et 90-99, fixes 2x. Indicatif +228 facultatif à la saisie.
_PHONE = re.compile(r"^(?:\+?228|00228)?([279]\d{7})$")


def normalize_phone(value: object) -> str | None:
    raw = str(value or "").strip()
    if re.fullmatch(r"\d+\.0", raw):  # Excel transforme parfois le numéro en nombre décimal
        raw = raw[:-2]
    raw = re.sub(r"[\s.\-()/]", "", raw)
    match = _PHONE.match(raw)
    return f"+228{match.group(1)}" if match else None


_FILIERE_ALIASES = {
    "tc": "TC",
    "tronc commun": "TC",
    "glsi": "GLSI",
    "gl": "GLSI",
    "genie logiciel": "GLSI",
    "genie logiciel et systeme d information": "GLSI",
    "genie logiciel et systemes d information": "GLSI",
    "asr": "ASR",
    "administration systeme et reseau": "ASR",
    "administration systemes et reseaux": "ASR",
    "administration systeme et reseaux": "ASR",
}
for _code, _info in FILIERES.items():
    _FILIERE_ALIASES[simplify(_info["label"])] = _code


def normalize_filiere(value: object) -> str | None:
    return _FILIERE_ALIASES.get(simplify(value))


def normalize_niveau(value: object) -> str | None:
    """« L1 », « licence 1 », « Licence1 », « 1 », « 1ère année » → « Licence 1 »."""
    s = simplify(value).replace(" ", "")
    match = re.fullmatch(r"(?:licence|l)?([123])(?:ere|er|eme|e)?(?:annee)?", s)
    if not match:
        return None
    niveau = f"Licence {match.group(1)}"
    return niveau if niveau in NIVEAUX else None
