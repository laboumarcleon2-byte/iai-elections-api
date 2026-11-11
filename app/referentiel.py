"""Référentiel de l'IAI-Togo : filières, niveaux et postes (cahier des charges §4.1 et §5.2).

Mêmes valeurs que le frontend (frontend/src/lib/referentiel.ts et src/mock/data.ts).
"""

NIVEAUX = ("Licence 1", "Licence 2", "Licence 3")

# Chaque filière n'existe qu'à certains niveaux : Tronc Commun en L1-L2, spécialités en L3.
FILIERES: dict[str, dict] = {
    "TC": {"label": "Tronc Commun", "niveaux": ("Licence 1", "Licence 2")},
    "GLSI": {"label": "Génie Logiciel et Systèmes d'Information", "niveaux": ("Licence 3",)},
    "ASR": {"label": "Administration Systèmes et Réseaux", "niveaux": ("Licence 3",)},
}


def is_valid_combo(filiere: str, niveau: str) -> bool:
    return filiere in FILIERES and niveau in FILIERES[filiere]["niveaux"]


# Postes officiels du Comité des étudiants, dans l'ordre d'affichage.
POSTES: list[dict] = [
    {"id": "president", "title": "Président(e)", "description": "Représente les étudiants auprès de l'administration et coordonne le Comité."},
    {"id": "vice-president", "title": "Vice-président(e)", "description": "Assiste le président et le remplace en cas d'absence."},
    {"id": "secretaire", "title": "Secrétaire", "description": "Rédige les comptes rendus et assure la communication du Comité."},
    {"id": "vice-secretaire", "title": "Vice-secrétaire", "description": "Assiste le secrétaire et le remplace en cas d'absence."},
    {"id": "tresorier", "title": "Trésorier(ère)", "description": "Gère le budget du Comité et rend compte des dépenses."},
    {"id": "vice-tresorier", "title": "Vice-trésorier(ère)", "description": "Assiste le trésorier et le remplace en cas d'absence."},
    {"id": "caca", "title": "Chargé(e) des activités culturelles et artistiques (CACA)", "description": "Organise les activités culturelles, artistiques et festives des étudiants."},
    {"id": "vice-caca", "title": "Vice-chargé(e) des activités culturelles et artistiques (vice-CACA)", "description": "Assiste le CACA et le remplace en cas d'absence."},
]
