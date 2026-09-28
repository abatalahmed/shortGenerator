"""Rendre les plans visuels exacts, beat par beat.

Un plan écrit en même temps que le texte reste souvent au niveau du thème :
« une climatisation », « des données qui circulent ». Le générateur produit alors
une scène plausible mais à côté du propos. Ce module relit chaque réplique, juge
si son plan nomme vraiment ce dont elle parle, et réécrit ceux qui restent vagues.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import formats, script_gen
from .config import EFFORT_CLI
from .utils import Echec, avertir, ecrire_script, info

# Formules qui trahissent un plan pensé au niveau du thème, pas de la réplique.
VAGUE = ("concept", "symbolis", "représentation de", "illustration de", "métaphore",
         "abstrait", "ambiance générale", "évoque", "suggère l'idée", "plan d'illustration")
# Objets qui trahissent une analogie prise au pied de la lettre : ils arrivent
# quand le plan illustre la comparaison de la réplique au lieu de son sujet.
ANALOGIES = ("entonnoir", "gobelet", "sablier", "balance", "domino", "robinet",
             "tuyau d'arrosage", "autoroute", "file d'attente", "boîte aux lettres")
LONGUEUR_MIN = 60


def diagnostiquer(script: dict) -> list[dict]:
    """Repère les plans trop courts, trop abstraits, ou dupliqués."""
    vus: dict[str, str] = {}
    soupcons = []
    for beat in script["beats"]:
        visuel = (beat.get("visuel") or "").strip()
        motifs = []
        if not visuel:
            motifs.append("aucun plan")
        else:
            if len(visuel) < LONGUEUR_MIN:
                motifs.append(f"trop court ({len(visuel)} caractères)")
            minuscule = visuel.lower()
            for mot in VAGUE:
                if mot in minuscule:
                    motifs.append(f"formulation abstraite (« {mot} »)")
                    break
            for objet in ANALOGIES:
                if objet in minuscule:
                    motifs.append(f"analogie prise au mot (« {objet} »)")
                    break
            empreinte = re.sub(r"[^a-zéèêàçùîô ]", "", minuscule)[:70]
            if empreinte in vus:
                motifs.append(f"quasi identique au plan de « {vus[empreinte]} »")
            vus[empreinte] = beat["id"]
        if motifs:
            soupcons.append({"beat": beat["id"], "motifs": motifs})
    return soupcons


SYSTEME = """Tu écris des prompts de génération vidéo, un par réplique.

Ta seule obsession : que la scène montre EXACTEMENT ce dont la réplique parle.

Règles :
- Tu nommes les objets réels en jeu, avec leur matière et leur état : « le tuyau \
d'évacuation en PVC blanc, plié sous l'unité intérieure » et non « le système \
d'évacuation ». Si la réplique cite une pièce, cette pièce est à l'image.
- Tu décris une action ou un changement d'état VISIBLE : une goutte qui tombe, \
du givre qui fond, une gaine qui s'écrase, un voyant qui s'allume.
- Tu donnes la position de la caméra, la distance au sujet, et la lumière.
- Un prompt qui conviendrait aussi bien à une autre réplique de la même vidéo est \
raté. Chaque plan doit être impossible à confondre avec ses voisins.
- Interdits : « concept », « symbolise », « représentation de », « illustration \
de », « métaphore », « ambiance générale ».
- Une réplique qui compare n'autorise pas un plan qui compare. Si le texte dit \
« le débit se divise comme l'eau dans un entonnoir », le plan montre LE CÂBLE \
et la rue, pas un entonnoir et des gobelets. L'analogie vit dans la voix ; \
l'image, elle, reste sur l'objet réel du sujet, sinon le spectateur regarde une \
scène de cuisine pendant qu'on lui parle de réseau.
- Aucun texte, chiffre, logo ni sous-titre dans l'image.

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

GABARIT = """{
  "plans": [
    {"id": "id du beat", "visuel": "le plan exact, 2 à 3 phrases", "objets": ["objets nommés à l'image"]}
  ]
}"""


def _demande(script: dict, format_: dict, cibles: list[str]) -> str:
    lignes = [f"Vidéo : {script.get('titre')}",
              f"Sujet : {script.get('sujet') or script.get('titre')}",
              "Tous les plans restent dans cet univers concret.", ""]
    if format_.get("personnages"):
        lignes += ["Personnages présents dans les plans : "
                   + ", ".join(p["role"] for p in format_["personnages"]), ""]
    lignes.append("Répliques à illustrer :\n")
    for beat in script["beats"]:
        if beat["id"] not in cibles:
            continue
        lignes.append(f'  [{beat["id"]}] « {beat["texte"]} »')
        lignes.append(f'      plan actuel, à remplacer : {beat.get("visuel") or "(aucun)"}')
    lignes += ["", "Réponds exactement sous cette forme :", "", GABARIT]
    return "\n".join(lignes)


def preciser(slug: str, projet: Path, script: dict, tout: bool = False,
             modele: str = "", effort: str = EFFORT_CLI) -> list[dict]:
    """Réécrit les plans vagues — ou tous, si on le demande."""
    soupcons = diagnostiquer(script)
    for s in soupcons:
        avertir(f"{s['beat']} : {', '.join(s['motifs'])}")
    cibles = ([b["id"] for b in script["beats"]] if tout
              else [s["beat"] for s in soupcons])
    if not cibles:
        info("Tous les plans nomment déjà leur sujet.")
        return []

    format_ = formats.charger(script.get("format"))
    reponse = script_gen.demander_json(
        SYSTEME, _demande(script, format_, cibles), modele, effort)

    par_id = {b["id"]: b for b in script["beats"]}
    changes = []
    for plan in reponse.get("plans", []):
        beat = par_id.get(plan.get("id"))
        visuel = (plan.get("visuel") or "").strip()
        if not beat or not visuel:
            continue
        info(f"{beat['id']:<8} {visuel[:78]}")
        if plan.get("objets"):
            info(f"{'':8} objets : {', '.join(plan['objets'][:6])}")
        beat["visuel"] = visuel
        changes.append({"beat": beat["id"], "visuel": visuel})
    if changes:
        ecrire_script(slug, script)
        _synchroniser_tournage(projet, changes)
    return changes


def _synchroniser_tournage(projet: Path, changes: list[dict]) -> None:
    """Répercute les plans réécrits dans le plan de tournage.

    La génération lit `tournage.json` en priorité : sans cette mise à jour, un
    plan corrigé ici repart quand même avec l'ancienne description, et la
    correction reste invisible.
    """
    fiche = projet / "tournage.json"
    if not fiche.exists():
        return
    try:
        plan = json.loads(fiche.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        avertir("tournage.json illisible : il garde ses anciens prompts.")
        return
    par_id = {c["beat"]: c["visuel"] for c in changes}
    touches = 0
    for entree in plan.get("plans", []):
        neuf = par_id.get(entree.get("id"))
        if neuf:
            entree["prompt_ia"] = neuf
            touches += 1
    if touches:
        fiche.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        info(f"{touches} prompts du plan de tournage mis à jour")
