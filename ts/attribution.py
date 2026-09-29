"""Attribuer chaque clip au bon beat, en le regardant.

Le nom de fichier ment : le studio de génération rend les variantes dans le
désordre, et un lot peut déborder sur le suivant. La seule information fiable
est l'image elle-même. Ce module fabrique une planche contact légendée, la fait
lire par le CLI `agy`, et installe l'attribution qu'il renvoie.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import generation
from .captions import police
from .config import DELAI_CLI_VISION
from .utils import Echec, avertir, ffmpeg, info

VIGNETTE = (168, 298)
PAR_LIGNE = 6

SYSTEME = """Tu es monteur. On te donne une planche contact : chaque tuile est une \
variante vidéo, légendée par son nom de fichier, montrée par deux images prises à \
des instants différents.

On te donne aussi le script d'une vidéo courte, beat par beat : le texte prononcé \
et le plan souhaité.

Ton travail : attribuer à chaque beat la variante qui sert le mieux SON texte.

Règles :
- Le nom de fichier ne veut rien dire. `hook_3` peut très bien être le plan du \
dernier beat. Ne te fie qu'aux images.
- Une variante ne sert qu'un seul beat.
- Un beat sans variante convenable reste vide : mieux vaut un trou signalé qu'un \
plan hors sujet.
- Tu privilégies le plan qui montre ce que le texte affirme, pas celui qui est le \
plus joli.

Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase autour."""

GABARIT = """{
  "attributions": [
    {"beat": "id du beat", "variante": "nom_de_fichier.mp4", "raison": "en une phrase"}
  ],
  "sans_plan": ["ids des beats qu'aucune variante ne sert"]
}"""


def _vignettes(clip: Path, travail: Path) -> list[Image.Image]:
    if clip.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            im = Image.open(clip).convert("RGB")
            # Redimensionner en conservant le ratio pour tenir dans VIGNETTE
            im.thumbnail(VIGNETTE, Image.Resampling.LANCZOS)
            fond = Image.new("RGB", VIGNETTE, (0, 0, 0))
            fond.paste(im, ((VIGNETTE[0] - im.width) // 2, (VIGNETTE[1] - im.height) // 2))
            return [fond]
        except Exception:
            return []
    images = []
    for i, t in enumerate((0.4, 3.0)):
        png = travail / f"{clip.stem}_{i}.png"
        try:
            ffmpeg(["-ss", f"{t}", "-i", str(clip), "-frames:v", "1",
                    "-vf", f"scale={VIGNETTE[0]}:{VIGNETTE[1]}", str(png)],
                   label=f"vignette {clip.stem}")
            images.append(Image.open(png).convert("RGB"))
        except Echec:
            continue
    return images


def planche(projet: Path) -> tuple[Path, list[str]]:
    """Planche contact légendée de toutes les variantes du projet."""
    extensions_valides = {".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp"}
    dossier_var = generation.dossier_variantes(projet)
    variantes = sorted([f for f in dossier_var.iterdir()
                        if f.is_file() and f.suffix.lower() in extensions_valides])
    if not variantes:
        raise Echec("Aucune variante à attribuer. Génère les plans d'abord.")
    travail = projet / "build" / "attribution"
    travail.mkdir(parents=True, exist_ok=True)

    tuiles, noms = [], []
    for clip in variantes:
        images = _vignettes(clip, travail)
        if not images:
            continue
        largeur = VIGNETTE[0] * len(images)
        tuile = Image.new("RGB", (largeur, VIGNETTE[1] + 26), (12, 14, 18))
        for i, img in enumerate(images):
            tuile.paste(img, (i * VIGNETTE[0], 26))
        ImageDraw.Draw(tuile).text((6, 4), clip.name, font=police(17), fill=(255, 214, 10))
        tuiles.append(tuile)
        noms.append(clip.name)

    largeur_tuile = max(t.width for t in tuiles)
    colonnes = min(PAR_LIGNE, len(tuiles))
    lignes = (len(tuiles) + colonnes - 1) // colonnes
    planche_img = Image.new("RGB", (largeur_tuile * colonnes, (VIGNETTE[1] + 26) * lignes),
                            (12, 14, 18))
    for i, tuile in enumerate(tuiles):
        planche_img.paste(tuile, ((i % colonnes) * largeur_tuile,
                                  (i // colonnes) * (VIGNETTE[1] + 26)))
    fichier = travail / "planche.jpg"
    planche_img.save(fichier, quality=82)
    info(f"planche : {len(noms)} variantes, {fichier}")
    return fichier, noms


def _demande(script: dict, planche_path: Path, noms: list[str]) -> str:
    lignes = [f"Planche contact : {planche_path}", "",
              "Lis cette image, puis attribue les variantes aux beats ci-dessous.", "",
              f"Vidéo : {script.get('titre')}", ""]
    for beat in script["beats"]:
        lignes.append(f"[{beat['id']}] {beat['texte']}")
        lignes.append(f"    plan souhaité : {beat.get('visuel') or '(non précisé)'}")
    lignes += ["", f"Variantes disponibles ({len(noms)}) : " + ", ".join(noms), "",
               "Réponds exactement sous cette forme :", "", GABARIT]
    return "\n".join(lignes)


def _appeler(demande: str, dossier: Path, modele: str) -> dict:
    """Fait lire la planche de contact au moteur choisi."""
    from .script_gen import decouper_moteur

    moteur, modele_ = decouper_moteur(modele)
    if moteur == "claude":
        return _appeler_claude(demande, dossier, modele_)
    return _appeler_agy(demande, dossier, modele_)


def _appeler_claude(demande: str, dossier: Path, modele: str) -> dict:
    """Le CLI Claude, avec le seul outil Read : il doit ouvrir la planche."""
    import shutil

    from .script_gen import (_extraire_json, _modele_claude,
                             _resumer_cout_claude)
    if not shutil.which("claude"):
        raise Echec("Le CLI `claude` est introuvable dans le PATH.")
    modele_cible = _modele_claude(modele)
    commande = [
        "claude", "-p", demande,
        "--system-prompt", SYSTEME,
        "--output-format", "json",
        "--model", modele_cible,
        "--no-session-persistence",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--allowedTools", "Read",
        "--add-dir", str(dossier),
    ]
    info(f"claude -p … (lecture de la planche, modèle {modele_cible})")
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=DELAI_CLI_VISION)
    except subprocess.TimeoutExpired:
        raise Echec(f"Le CLI `claude` n'a pas répondu en {DELAI_CLI_VISION}s.") from None
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()[-4:]
        raise Echec("Le CLI `claude` a échoué :\n    " + "\n    ".join(detail))
    try:
        enveloppe = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise Echec(f"Réponse illisible du CLI `claude` :\n{r.stdout[:400]}") from None
    if enveloppe.get("is_error"):
        raise Echec("Le CLI `claude` a renvoyé une erreur : "
                    f"{str(enveloppe.get('result', ''))[:400]}")
    _resumer_cout_claude(enveloppe)
    return _extraire_json(enveloppe.get("result", ""))


def _appeler_agy(demande: str, dossier: Path, modele: str) -> dict:
    from .script_gen import _extraire_json, _resumer_cout, _trouver_agy, normaliser_modele
    binaire = _trouver_agy()
    if not binaire:
        raise Echec(
            "Le CLI `agy` est introuvable dans le PATH (ou ~/.local/bin/agy).\n"
            "    Installe-le ou configure ton PATH."
        )
    prompt_final = f"{SYSTEME}\n\n---\n\n{demande}"
    modele_cible = normaliser_modele(modele)
    commande = [
        binaire, "-p", prompt_final,
        "--output-format", "json",
        "--disable-slash-commands",
        "--add-dir", str(dossier),
        "--dangerously-skip-permissions",
    ]
    if modele_cible:
        commande.extend(["--model", modele_cible])
    info(f"agy -p … (lecture de la planche, modèle {modele_cible})")
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=DELAI_CLI_VISION)
    except subprocess.TimeoutExpired:
        raise Echec(f"Le CLI `agy` n'a pas répondu en {DELAI_CLI_VISION}s.") from None
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()[-4:]
        raise Echec("Le CLI `agy` a échoué :\n    " + "\n    ".join(detail))
    try:
        enveloppe = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise Echec(f"Réponse illisible du CLI `agy` :\n{r.stdout[:400]}") from None
    if enveloppe.get("status") != "SUCCESS":
        erreur = enveloppe.get("error") or enveloppe.get("response") or "Erreur inconnue"
        raise Echec(f"Le CLI `agy` a renvoyé une erreur : {erreur[:400]}")
    _resumer_cout(enveloppe)
    return _extraire_json(enveloppe.get("response", ""))


def _beats_a_servir(projet: Path, script: dict, tout: bool,
                    beats: list[str] | None = None) -> list[str]:
    """Les beats qui attendent un plan — ou tous, si on refait l'attribution.

    Sans ce filtre, une nouvelle attribution écraserait les plans que tu as
    choisis toi-même à l'écran. Un beat dont la scène tient déjà n'est pas
    remis en jeu.

    `beats` court-circuite tout : quand tu régénères un plan précis, c'est CE
    plan qu'il faut servir, même s'il en avait déjà un. Sans ça, les variantes
    fraîchement récoltées partaient au premier beat qui manquait d'image —
    souvent le dernier.
    """
    from . import generation

    if beats:
        connus = {b["id"] for b in script["beats"]}
        vises = [b for b in beats if b in connus]
        inconnus = [b for b in beats if b not in connus]
        if inconnus:
            avertir(f"beats inconnus ignorés : {', '.join(inconnus)}")
        return vises
    if tout:
        return [b["id"] for b in script["beats"]]
    a_servir = []
    for beat in script["beats"]:
        besoin, raison = generation._a_besoin(projet, beat["id"])
        if besoin or "attente d'attribution" in raison:
            a_servir.append(beat["id"])
    return a_servir


def attribuer(projet: Path, script: dict, modele: str = "",
              appliquer: bool = True, tout: bool = False,
              beats: list[str] | None = None) -> list[dict]:
    """Fait regarder les variantes et installe celles qui servent chaque beat."""
    a_servir = _beats_a_servir(projet, script, tout, beats)
    if not a_servir:
        info("Chaque beat a déjà une scène retenue.")
        return []
    fichier, noms = planche(projet)
    partiel = {**script, "beats": [b for b in script["beats"] if b["id"] in a_servir]}
    info(f"{len(a_servir)} beats à servir : {', '.join(a_servir)}")
    reponse = _appeler(_demande(partiel, fichier, noms), fichier.parent, modele)

    connus = set(a_servir)
    choix = []
    pris = {b.get("variante") for b in script["beats"]
            if b.get("variante") and b["id"] not in a_servir}
    for a in reponse.get("attributions", []):
        beat, variante = a.get("beat"), a.get("variante")
        if beat not in connus:
            avertir(f"beat inconnu ignoré : {beat}")
            continue
        if variante not in noms:
            avertir(f"{beat} : variante inconnue « {variante} »")
            continue
        if variante in pris:
            avertir(f"{beat} : « {variante} » déjà prise, ignorée")
            continue
        pris.add(variante)
        choix.append({"beat": beat, "variante": variante, "raison": a.get("raison", "")})

    for c in choix:
        info(f"{c['beat']:<7} ← {c['variante']:<14} {c['raison'][:70]}")
        if appliquer:
            generation.installer(projet, c["beat"], c["variante"])
    for beat in reponse.get("sans_plan", []):
        avertir(f"{beat} : aucune variante convenable")
    return choix
