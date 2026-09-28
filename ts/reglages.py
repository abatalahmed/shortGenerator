"""Réglages modifiables sans toucher au code.

`ts/config.py` donne les valeurs de départ ; ce fichier-ci garde ce que tu
changes depuis l'interface. Un seul réglage pour l'instant : le moteur
d'écriture, parce qu'il vaut pour toute la chaîne — écriture, idées, précision
des plans, attribution, traduction — et pas seulement pour le script.
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import MOTEUR_CLI, RACINE
from .utils import avertir

FICHIER = RACINE / "data" / "reglages.json"


def charger() -> dict:
    if not FICHIER.exists():
        return {}
    try:
        contenu = json.loads(FICHIER.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        avertir(f"réglages illisibles ({e}) — on repart des valeurs par défaut")
        return {}
    return contenu if isinstance(contenu, dict) else {}


def enregistrer(reglages: dict) -> None:
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    FICHIER.write_text(json.dumps(reglages, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")


def moteur() -> str:
    """Le moteur d'écriture actif : celui choisi dans l'interface, sinon celui
    du fichier de configuration."""
    return (charger().get("moteur") or MOTEUR_CLI or "agy").strip().lower()


def definir_moteur(nom: str) -> str:
    from .script_gen import MOTEURS
    from .utils import Echec

    voulu = (nom or "").strip().lower()
    if voulu not in MOTEURS:
        raise Echec(f"Moteur inconnu : {nom}. Disponibles : {', '.join(sorted(MOTEURS))}")
    r = charger()
    r["moteur"] = voulu
    enregistrer(r)
    return voulu
