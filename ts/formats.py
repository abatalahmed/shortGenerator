"""Formats de chaîne : domaine, écriture, personnages, charte visuelle.

Un format est ce qui rend deux vidéos reconnaissables comme venant de la même
chaîne. Il ne suffit pas de fixer un style dans un coin du code : la charte et
les personnages doivent redescendre dans le prompt d'écriture ET dans chaque
prompt visuel, sinon chaque plan repart de zéro et la série se défait.
"""
from __future__ import annotations

import json

from .config import RACINE
from .utils import Echec

FICHIER = RACINE / "data" / "formats.json"
BIBLE = RACINE / "data" / "personnages.json"
DEFAUT = "standard"


def _brut() -> dict[str, dict]:
    """Le fichier tel quel, gabarits cachés compris."""
    return json.loads(FICHIER.read_text(encoding="utf-8"))


def tous() -> dict[str, dict]:
    """Les formats proposables. Une clé commençant par `_` est un gabarit dont
    d'autres héritent, pas une chaîne : elle ne s'affiche nulle part."""
    return {c: v for c, v in _brut().items() if not c.startswith("_")}


def personnages_connus() -> dict[str, dict]:
    """La bible : les personnages récurrents, décrits une seule fois.

    Cinq catégories qui redécriraient chacune la même mascotte finiraient par
    la décrire différemment. Elles y renvoient donc par clé, et la description
    ne vit qu'à un endroit.
    """
    if not BIBLE.exists():
        return {}
    donnees = json.loads(BIBLE.read_text(encoding="utf-8"))
    return {c: v for c, v in donnees.items() if not c.startswith("_")}


def _resoudre_personnages(liste) -> list[dict]:
    """Remplace les renvois à la bible par les fiches complètes."""
    bible = personnages_connus()
    resolus = []
    for entree in liste or []:
        if isinstance(entree, str):
            fiche = bible.get(entree)
            if not fiche:
                raise Echec(f"Personnage inconnu dans la bible : {entree}. "
                            f"Connus : {', '.join(sorted(bible)) or '(aucun)'}")
            resolus.append({**fiche, "cle": entree})
        elif isinstance(entree, dict):
            resolus.append(entree)
    return resolus


def _fusionner(base: dict, dessus: dict) -> dict:
    """Fusion récursive : `dessus` l'emporte, mais clé par clé.

    Sans récursion, une catégorie qui ne desserre qu'un seul contrôle effacerait
    tous les autres réglages hérités. Les listes, elles, se remplacent en bloc :
    une catégorie qui redéclare ses personnages en veut exactement ceux-là.
    """
    resultat = dict(base)
    for cle, valeur in dessus.items():
        ancienne = resultat.get(cle)
        if isinstance(ancienne, dict) and isinstance(valeur, dict):
            resultat[cle] = _fusionner(ancienne, valeur)
        else:
            resultat[cle] = valeur
    return resultat


def charger(nom: str | None = None) -> dict:
    """Le format, gabarit parent fusionné et personnages résolus.

    `herite` permet aux catégories d'une même chaîne de partager charte
    visuelle, personnages et gabarits de publication : ce qu'elles déclarent
    en propre ne fait que remplacer la valeur héritée, clé par clé.
    """
    nom = nom or DEFAUT
    donnees = _brut()
    if nom.startswith("_") or nom not in donnees:
        dispo = ", ".join(c for c in donnees if not c.startswith("_"))
        raise Echec(f"Format inconnu : {nom}. Disponibles : {dispo}")

    fusionne: dict = {}
    vus: list[str] = []
    courant = nom
    while courant:
        if courant in vus:
            raise Echec(f"Héritage circulaire entre formats : {' → '.join(vus + [courant])}")
        vus.append(courant)
        socle = donnees.get(courant)
        if socle is None:
            raise Echec(f"Format parent introuvable : {courant}")
        fusionne = _fusionner(socle, fusionne)
        courant = socle.get("herite", "")

    fusionne.pop("herite", None)
    fusionne["personnages"] = _resoudre_personnages(fusionne.get("personnages"))
    return {**fusionne, "cle": nom}


def locuteurs(format_: dict) -> dict[str, dict]:
    """Personnages indexés par leur clé, pour retrouver la voix d'une réplique."""
    return {p["cle"]: p for p in (format_.get("personnages") or []) if p.get("cle")}


def locuteur_du_beat(format_: dict, beat: dict) -> str:
    """Qui parle : le locuteur écrit, sinon celui que le rôle implique.

    Les scripts écrits avant le passage au dialogue n'ont pas de locuteur. Le
    rôle suffit à trancher : c'est l'apprenti qui accroche, relance et conclut,
    le maître qui explique et révèle.
    """
    if beat.get("locuteur"):
        return beat["locuteur"]
    return (format_.get("locuteur_par_role") or {}).get(beat.get("role") or "", "")


