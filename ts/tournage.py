"""Étape 3 : transformer le script en plan de tournage.

Les durées ne sont jamais demandées au modèle : elles se mesurent sur la voix
déjà enregistrée, ou s'estiment sur le texte. Le modèle s'occupe du cadrage, de
l'astuce de tournage et des mots-clés de banque d'images ; le module y ajoute
les secondes réelles et la marge à filmer.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import script_gen, voice
from .config import EFFORT_CLI
from .utils import Echec, duree_ou_none, duree_estimee, info

MARGE = 3.0      # secondes filmées en plus, pour avoir de quoi couper
DIFFICULTES = ("facile", "moyen", "difficile")

SYSTEME = """Tu prépares le tournage de vidéos TikTok verticales, filmées au \
téléphone par une seule personne, sans équipe et sans budget.

Ta règle première : **chaque plan doit être réalisable seul, chez soi, avec des \
objets ordinaires.** Un plan qui demande un drone, un studio, un figurant ou un \
accessoire introuvable est un mauvais plan, même s'il est beau. Quand le script \
décrit un plan compliqué, tu proposes l'équivalent simple qui dit la même chose.

Tu sais aussi qu'un plan tourné chez soi, un peu imparfait, retient mieux qu'une \
image de banque anonyme — surtout quand le plan EST la démonstration.

