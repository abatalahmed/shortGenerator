"""Montage final : segments visuels + voix + sous-titres incrustés + musique."""
from __future__ import annotations

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import ambiance, captions, formats, visuals, voice
from .config import (AUDIO_HZ, CADRE_DEFAUT, CADRES, EFFETS_SONORES, FPS,
                     PAUSE_ENTRE_BEATS, PROJETS, dimensions)
from .utils import Echec, avertir, duree, duree_estimee, ffmpeg, info, etape


def durees_beats(projet: Path, script: dict) -> tuple[dict[str, float], bool]:
    """Durée de chaque beat : réelle si la voix existe, estimée sinon."""
    durees, complet = {}, True
    for beat in script["beats"]:
        f = voice.chemin(projet, beat["id"])
        if f.exists():
            durees[beat["id"]] = duree(f)
        else:
            complet = False
            durees[beat["id"]] = duree_estimee(beat.get("texte", ""))
    return durees, complet


def _pause(format_: dict) -> float:
    """Respiration insérée entre deux beats.

    Elle aère un dialogue, mais elle hacherait un chant : sur une chanson, la
    mesure ne supporte pas qu'on lui ajoute un blanc tous les deux vers. Le
    format tranche.
    """
    valeur = format_.get("pause_entre_beats")
    return PAUSE_ENTRE_BEATS if valeur is None else float(valeur)


def _suffixe_cadre(cadre: str) -> str:
    """Ce qui distingue deux cadres dans un nom de fichier.

    Le cadre par défaut n'en porte aucun : les noms déjà publiés ne bougent pas.
    """
    return "" if cadre == CADRE_DEFAUT else "_" + cadre.replace(":", "-")


def _nom_export(projet: Path, script: dict, slug: str, cadre: str = CADRE_DEFAUT) -> str:
    """Nom de fichier standardisé quand la chaîne en impose un.

    Une chaîne qui alterne cinq catégories a besoin de les reconnaître dans son
    dossier de sortie, et de savoir combien il en est déjà parti aujourd'hui.
    Les chaînes sans convention gardent le slug du projet.
    """
    from datetime import date

    format_ = formats.charger(script.get("format"))
    suffixe = _suffixe_cadre(cadre)
    if not format_.get("nommage_categorie"):
        return slug + suffixe
    jour = date.today().strftime("%Y%m%d")
    prefixe = f"{format_['cle']}_{jour}"

    # Deux cadres de la même vidéo sont deux fichiers : sans cette distinction,
    # monter en 16:9 écrasait silencieusement la version verticale.
    autres = {_suffixe_cadre(c) for c in CADRES} - {""}

    def au_bon_cadre(stem: str) -> bool:
        if suffixe:
            return stem.endswith(suffixe)
        return not any(stem.endswith(s) for s in autres)

    # Un rang appartient à la VIDÉO, pas au montage : remonter le même projet
    # dans le même cadre écrase son export, il n'en empile pas un second.
    deja = sorted(f for f in (projet / "out").glob(f"{format_['cle']}_*.mp4")
                  if au_bon_cadre(f.stem))
    if deja:
        return deja[0].stem

    pris = {f.stem for f in PROJETS.glob(f"*/out/{prefixe}_*.mp4")}
    rang = 1
    while f"{prefixe}_{rang:02d}{suffixe}" in pris:
        rang += 1
    return f"{prefixe}_{rang:02d}{suffixe}"


def _piste_voix(projet: Path, script: dict, build: Path, durees: dict[str, float],
                pause: float = PAUSE_ENTRE_BEATS) -> Path:
    """Concatène les prises, avec une respiration après chaque beat."""
    morceaux = []
    for beat in script["beats"]:
        src = voice.chemin(projet, beat["id"])
        cible = build / f"voix_{beat['id']}.wav"
        if src.exists():
            ffmpeg(["-i", str(src), "-af", f"apad=pad_dur={pause}",
                    "-ac", "1", "-ar", str(AUDIO_HZ), str(cible)],
                   label=f"pad {beat['id']}")
        else:
            # Silence de la durée estimée, pour pouvoir monter avant d'enregistrer.
            total = durees[beat["id"]] + pause
            ffmpeg(["-f", "lavfi", "-i", f"anullsrc=r={AUDIO_HZ}:cl=mono",
                    "-t", f"{total:.3f}", str(cible)], label=f"silence {beat['id']}")
        morceaux.append(cible)

    liste = build / "voix.txt"
    liste.write_text("".join(f"file '{m.name}'\n" for m in morceaux), encoding="utf-8")
    sortie = build / "voix.wav"
    ffmpeg(["-f", "concat", "-safe", "0", "-i", str(liste),
            "-ac", "1", "-ar", str(AUDIO_HZ), str(sortie)], label="concat voix")
    return sortie