def voix_du_beat(format_: dict, beat: dict, defaut: str, langue: str = "fr-FR") -> str:
    """La voix qui prononce ce beat, dans la langue du projet.

    Une version traduite ne peut pas garder la voix française : le moteur
    prononcerait de l'anglais avec un accent français. Chaque format déclare
    donc ses voix par langue, personnage par personnage.
    """
    cle = locuteur_du_beat(format_, beat)
    par_langue = (format_.get("voix_par_langue") or {}).get(langue) or {}
    if par_langue:
        return par_langue.get(cle) or par_langue.get("_defaut") or defaut
    personnage = locuteurs(format_).get(cle)
    return (personnage or {}).get("voix") or defaut


def couleur_du_beat(format_: dict, beat: dict, defaut: tuple) -> tuple:
    """La couleur de sous-titre du locuteur.

    Dans un dialogue, changer de couleur à chaque réplique dit qui parle sans
    écrire un nom : l'œil suit l'échange même sans le son.
    """
    personnage = locuteurs(format_).get(locuteur_du_beat(format_, beat))
    couleur = (personnage or {}).get("couleur")
    if isinstance(couleur, list) and len(couleur) == 3:
        return (*couleur, 255)
    return defaut


def reglages_voix(format_: dict, beat: dict, voix_defaut: str,
                  vitesse_defaut: str, langue: str = "fr-FR") -> dict:
    """Voix, hauteur et débit du locuteur de ce beat.

    Deux voix neuronales du même sexe et du même âge s'entendent pareil : la
    hauteur et le débit sont ce qui distingue vraiment un maître posé d'un
    apprenti vif. Sans eux, le dialogue sonne comme un monologue.
    """
    personnage = locuteurs(format_).get(locuteur_du_beat(format_, beat)) or {}
    return {
        "voix": voix_du_beat(format_, beat, voix_defaut, langue),
        "vitesse": personnage.get("vitesse") or vitesse_defaut,
        "pitch": personnage.get("pitch") or "+0Hz",
    }


def _sans_accents(texte: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower())
                   if unicodedata.category(c) != "Mn")


def personnages_du_plan(format_: dict, beat: dict, scene: str) -> list[dict]:
    """Ceux qui sont réellement dans ce plan.

    Décrire tout le monde à chaque plan était l'erreur : quand la scène ne
    montre que l'enfant et que le prompt exige aussi un renard, le générateur
    obéit en les FUSIONNANT — d'où les fillettes à oreilles de renard. On ne
    décrit donc que ceux que la scène nomme, plus le locuteur du beat.
    """
    tous = format_.get("personnages") or []
    if len(tous) <= 1:
        return tous
    texte = _sans_accents(scene or "")
    presents = []
    for p in tous:
        mots = [p["cle"], p.get("role", "")] + (p.get("mots") or [])
        if any(m and _sans_accents(m) in texte for m in mots):
            presents.append(p)
    if presents:
        # La scène a tranché : on lui fait confiance. Ajouter le locuteur ici
        # serait une erreur — sur une chanson en voix off, celui qui chante
        # n'est pas forcément à l'image.
        return presents
    # Personne de nommé : on se rabat sur le locuteur, puis sur tout le monde.
    locuteur = locuteurs(format_).get(locuteur_du_beat(format_, beat))
    return [locuteur] if locuteur else tous


def fiche_personnages(format_: dict, presents: list[dict] | None = None) -> str:
    """Les personnages du plan, décrits de façon identique d'une vidéo à l'autre.

    La description détaillée est ce qui fait retrouver la MÊME fillette et le
    MÊME renard d'une vidéo sur l'autre : elle ne bouge pas d'un mot.

    Ce qui a changé, c'est la façon de dire qu'ils restent distincts. Énumérer
    les parties du corps qu'un enfant ne doit pas emprunter à un animal faisait
    refuser le prompt par le studio, et répétait trois fois la même idée. Une
    seule phrase, tournée positivement, dit désormais la même chose.
    """
    personnages = presents if presents is not None else (format_.get("personnages") or [])
    if not personnages:
        return ""

    lignes = []
    for p in personnages:
        espece = f" ({p['espece']})" if p.get("espece") else ""
        lignes.append(f"{p['role'].upper()}{espece} : {p['description']}.")

    if len(personnages) == 1:
        tete = "Ce personnage est strictement identique dans toutes les vidéos : "
    else:
        tete = (f"Ces {len(personnages)} personnages sont strictement identiques "
                "dans toutes les vidéos ; chacun reste de son espèce, dans son "
                "propre corps, sans jamais se confondre avec l'autre : ")

    fin = (" Cette description fait foi : si la scène indique une autre tenue ou "
           "une autre couleur, c'est elle qui gagne.")
    return tete + " ".join(lignes) + fin
