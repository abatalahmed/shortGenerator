"""Décliner un projet dans une autre langue, sans le refaire.

Les plans, le montage et le minutage restent valables : seules les répliques,
les textes à l'écran et le référencement changent. Le projet traduit est un
projet à part entière, avec ses propres prises de voix — une traduction lue
avec la voix d'origine s'entend immédiatement.
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from . import formats, script_gen
from .config import EFFORT_CLI, PROJETS
from .utils import Echec, avertir, ecrire_script, info, slugifier

LANGUES = {
    "en-GB": "anglais britannique",
    "en-US": "anglais américain",
    "es-ES": "espagnol d'Espagne",
    "de-DE": "allemand",
}

SYSTEME = """Tu adaptes un script de vidéo courte d'une langue à une autre.

Ce n'est pas de la traduction mot à mot : le script doit sonner comme s'il avait \
été écrit dans la langue d'arrivée. Tu gardes le sens, le rythme, la structure \
beat par beat, et surtout la longueur — une réplique deux fois plus longue \
désynchronise l'image.

Règles :
- Le registre reste parlé, direct, tutoiement là où la langue le permet.
- Les comparaisons du quotidien s'adaptent : une unité, une marque ou une \
référence qui ne parle pas au public d'arrivée est remplacée par son équivalent.
- Les nombres se disent comme on les dit à l'oral dans la langue d'arrivée.
- Le `texte_ecran` reste court, en majuscules, 2 à 5 mots.
- Les hashtags et le référencement sont refaits pour la langue d'arrivée : on ne \
traduit pas un mot-clé, on cherche celui que les gens tapent vraiment.

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

GABARIT = """{
  "titre": "titre interne, dans la langue d'arrivée",
  "accroche_ecran": "3 à 6 mots en majuscules",
  "beats": [{"id": "id inchangé", "texte": "...", "texte_ecran": "..."}],
  "legende": "légende de publication",
  "hashtags": ["#..."],
  "seo": {
    "titre_publication": "...",
    "mot_cle_principal": "ce que les gens tapent vraiment dans cette langue",
    "requetes": ["..."],
    "description": "...",
    "texte_couverture": "..."
  }
}"""


def _demande(script: dict, langue: str) -> str:
    lignes = [f"Langue d'arrivée : {LANGUES.get(langue, langue)} ({langue}).", "",
              f"Titre actuel : {script.get('titre')}", "",
              "Répliques, dans l'ordre :", ""]
    for beat in script["beats"]:
        locuteur = beat.get("locuteur")
        marque = f" [{locuteur}]" if locuteur else ""
        lignes.append(f'  {beat["id"]}{marque} : {beat["texte"]}')
        lignes.append(f'      texte à l\'écran : {beat.get("texte_ecran", "")}')
    lignes += ["", f"Légende : {script.get('legende', '')}",
               f"Hashtags : {' '.join(script.get('hashtags') or [])}", "",
               "Réponds exactement sous cette forme :", "", GABARIT]
    return "\n".join(lignes)


def traduire(slug: str, langue: str = "en-GB", modele: str = "",
             effort: str = EFFORT_CLI, copier_plans: bool = True) -> tuple[str, dict]:
    """Crée le projet jumeau dans la langue demandée."""
    if langue not in LANGUES:
        raise Echec(f"Langue non gérée : {langue}. Disponibles : {', '.join(LANGUES)}")
    source = PROJETS / slug
    if not source.is_dir():
        raise Echec(f"Projet inconnu : {slug}")
    original = json.loads((source / "script.json").read_text(encoding="utf-8"))

    if original.get("langue", "fr-FR") == langue:
        raise Echec(f"Ce projet est déjà en {langue}.")
    if original.get("traduit_de"):
        avertir(f"{slug} est lui-même une traduction : on part de son texte, "
                f"pas de l'original {original['traduit_de']}.")

    reponse = script_gen.demander_json(SYSTEME, _demande(original, langue), modele, effort)
    par_id = {b.get("id"): b for b in reponse.get("beats") or []}
    manquants = [b["id"] for b in original["beats"] if b["id"] not in par_id]
    if manquants:
        raise Echec(f"Répliques non traduites : {', '.join(manquants)}")

    traduit = json.loads(json.dumps(original))      # copie profonde
    for beat in traduit["beats"]:
        maj = par_id[beat["id"]]
        beat["texte"] = maj.get("texte") or beat["texte"]
        beat["texte_ecran"] = maj.get("texte_ecran") or beat.get("texte_ecran", "")
    for champ in ("titre", "accroche_ecran", "legende"):
        if reponse.get(champ):
            traduit[champ] = reponse[champ]
    if reponse.get("hashtags"):
        traduit["hashtags"] = [h if h.startswith("#") else f"#{h}"
                               for h in reponse["hashtags"]][:5]
    if isinstance(reponse.get("seo"), dict):
        traduit["seo"] = reponse["seo"]

    traduit["langue"] = langue
    traduit["traduit_de"] = slug
    traduit["cree_le"] = date.today().isoformat()
    # La locale complète, pas seulement la langue : sans ça, en-GB et en-US
    # produisent le même dossier et la seconde traduction écrase la première.
    nouveau = slugifier(f"{traduit.get('titre') or slug}-{langue.lower()}")
    if nouveau == slug:
        nouveau = slugifier(f"{slug}-{langue.lower()}")
    traduit["slug"] = nouveau
    ecrire_script(nouveau, traduit)

    if copier_plans:
        _reprendre_les_plans(source, PROJETS / nouveau)
    info(f"projet {langue} : {PROJETS / nouveau}")
    f = formats.charger(traduit.get("format"))
    if not (f.get("voix_par_langue") or {}).get(langue):
        avertir(f"⚠ AUCUNE VOIX {langue} pour ce format — la synthèse lira le texte "
                f"avec la voix d'origine, donc avec le mauvais accent.")
        avertir(f"   Ajoute « {langue} » dans voix_par_langue de data/formats.json.")
    return nouveau, traduit


def _reprendre_les_plans(source: Path, cible: Path) -> None:
    """Les images sont les mêmes : seule la bande son change."""
    if source.resolve() == cible.resolve():
        return
    repris = 0
    for dossier in ("visuels", "variantes"):
        origine = source / dossier
        if not origine.is_dir():
            continue
        (cible / dossier).mkdir(parents=True, exist_ok=True)
        for fichier in origine.glob("*.*"):
            destination = cible / dossier / fichier.name
            if destination.exists() or fichier.resolve() == destination.resolve():
                continue
            shutil.copy2(fichier, destination)
            repris += 1
    for fiche in ("tournage.json", "tournage.md"):
        depart, arrivee = source / fiche, cible / fiche
        if depart.exists() and depart.resolve() != arrivee.resolve():
            shutil.copy2(depart, arrivee)
    info(f"{repris} fichiers de plans repris depuis le projet d'origine")
