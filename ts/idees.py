"""Étape 1 : proposer des sujets tournables.

Une idée n'est retenue que si elle est vraie, contre-intuitive, et **filmable
chez soi** : c'est la contrainte qui manque à la plupart des banques de sujets,
et celle qui décide si la vidéo se fait ou reste une note.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import formats, script_gen
from .config import EFFORT_CLI, RACINE
from .utils import Echec, info

FICHIER = RACINE / "data" / "idees.json"

SOCLE = """Tu proposes des sujets de vidéos TikTok courtes en français, pour une \
chaîne de {domaine}.

Un sujet n'est retenu que s'il coche les quatre cases :
- evergreen : jamais d'actualité, de politique, de santé ou de finance ;
- vrai et vérifiable, avec une source solide derrière ;
- contre-intuitif : le spectateur doit pouvoir se dire « je croyais l'inverse » ;
- explicable en 30 secondes sans jargon.

{contrainte_visuelle}

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

# Deux façons de fabriquer les images, donc deux contraintes opposées sur le
# choix des sujets : ce qui se filme chez soi n'est pas ce qui se dessine bien.
FILMABLE = """Tu privilégies franchement les sujets qui se **filment à la maison** \
avec un téléphone et des objets ordinaires : un miroir, un verre d'eau, une lampe, \
une feuille. Un sujet magnifique mais infilmable ne vaut rien pour cette chaîne."""

ILLUSTRABLE = """Les plans sont générés en illustration, pas filmés. Tu privilégies \
donc les sujets qui se **montrent** : un mécanisme, un trajet, une échelle, une \
comparaison visible. {personnages} Un sujet purement abstrait, sans rien à mettre \
à l'image, ne vaut rien pour cette chaîne."""


def systeme(format_: dict) -> str:
    if format_.get("personnages"):
        roles = " et ".join(p["role"] for p in format_["personnages"])
        contrainte = ILLUSTRABLE.format(
            personnages=f"Les scènes mettent en situation {roles}, qui manipulent, "
                        "montrent et comparent.")
    else:
        contrainte = FILMABLE
    return SOCLE.format(domaine=format_.get("domaine", "culture générale"),
                        contrainte_visuelle=contrainte)


SYSTEME = systeme(formats.charger())

GABARIT = """{
  "idees": [
    {
      "sujet": "formulation courte du sujet",
      "angle": "un de : le-sais-tu | mythe-ou-realite | pourquoi | jamais-explique | anecdote",
      "hook": "la première phrase de la vidéo, telle qu'elle serait dite",
      "pourquoi": "en une phrase, pourquoi ça accroche",
      "tournage": "facile | moyen | difficile",
      "materiel": ["ce qu'il faut pour fabriquer l'image : objets à filmer, ou éléments à montrer dans la scène"]
    }
  ]
}"""

TOURNAGE = ("facile", "moyen", "difficile")


def _demande(theme: str = "", nombre: int = 8, deja_faits: list[str] | None = None) -> str:
    lignes = [f"Propose {nombre} sujets."]
    if theme:
        lignes.append(f"Thème ou contrainte : {theme}")
    if deja_faits:
        lignes.append("Sujets déjà traités, à ne pas reproposer :")
        lignes += [f"- {s}" for s in deja_faits]
    lignes.append("\nRéponds exactement sous cette forme :\n")
    lignes.append(GABARIT)
    return "\n".join(lignes)


def prompt_complet(theme: str = "", nombre: int = 8, format_: str | None = None) -> str:
    f = formats.charger(format_)
    return f"{systeme(f)}\n\n---\n\n{_demande(theme, nombre, _deja_faits())}"


def _deja_faits() -> list[str]:
    from .config import PROJETS
    if not PROJETS.exists():
        return []
    sujets = []
    for d in PROJETS.iterdir():
        f = d / "script.json"
        if f.exists():
            try:
                sujets.append(json.loads(f.read_text(encoding="utf-8")).get("titre", d.name))
            except json.JSONDecodeError:
                continue
    return sujets


def _valider(donnees: dict) -> list[dict]:
    idees = donnees.get("idees")
    if not isinstance(idees, list) or not idees:
        raise Echec("Aucune idée dans la réponse.")
    propres = []
    for i, idee in enumerate(idees):
        if not idee.get("sujet"):
            raise Echec(f"Idée {i + 1} : champ `sujet` manquant.")
        idee.setdefault("angle", "le-sais-tu")
        idee.setdefault("hook", "")
        idee.setdefault("pourquoi", "")
        idee.setdefault("materiel", [])
        if idee.get("tournage") not in TOURNAGE:
            idee["tournage"] = "moyen"
        propres.append(idee)
    return propres


def _enregistrer(idees: list[dict]) -> None:
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    FICHIER.write_text(json.dumps(
        {"date": date.today().isoformat(), "idees": idees}, ensure_ascii=False, indent=2),
        encoding="utf-8")


def charger() -> list[dict]:
    if not FICHIER.exists():
        return []
    try:
        return json.loads(FICHIER.read_text(encoding="utf-8")).get("idees", [])
    except json.JSONDecodeError:
        return []


def proposer(theme: str = "", nombre: int = 8, modele: str = "",
             effort: str = EFFORT_CLI, format_: str | None = None) -> list[dict]:
    f = formats.charger(format_)
    info(f"format : {f['nom']}")
    idees = _valider(script_gen.demander_json(
        systeme(f), _demande(theme, nombre, _deja_faits()), modele, effort))
    _enregistrer(idees)
    info(f"{len(idees)} idées · {sum(1 for i in idees if i['tournage'] == 'facile')} faciles à filmer")
    return idees


def depuis_reponse(texte: str) -> list[dict]:
    """Idées obtenues ailleurs (copier-coller depuis une invite `agy`)."""
    idees = _valider(script_gen._extraire_json(texte))
    _enregistrer(idees)
    return idees
