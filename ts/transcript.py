"""Partir d'un transcript pour écrire un script original.

Le principe n'est pas de reformuler phrase à phrase : une paraphrase reste une
œuvre dérivée, et elle ne produit de toute façon jamais la structure de la
chaîne. Le module extrait ce qui n'appartient à personne — les faits, les
chiffres, les mécanismes — puis laisse l'écriture habituelle produire un script
neuf, avec son hook, sa rétention, son reveal et son CTA.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import script_gen
from .config import DUREE_CIBLE_S, EFFORT_CLI
from .utils import Echec, avertir, info

EXTENSIONS = {".txt", ".srt", ".vtt", ".md", ".text"}
TAILLE_MAX = 400_000

SYSTEME = """Tu analyses le transcript d'une vidéo pour en extraire la matière \
factuelle réutilisable.

Ce qui t'intéresse : les faits, les chiffres, les dates, les mécanismes, les \
noms propres, les unités. Ce sont des informations, elles n'appartiennent à \
personne.

Ce que tu ignores : la formulation, les tournures, l'ordre du récit, les \
transitions, les blagues, la personnalité de l'auteur. Tu ne recopies aucune \
phrase et tu ne la reformules pas non plus — tu relèves l'information nue.

Tu signales séparément ce qui te paraît douteux ou invérifiable : le script \
final ne doit pas hériter d'une erreur du transcript.

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

GABARIT = """{
  "sujet": "le sujet en une phrase courte, formulé à neuf",
  "angle": "un de : le-sais-tu | mythe-ou-realite | pourquoi | jamais-explique | anecdote",
  "faits": ["un fait nu par entrée, chiffres et unités compris"],
  "a_verifier": ["affirmation douteuse ou invérifiable relevée dans le transcript"]
}"""


def lire(chemin: Path) -> str:
    """Texte brut d'un transcript : .txt, .md, ou sous-titres .srt/.vtt."""
    if not chemin.is_file():
        raise Echec(f"Fichier introuvable : {chemin}")
    if chemin.suffix.lower() not in EXTENSIONS:
        raise Echec(f"Format non géré : {chemin.suffix}. Attendu : "
                    + ", ".join(sorted(EXTENSIONS)))
    if chemin.stat().st_size > TAILLE_MAX:
        raise Echec(f"Transcript trop volumineux ({chemin.stat().st_size / 1000:.0f} ko).")
    texte = chemin.read_text(encoding="utf-8", errors="replace")

    if chemin.suffix.lower() in {".srt", ".vtt"}:
        lignes = []
        for ligne in texte.splitlines():
            ligne = ligne.strip()
            if (not ligne or ligne.isdigit() or "-->" in ligne
                    or ligne.upper().startswith(("WEBVTT", "NOTE", "STYLE"))):
                continue
            lignes.append(re.sub(r"<[^>]+>", "", ligne))
        texte = " ".join(lignes)

    texte = re.sub(r"\s+", " ", texte).strip()
    if len(texte) < 80:
        raise Echec("Transcript trop court pour en tirer quoi que ce soit.")
    return texte


def extraire(texte: str, modele: str = "", effort: str = EFFORT_CLI) -> dict:
    """Sujet, angle et faits nus — sans une phrase de l'original."""
    demande = ("Voici le transcript à analyser. Relève-en la matière factuelle.\n\n"
               f"---\n{texte}\n---\n\nRéponds exactement sous cette forme :\n\n{GABARIT}")
    donnees = script_gen.demander_json(SYSTEME, demande, modele, effort)
    faits = [f for f in donnees.get("faits") or [] if isinstance(f, str) and f.strip()]
    if not faits:
        raise Echec("Aucun fait exploitable trouvé dans ce transcript.")
    donnees["faits"] = faits
    donnees.setdefault("a_verifier", [])
    if not donnees.get("sujet"):
        raise Echec("Sujet introuvable — le transcript est-il bien du texte suivi ?")
    info(f"{len(faits)} faits relevés · sujet : {donnees['sujet'][:70]}")
    for doute in donnees["a_verifier"][:4]:
        avertir(f"à vérifier : {doute[:90]}")
    return donnees


def nettoyer_texte(texte: str) -> str:
    """Transcript collé : mêmes nettoyages que pour un fichier de sous-titres."""
    lignes = []
    for ligne in texte.splitlines():
        ligne = ligne.strip()
        if (not ligne or ligne.isdigit() or "-->" in ligne
                or ligne.upper().startswith(("WEBVTT", "NOTE", "STYLE"))):
            continue
        lignes.append(re.sub(r"<[^>]+>", "", ligne))
    propre = re.sub(r"\s+", " ", " ".join(lignes)).strip()
    if len(propre) < 80:
        raise Echec("Transcript trop court pour en tirer quoi que ce soit.")
    return propre


def creer_projet(source: Path | str, duree: int = DUREE_CIBLE_S,
                 format_: str | None = None, angle: str | None = None,
                 modele: str = "", effort: str = EFFORT_CLI) -> tuple[str, dict]:
    """Transcript -> faits -> script original, au format de la chaîne.

    `source` est un chemin de fichier, ou directement le texte collé.
    """
    texte = lire(source) if isinstance(source, Path) else nettoyer_texte(source)
    matiere = extraire(texte, modele, effort)
    notes = ("Écris à partir de ces faits, sans reprendre aucune formulation "
             "d'origine ni leur ordre. Choisis ceux qui servent ton propos et "
             "ignore les autres :\n- " + "\n- ".join(matiere["faits"]))
    slug, script = script_gen.creer_projet(
        matiere["sujet"], angle or matiere.get("angle"), notes,
        False, modele, effort, duree, format_)
    # Les doutes relevés dans la source suivent le projet jusqu'à la publication.
    script["a_verifier"] = list(dict.fromkeys(
        (script.get("a_verifier") or []) + matiere["a_verifier"]))
    script["source"] = source.name if isinstance(source, Path) else "texte collé"
    script_gen.ecrire_script(slug, script)
    return slug, script