def _piste_video(projet: Path, script: dict, build: Path, durees: dict[str, float],
                 timeline: list[dict], accroche: Path | None,
                 pause: float = PAUSE_ENTRE_BEATS,
                 dims: tuple[int, int] | None = None) -> Path:
    """Un segment par beat, sous-titres déjà incrustés, puis concaténation.

    Les segments sont indépendants : on les encode en parallèle. Sur une vidéo
    longue, c'est la différence entre deux minutes et une demi-minute d'attente.
    """
    def construire(i_beat):
        i, beat = i_beat
        cible = build / f"seg_{i:03d}.mp4"
        incrustations = [{"png": b["png"], "debut": b["debut_rel"], "fin": b["fin_rel"]}
                         for b in timeline if b["beat"] == beat["id"]]
        if i == 0 and accroche:
            incrustations.insert(0, {"png": str(accroche), "debut": 0.25,
                                     "fin": durees[beat["id"]]})
        visuals.segment(beat, durees[beat["id"]] + pause, projet, cible, i,
                        incrustations, dims)
        return cible

    ouvriers = max(1, min(4, (os.cpu_count() or 4) // 2))
    with ThreadPoolExecutor(max_workers=ouvriers) as pool:
        morceaux = list(pool.map(construire, enumerate(script["beats"])))
    info(f"{len(morceaux)} segments ({ouvriers} en parallèle)")
    liste = build / "video.txt"
    liste.write_text("".join(f"file '{m.name}'\n" for m in morceaux), encoding="utf-8")
    sortie = build / "video.mp4"
    ffmpeg(["-f", "concat", "-safe", "0", "-i", str(liste), "-c", "copy", str(sortie)],
           label="concat vidéo")
    return sortie


def monter(slug: str, projet: Path, script: dict,
           musique_demandee: str | None = None) -> Path:
    build = projet / "build"
    if build.exists():
        shutil.rmtree(build)
    build.mkdir(parents=True)

    format_ = formats.charger(script.get("format"))
    pause = _pause(format_)
    # Le cadre appartient au projet, pas au format : la même vidéo peut sortir
    # en vertical pour TikTok et en 16:9 pour YouTube, sans rien réécrire.
    cadre = script.get("cadre") or format_.get("cadre") or CADRE_DEFAUT
    dims = dimensions(cadre)
    info(f"cadre : {cadre} ({dims[0]}x{dims[1]})")

    etape("Durées")
    durees, complet = durees_beats(projet, script)
    for bid, d in durees.items():
        info(f"{bid:>8} : {d:5.2f}s")
    total = sum(durees.values()) + pause * len(durees)
    info(f"{'total':>8} : {total:5.2f}s")
    if not complet:
        avertir("Voix manquante sur certains beats : silence + durée estimée.")
    visee = script.get("duree_cible_s")
    if visee and not 0.75 * visee <= total <= 1.35 * visee:
        avertir(f"{total:.0f}s pour {visee}s visées — ajuste le texte, ou le débit "
                "de la voix dans ts/config.py (VITESSE_EDGE).")

    etape("Sous-titres")
    karaoke = bool(format_.get("karaoke"))
    # Une traduction ne s'affiche que si la chaîne est bilingue ET que le projet
    # est encore en français : un projet déjà traduit lit l'anglais à voix haute,
    # une seconde ligne anglaise n'y apporterait rien.
    bilingue = bool(format_.get("bilingue")) and script.get("langue", "fr-FR") == "fr-FR"
    timeline = captions.minuter(script["beats"], durees, pause,
                                karaoke, format_, bilingue)
    captions.rendre_timeline(timeline, build / "st", dims)
    accroche = captions.rendre_accroche(script.get("accroche_ecran", ""), build / "st", dims) \
        if script.get("accroche_ecran") else None
    (build / "timeline.json").write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    detail = " (karaoké, mot à mot)" if karaoke else ""
    if bilingue:
        detail += " · sous-titres FR/EN"
    info(f"{len(timeline)} affichages{detail}")

    etape("Plans visuels et incrustation")
    video = _piste_video(projet, script, build, durees, timeline, accroche, pause, dims)

    etape("Voix")
    voix = _piste_voix(projet, script, build, durees, pause)

    etape("Mixage et export")
    entrees = ["-i", str(video), "-i", str(voix)]
    filtres = []
    indice = 2

    musique = ambiance.trouver(projet, musique_demandee, format_.get("musique"))
    indice_musique = None
    if musique:
        entrees += ["-stream_loop", "-1", "-i", str(musique)]
        indice_musique, indice = indice, indice + 1
        info(f"musique : {musique.name} (abaissée sous la voix)")

    indice_souffles = None
    if EFFETS_SONORES != "aucun":
        # Le reveal mérite autre chose qu'un souffle : un coup grave marque la
        # bascule. Les autres coupures gardent la transition.
        marques, t = [], 0.0
        for i, beat in enumerate(script["beats"][:-1]):
            t += durees[beat["id"]] + pause
            suivant = script["beats"][i + 1].get("role")
            if suivant in ("reveal", "chute"):
                marques.append((t, "impact"))
            elif EFFETS_SONORES == "tout":
                marques.append((t, "transition"))
        piste = ambiance.souffles(marques, total, build / "effets.wav")
        if piste:
            entrees += ["-i", str(piste)]
            indice_souffles, indice = indice, indice + 1

    mixage, sortie_audio = ambiance.chaine_audio(indice_musique, indice_souffles, total)
    filtres += mixage

    sortie = projet / "out" / f"{_nom_export(projet, script, slug, cadre)}.mp4"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    # La vidéo est recopiée sans ré-encodage : tout le travail d'image a déjà été
    # fait segment par segment.
    ffmpeg([*entrees, "-filter_complex", ";".join(filtres),
            "-map", "0:v", "-map", sortie_audio, "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            "-shortest", str(sortie)], label="montage final")

    couverture = sortie.with_name(sortie.stem + "_couverture.jpg")
    ffmpeg(["-ss", "0.6", "-i", str(sortie), "-frames:v", "1", "-q:v", "2", str(couverture)],
           label="couverture")

    return sortie
