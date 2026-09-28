"""Musique de fond et effets de transition.

Deux ajouts qui changent la perception sans rien coûter :

- la musique s'efface sous la voix (ducking) au lieu de jouer à niveau constant ;
- un souffle court marque chaque changement de plan.

Les souffles sont fabriqués à la volée à partir de bruit filtré : rien à
télécharger, rien à créditer, aucun risque de revendication sur la bande son.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import (ASSETS, AUDIO_HZ, DUCKING_RATIO, DUCKING_SEUIL, MUSIQUE,
                     MUSIQUE_DB, TRANSITION_DB)
from .utils import Echec, avertir, ffmpeg, info

EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}


def pistes_disponibles() -> list[Path]:
    """Les musiques déposées, communes à la chaîne."""
    if not MUSIQUE.is_dir():
        return []
    return sorted(f for f in MUSIQUE.iterdir() if f.suffix.lower() in EXTENSIONS)


def trouver(projet: Path, demandee: str | None = None,
            ambiance: str | None = None) -> Path | None:
    """La musique du projet : celle demandée, celle de l'ambiance, sinon la première.

    `ambiance` est l'humeur déclarée par le format (« calme-berceuse »,
    « comique-rythme »…). On cherche un fichier qui porte ce nom : une berceuse
    et une comptine ne peuvent pas partager le même lit musical, et le montage
    ne doit pas choisir au hasard ce qui donne son ton à la vidéo.
    """
    if demandee:
        for dossier in (projet / "musique", MUSIQUE):
            candidate = dossier / demandee
            if candidate.is_file():
                return candidate
        return None
    if ambiance:
        for dossier in (projet / "musique", MUSIQUE):
            if not dossier.is_dir():
                continue
            for f in sorted(dossier.iterdir()):
                if f.suffix.lower() in EXTENSIONS and f.stem.lower() == ambiance.lower():
                    return f
        avertir(f"pas de musique « {ambiance} » : le montage continue avec la "
                f"première piste trouvée, mais elle n'aura pas le ton voulu. "
                f"Dépose assets/musique/{ambiance}.mp3 et remonte pour corriger.")
    for dossier in (projet / "musique", MUSIQUE):
        if dossier.is_dir():
            for f in sorted(dossier.iterdir()):
                if f.suffix.lower() in EXTENSIONS:
                    return f
    return None


def ambiances_attendues() -> dict[str, list[str]]:
    """Les ambiances réclamées par les formats → les formats qui les réclament."""
    from . import formats

    voulues: dict[str, list[str]] = {}
    for cle in formats.tous():
        f = formats.charger(cle)
        if f.get("musique"):
            voulues.setdefault(f["musique"], []).append(f["nom"])
    return dict(sorted(voulues.items()))


def credit(ambiance: str) -> str:
    """La mention à créditer pour cette ambiance, s'il en faut une.

    Une licence CC BY oblige à nommer l'auteur dans la description. L'oubli est
    la faute la plus banale, et la seule qui transforme une piste gratuite en
    litige : la mention voyage donc avec la piste, et ressort toute seule dans
    la fiche de publication.
    """
    fiche = MUSIQUE / f"{ambiance}.credit.txt"
    return fiche.read_text(encoding="utf-8").strip() if fiche.exists() else ""


def poser(fichier: Path, ambiance: str, mention: str = "") -> Path:
    """Range une piste téléchargée sous le nom que le montage attend.

    Le nom du fichier téléchargé n'a aucun rapport avec l'ambiance voulue :
    c'est ce renommage, et lui seul, qui relie une piste à un format.
    """
    if not fichier.is_file():
        raise Echec(f"Fichier introuvable : {fichier}")
    if fichier.suffix.lower() not in EXTENSIONS:
        raise Echec(f"Format audio non géré : {fichier.suffix}. "
                    f"Attendus : {', '.join(sorted(EXTENSIONS))}")
    MUSIQUE.mkdir(parents=True, exist_ok=True)
    cible = MUSIQUE / f"{ambiance}{fichier.suffix.lower()}"
    for ancienne in MUSIQUE.glob(f"{ambiance}.*"):
        if ancienne.suffix.lower() in EXTENSIONS and ancienne != cible:
            ancienne.unlink()
    shutil.copy2(fichier, cible)
    info(f"{ambiance} ← {fichier.name} ({cible.stat().st_size / 1e6:.1f} Mo)")
    fiche = MUSIQUE / f"{ambiance}.credit.txt"
    if mention:
        fiche.write_text(mention.strip() + "\n", encoding="utf-8")
        info(f"mention à créditer : {mention.strip()[:70]}")
    elif fiche.exists():
        fiche.unlink()      # nouvelle piste, l'ancienne mention ne vaut plus
    return cible


EFFETS = ASSETS / "effets"

# Un effet fabriqué reste un pis-aller : un whoosh enregistré a des aspérités
# qu'un bruit filtré n'aura jamais. Le dossier assets/effets/ passe donc avant.
SYNTHESE = {
    # Balayage descendant : le bruit est accéléré puis ralenti, ce qui déplace
    # son spectre du haut vers le bas — c'est ce mouvement qui fait le whoosh.
    "transition": ("anoisesrc=r={sr}:c=pink:d=0.55",
                   "asetrate={sr}*1.6,aresample={sr},atempo=0.625,"
                   "highpass=f=180,lowpass=f=9000,"
                   "afade=t=in:st=0:d=0.22:curve=exp,"
                   "afade=t=out:st=0.28:d=0.27:curve=log"),
    # Coup grave et court, pour marquer la révélation.
    "impact": ("sine=frequency=110:duration=0.5",
               "afade=t=out:st=0:d=0.5:curve=exp,asetrate={sr}*0.5,aresample={sr}"),
}


def fichier_effet(famille: str) -> Path | None:
    """Un effet déposé pour cette famille, s'il y en a un."""
    if not EFFETS.is_dir():
        return None
    for f in sorted(EFFETS.iterdir()):
        if f.stem.lower().startswith(famille) and f.suffix.lower() in EXTENSIONS:
            return f
    return None