Pour chaque plan tu donnes : le cadrage (où se met le téléphone, ce qu'on voit), \
l'action (ce qui se passe pendant le plan), une astuce concrète, et des mots-clés \
de banque d'images EN ANGLAIS pour ceux qui ne filmeront pas.

Le champ `prompt_ia` est le plus exigeant : il doit être assez précis pour qu'un \
générateur produise EXACTEMENT la scène dont parle la réplique, et rien d'autre. \
Tu y nommes les objets réels en jeu, leur matière et leur état, l'action visible, \
la position de la caméra et la lumière. Un prompt qui conviendrait aussi bien à \
un autre beat de la même vidéo est un mauvais prompt : recommence-le.

Aucun `prompt_ia` ne demande de texte dans l'image — ni titre, ni sous-titre, \
ni mot affiché, ni typographie, ni bulle : ils sont ajoutés au montage.

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

GABARIT = """{
  "materiel": ["objets nécessaires, en tout et pour tout"],
  "reglages": ["3 à 5 réglages de téléphone utiles à ce tournage précis"],
  "plan_cle": "id du plan à ne surtout pas rater, et pourquoi en une phrase",
  "plans": [
    {
      "id": "doit reprendre exactement l'id du beat",
      "cadrage": "où se pose le téléphone, ce qui entre dans le cadre",
      "action": "ce qui se passe pendant le plan",
      "astuce": "le piège à éviter ou le raccourci qui sauve du temps",
      "repli": "variante encore plus simple si le plan principal coince",
      "difficulte": "facile | moyen | difficile",
      "mots_cles_stock": ["3 recherches en anglais"],
      "prompt_ia": "prompt de génération vidéo, en français, sans texte incrusté"
    }
  ]
}"""


def _durees(projet: Path, script: dict) -> dict[str, float]:
    durees = {}
    for beat in script["beats"]:
        reelle = duree_ou_none(voice.chemin(projet, beat["id"]))
        durees[beat["id"]] = reelle or duree_estimee(beat.get("texte", ""))
    return durees


def _consignes_serie(format_: dict) -> str:
    """Ce que le plan de tournage doit savoir de la chaîne.

    Sans ce bloc, l'étape de tournage réécrivait les scènes en oubliant les
    personnages récurrents : on obtenait « un jeune enfant en pyjama » au lieu
    de la fillette de la bible, et la mascotte disparaissait purement et
    simplement. Les plans d'une même série n'avaient alors plus rien en commun.
    """
    personnages = format_.get("personnages") or []
    if not personnages:
        return ""
    fiches = "\n".join(
        f"  - « {p['cle']} » ({p['role']}) : {p['description']}."
        + (f" C'est {p['espece']}." if p.get("espece") else "")
        for p in personnages)
    return f"""
Cette chaîne a des PERSONNAGES RÉCURRENTS. Ils reviennent de vidéo en vidéo,
toujours identiques, et c'est ce qui la rend reconnaissable :

{fiches}

Règles absolues pour le champ `prompt_ia` :
- Tu NOMMES explicitement les personnages présents dans le plan, avec le nom
  donné ci-dessus (« la mascotte », « l'enfant »…). Jamais « un enfant »,
  « une petite fille », « un animal » : ce sont CES personnages-là.
- Tu ne décris jamais leur apparence ni leurs vêtements : elle est fixée
  ailleurs et s'ajoute automatiquement. Décrire une autre tenue la contredit.
- Tu ne mets dans un plan que les personnages qui y jouent vraiment. Un plan
  peut n'en contenir aucun : dis-le alors clairement (objets seuls, décor seul).
- Ces personnages ne fusionnent jamais entre eux.
- JAMAIS de texte dans l'image : ni titre, ni sous-titre, ni mot affiché, ni
  typographie animée, ni bulle de dialogue, ni lettres. Les sous-titres et les
  mots-clés sont ajoutés au montage ; s'ils viennent aussi de l'image, ils se
  superposent et deviennent illisibles. Montre l'idée par l'action.

Les plans ne sont pas filmés au téléphone : ils sont générés en image de
synthèse. Ignore les contraintes de tournage à la maison, le matériel et les
réglages d'appareil — remplis ces champs d'une ligne, ils ne servent pas ici.
La charte visuelle de la chaîne, qui s'ajoute elle aussi automatiquement :
{format_.get("charte_visuelle", "")}
"""


def _demande(script: dict, durees: dict[str, float],
             format_: dict | None = None) -> str:
    lignes = [f"Vidéo : {script.get('titre')}", ""]
    if format_ and (consignes := _consignes_serie(format_)):
        lignes += [consignes, ""]
    for beat in script["beats"]:
        lignes.append(f"[{beat['id']}] {durees[beat['id']]:.1f}s — {beat['texte']}")
        lignes.append(f"    plan envisagé : {beat.get('visuel') or '(aucun)'}")
    lignes.append("\nPrépare le tournage de ces plans. Réponds exactement sous cette forme :\n")
    lignes.append(GABARIT)
    return "\n".join(lignes)


def prompt_complet(projet: Path, script: dict) -> str:
    from . import formats
    f = formats.charger(script.get("format"))
    return f"{SYSTEME}\n\n---\n\n{_demande(script, _durees(projet, script), f)}"


def _valider(donnees: dict, script: dict) -> dict:
    plans = donnees.get("plans")
    if not isinstance(plans, list) or not plans:
        raise Echec("Aucun plan dans la réponse.")
    connus = {b["id"] for b in script["beats"]}
    par_id = {}
    for plan in plans:
        if plan.get("id") not in connus:
            raise Echec(f"Plan inconnu : « {plan.get('id')} ».")
        for champ in ("cadrage", "action"):
            if not plan.get(champ):
                raise Echec(f"Plan {plan['id']} : champ `{champ}` manquant.")
        if plan.get("difficulte") not in DIFFICULTES:
            plan["difficulte"] = "moyen"
        plan.setdefault("astuce", "")
        plan.setdefault("repli", "")
        plan.setdefault("mots_cles_stock", [])
        plan.setdefault("prompt_ia", "")
        par_id[plan["id"]] = plan
    manquants = connus - set(par_id)
    if manquants:
        raise Echec(f"Plans absents de la réponse : {', '.join(sorted(manquants))}")
    donnees["plans"] = [par_id[b["id"]] for b in script["beats"]]   # ordre du script
    donnees.setdefault("materiel", [])
    donnees.setdefault("reglages", [])
    donnees.setdefault("plan_cle", "")
    return donnees


def rendre(projet: Path, script: dict, plan: dict, durees: dict[str, float]) -> Path:
    """Écrit tournage.md : la fiche qu'on garde sur son téléphone en filmant."""
    par_id = {b["id"]: b for b in script["beats"]}
    total = sum(durees.values())
    l = [f"# Plan de tournage — {script.get('titre')}", "",
         f"Durée visée : ~{total:.0f} s. Filme **{MARGE:.0f} secondes de plus** que la durée "
         "indiquée sur chaque plan, le montage coupe au cadre près.", ""]
    if plan["materiel"]:
        l += ["**Matériel :** " + ", ".join(plan["materiel"]), ""]
    if plan["reglages"]:
        l += ["**Réglages :**", ""] + [f"- {r}" for r in plan["reglages"]] + [""]
    if plan["plan_cle"]:
        l += [f"**À ne pas rater :** {plan['plan_cle']}", ""]
    l.append("---")

    for p in plan["plans"]:
        beat = par_id[p["id"]]
        d = durees[p["id"]]
        l += ["", f"## {p['id']} · {d:.1f} s → filme {d + MARGE:.0f} s  "
              f"<sup>{p['difficulte']}</sup>", "",
              f"**Voix :** « {beat['texte']} »", "",
              f"**Cadrage.** {p['cadrage']}", "",
              f"**Action.** {p['action']}", ""]
        if p["astuce"]:
            l += [f"**Astuce.** {p['astuce']}", ""]
        if p["repli"]:
            l += [f"**Si ça coince.** {p['repli']}", ""]
        if p["mots_cles_stock"]:
            l += ["*Banque d'images :* " + ", ".join(f"`{m}`" for m in p["mots_cles_stock"]), ""]
        if p["prompt_ia"]:
            l += ["*Prompt génération :* " + p["prompt_ia"], ""]
        l.append(f"Fichier attendu : `visuels/{p['id']}.mp4`")
        l.append("")
        l.append("---")

    l += ["", "## Ensuite", "",
          "Dépose les fichiers dans `visuels/`, nommés par id de beat, ou glisse-les depuis",
          "l'interface web. Le recadrage 9:16, la coupe à la durée exacte et les sous-titres",
          "sont automatiques."]

    f = projet / "tournage.md"
    f.write_text("\n".join(l), encoding="utf-8")
    (projet / "tournage.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    info(f"Plan de tournage : {f}")
    return f


def preparer(projet: Path, script: dict, modele: str = "",
             effort: str = EFFORT_CLI) -> Path:
    durees = _durees(projet, script)
    from . import formats
    f = formats.charger(script.get("format"))
    plan = _valider(script_gen.demander_json(SYSTEME, _demande(script, durees, f),
                                             modele, effort),
                    script)
    faciles = sum(1 for p in plan["plans"] if p["difficulte"] == "facile")
    info(f"{len(plan['plans'])} plans · {faciles} faciles")
    return rendre(projet, script, plan, durees)


def depuis_reponse(projet: Path, script: dict, texte: str) -> Path:
    plan = _valider(script_gen._extraire_json(texte), script)
    return rendre(projet, script, plan, _durees(projet, script))
