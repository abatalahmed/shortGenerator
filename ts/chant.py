"""Voix chantée, produite en local par ACE-Step.

Aucune clé, aucun compte, aucun quota : le modèle tourne sur la machine et
l'API l'accompagne sur le même port que son interface — une seule instance,
un seul modèle en mémoire.

Le pipeline ne chante pas lui-même : il envoie les paroles du script, récupère
le morceau, et le confie à `voice.importer_chanson` qui le découpe par beat.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import formats, voice
from .config import CHANT_SORTIES, CHANT_URL, DELAI_CHANT
from .utils import Echec, avertir, info

STYLE_DEFAUT = ("children song, gentle warm voice singing, simple cheerful melody, "
                "acoustic instruments, slow calm tempo")


def _appel(route: str, charge: dict | None = None, delai: int = 60) -> dict:
    """Un appel à l'API locale. Rien ne sort de la machine."""
    url = f"{CHANT_URL.rstrip('/')}{route}"
    donnees = json.dumps(charge).encode("utf-8") if charge is not None else None
    requete = urllib.request.Request(
        url, data=donnees, method="POST" if donnees else "GET",
        headers={"Content-Type": "application/json"} if donnees else {})
    try:
        with urllib.request.urlopen(requete, timeout=delai) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise Echec(
            f"ACE-Step ne répond pas sur {CHANT_URL} ({e.reason}).\n"
            "    Lance-le :  cd ~/outils/ACE-Step-1.5 && "
            "ENABLE_API=--enable-api ./start_gradio_ui_macos.sh"
        ) from None


def disponible() -> bool:
    try:
        return _appel("/health", delai=5).get("code") == 200
    except Echec:
        return False


def paroles(script: dict) -> str:
    """Les paroles balisées, telles qu'ACE-Step les attend.

    Le refrain se reconnaît à ce qu'il revient mot pour mot : c'est la seule
    marque fiable, le rôle du beat ne la porte pas. Le balisage compte — sans
    lui le modèle chante le texte d'un trait, sans structure.
    """
    beats = script.get("beats") or []
    textes = [(b.get("texte") or "").strip() for b in beats]
    repetes = {t for t in textes if t and textes.count(t) > 1}

    lignes, dernier = [], ""
    for beat, texte in zip(beats, textes):
        if not texte:
            continue
        if texte in repetes:
            balise = "[Chorus]"
        elif beat.get("role") == "cta":
            balise = "[Outro]"
        elif beat is beats[0]:
            balise = "[Verse]"
        else:
            balise = "[Verse]"
        if balise != dernier or balise == "[Chorus]":
            lignes.append(("" if not lignes else "\n") + balise)
        lignes.append(texte)
        dernier = balise
    return "\n".join(lignes)


def _style(format_: dict, script: dict | None = None) -> str:
    # Une chanson traditionnelle a déjà son tempo et son ambiance propres —
    # le style générique du format (souvent pensé pour une berceuse) ne lui
    # convient pas forcément.
    if script and script.get("style_musical"):
        return script["style_musical"]
    return format_.get("style_musical") or STYLE_DEFAUT


def chanter(projet: Path, script: dict, duree: int | None = None,
            installer: bool = True) -> Path:
    """Fait chanter le script, et installe la prise dans le projet."""
    format_ = formats.charger(script.get("format"))
    secondes = int(duree or script.get("duree_cible_s") or format_.get("duree_conseillee") or 50)
    texte = paroles(script)
    if not texte.strip():
        raise Echec("Le script n'a aucune parole à chanter.")

    info(f"ACE-Step : {secondes}s, {len(texte.split())} mots")
    # Le serveur ne répond plus pendant qu'il génère : l'appel bloque jusqu'au
    # bout. Le délai doit donc couvrir la génération entière, pas un aller-retour.
    depart = time.time()
    reponse = _appel("/release_task", delai=DELAI_CHANT, charge={
        "prompt": _style(format_, script),
        "lyrics": texte,
        "vocal_language": (script.get("langue") or "fr-FR")[:2],
        "audio_duration": secondes,
        "audio_format": "mp3",
        "batch_size": 1,
        "thinking": True,
    })
    tache = ((reponse.get("data") or {}).get("task_id")
             or reponse.get("task_id"))
    if not tache:
        raise Echec(f"Pas d'identifiant de tâche : {str(reponse)[:200]}")
    etat = ((reponse.get("data") or {}).get("status") or "").lower()
    if etat in ("failed", "error", "2"):
        raise Echec(f"ACE-Step a échoué : {str(reponse)[:220]}")
    info(f"tâche {tache} terminée en {time.time() - depart:.0f}s")

    fichier = _recuperer(depart, projet)
    info(f"chant récupéré : {fichier.name} ({fichier.stat().st_size / 1e6:.1f} Mo)")
    if installer:
        voice.importer_chanson(projet, script, fichier)
    return fichier


def _recuperer(depuis: float, projet: Path) -> Path:
    """Rapatrie le morceau que le serveur vient d'écrire.

    L'API ne dit pas où elle a rangé le fichier et `/query_result` rend une
    liste vide : on prend donc le mp3 le plus récent des dossiers de sortie,
    à condition qu'il soit postérieur à notre soumission — sans cette garde on
    réinstallerait le morceau précédent sans s'en apercevoir.
    """
    candidats = []
    for dossier in CHANT_SORTIES:
        if dossier.is_dir():
            candidats += [f for f in dossier.rglob("*.mp3")
                          if f.stat().st_mtime >= depuis - 5]
    if not candidats:
        raise Echec(
            "ACE-Step dit avoir terminé, mais aucun mp3 récent n'a été trouvé.\n"
            f"    Cherché dans : {', '.join(str(d) for d in CHANT_SORTIES)}"
        )
    source = max(candidats, key=lambda f: f.stat().st_mtime)
    cible = projet / "chant" / "brut.mp3"
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(source.read_bytes())
    return cible