def _entree_effet(famille: str) -> tuple[list[str], str]:
    """Entrée ffmpeg d'un effet : fichier déposé, sinon synthèse."""
    depose = fichier_effet(famille)
    if depose:
        return ["-i", str(depose)], ""
    source, traitement = SYNTHESE.get(famille, SYNTHESE["transition"])
    return ["-f", "lavfi", "-i", source.format(sr=AUDIO_HZ)], traitement.format(sr=AUDIO_HZ)


def souffles(marques: list[tuple[float, str]], duree_totale: float,
             sortie: Path) -> Path | None:
    """Piste d'effets : une transition par coupure, un impact sur le reveal.

    `marques` est une liste (instant, famille). L'effet est posé légèrement
    avant la coupure : il doit annoncer le changement, pas le commenter.
    """
    marques = [(t, f) for t, f in marques if 0.3 < t < duree_totale - 0.3]
    if not marques:
        return None
    entrees, filtres, etiquettes = [], [], []
    for i, (t, famille) in enumerate(marques):
        entree, traitement = _entree_effet(famille)
        entrees += entree
        chaine = f"[{i}:a]"
        if traitement:
            chaine += traitement + ","
        avance = 0.22 if famille == "transition" else 0.10
        chaine += (f"volume={TRANSITION_DB}dB,"
                   f"adelay={int(max(0, t - avance) * 1000)}[s{i}]")
        filtres.append(chaine)
        etiquettes.append(f"[s{i}]")
    filtres.append(f"{''.join(etiquettes)}amix=inputs={len(marques)}:"
                   f"normalize=0:duration=longest[out]")
    ffmpeg([*entrees, "-filter_complex", ";".join(filtres), "-map", "[out]",
            "-t", f"{duree_totale:.3f}", "-ac", "1", "-ar", str(AUDIO_HZ), str(sortie)],
           label="effets de transition")
    familles = {f for _, f in marques}
    info(f"{len(marques)} effets ({', '.join(sorted(familles))})")
    return sortie


def chaine_audio(indice_musique: int | None, indice_souffles: int | None,
                 total: float) -> tuple[list[str], str]:
    """Filtres de mixage : voix devant, musique abaissée, souffles discrets.

    Renvoie la liste des filtres et l'étiquette de sortie.
    """
    filtres, sources = [], ["[voix]"]

    if indice_musique is not None:
        # La voix pilote l'abaissement : `sidechaincompress` écoute la première
        # entrée et baisse la seconde. On duplique donc la voix pour la garder
        # intacte en sortie.
        filtres.append("[1:a]asplit=2[voix][declencheur]")
        filtres.append(
            f"[{indice_musique}:a]volume={MUSIQUE_DB}dB,"
            f"afade=t=out:st={max(0, total - 1.5):.2f}:d=1.5[mus]")
        filtres.append(
            f"[mus][declencheur]sidechaincompress=threshold={DUCKING_SEUIL}:"
            f"ratio={DUCKING_RATIO}:attack=8:release=320:makeup=1[musduck]")
        sources.append("[musduck]")
    else:
        filtres.append("[1:a]anull[voix]")

    if indice_souffles is not None:
        sources.append(f"[{indice_souffles}:a]")

    if len(sources) == 1:
        filtres.append("[voix]loudnorm=I=-14:TP=-1.0:LRA=11[aout]")
    else:
        filtres.append(f"{''.join(sources)}amix=inputs={len(sources)}:"
                       "duration=first:dropout_transition=0,"
                       "loudnorm=I=-14:TP=-1.0:LRA=11[aout]")
    return filtres, "[aout]"
