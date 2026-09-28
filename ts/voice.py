"""Voix off : enregistrement micro, import de prises, ou aperçu synthétique.

L'aperçu `say` sert UNIQUEMENT à valider le montage avant d'enregistrer.
La voix publiée doit rester la tienne : c'est ce qui sort la chaîne du profil
« contenu 100 % généré » et ce qui crédibilise la vulgarisation.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from .config import AUDIO_HZ, MOTEUR_VOIX, VITESSE_EDGE, VOIX_APERCU, VOIX_EDGE
from .utils import Echec, avertir, duree, ffmpeg, info


def dossier_audio(projet: Path) -> Path:
    d = projet / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def chemin(projet: Path, beat_id: str) -> Path:
    return dossier_audio(projet) / f"{beat_id}.wav"


def peripheriques() -> str:
    """Liste les entrées audio d'avfoundation, avec leur index."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True, text=True,
    )
    audio, dans_audio = [], False
    for ligne in r.stderr.splitlines():
        if "audio devices" in ligne:
            dans_audio = True
            continue
        if "video devices" in ligne:
            dans_audio = False
            continue
        m = re.search(r"\[(\d+)\]\s+(.+)$", ligne)
        if dans_audio and m:
            audio.append(f"  [{m.group(1)}] {m.group(2).strip()}")
    return "\n".join(audio) or "  (aucun micro détecté)"


def enregistrer(projet: Path, beat_id: str, micro: str = "1", duree_max: int = 60) -> Path:
    """Enregistre un beat au micro. Appuie sur q pour arrêter."""
    sortie = chemin(projet, beat_id)
    brut = sortie.with_suffix(".brut.wav")
    print(f"\n  ● Enregistrement de « {beat_id} » — appuie sur q pour arrêter.")
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
        "-f", "avfoundation", "-i", f":{micro}",
        "-t", str(duree_max), "-ac", "1", "-ar", str(AUDIO_HZ), str(brut),
    ]
    subprocess.run(cmd)
    if not brut.exists():
        raise Echec("Rien n'a été enregistré.")
    nettoyer(brut, sortie)
    brut.unlink(missing_ok=True)
    demarquer(projet, beat_id)
    info(f"{beat_id} : {duree(sortie):.1f}s")
    return sortie


def importer(projet: Path, beat_id: str, source: Path) -> Path:
    if not source.exists():
        raise Echec(f"Fichier introuvable : {source}")
    sortie = chemin(projet, beat_id)
    nettoyer(source, sortie)
    demarquer(projet, beat_id)
    info(f"{beat_id} : {duree(sortie):.1f}s (importé de {source.name})")
    return sortie


def importer_chanson(projet: Path, script: dict, source: Path) -> list[Path]:
    """Installe un chant d'un seul tenant, découpé en pistes par beat.

    Une prise chantée arrive en un seul fichier, alors que le montage attend une
    piste par beat. On la découpe donc au prorata de la longueur des vers —
    approximation assumée : sans alignement sur les paroles, c'est la seule
    répartition qui ne dérive pas.

    Deux traitements sont écartés ici, et c'est délibéré :
    le rognage des silences, qui casserait la mesure, et la normalisation
    agressive, qui écraserait les nuances du chant.
    """
    if not source.exists():
        raise Echec(f"Fichier introuvable : {source}")
    totale = duree(source)
    if not totale:
        raise Echec(f"Durée illisible : {source}")

    beats = script["beats"]
    poids = [max(len((b.get("texte") or "").split()), 1) for b in beats]
    somme = sum(poids)
    info(f"chant de {totale:.1f}s réparti sur {len(beats)} beats")

    sorties, debut = [], 0.0
    for beat, p in zip(beats, poids):
        part = totale * p / somme
        cible = chemin(projet, beat["id"])
        cible.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg(["-ss", f"{debut:.3f}", "-t", f"{part:.3f}", "-i", str(source),
                "-ac", "1", "-ar", str(AUDIO_HZ), str(cible)],
               label=f"chant {beat['id']}")
        demarquer(projet, beat["id"])
        info(f"  {beat['id']} : {part:.1f}s")
        sorties.append(cible)
        debut += part
    return sorties


def nettoyer(source: Path, sortie: Path) -> None:
    """Mono 48 kHz, silences rognés (bords ET intérieur), niveau normalisé.

    Les blancs internes sont ramenés à 0,15 s : une respiration reste audible,
    mais les trous d'une demi-seconde qui cassent le rythme disparaissent. Sur
    une minute de parole, ça récupère plusieurs secondes de vide.
    """
    ffmpeg([
        "-i", str(source),
        "-af",
        # bord de début
        "silenceremove=start_periods=1:start_silence=0.08:start_threshold=-45dB,"
        # silences internes : tout blanc de plus de 0,30 s est ramené à 0,15 s
        "silenceremove=stop_periods=-1:stop_duration=0.15:stop_threshold=-38dB:"
        "detection=rms,"
        # bord de fin
        "areverse,silenceremove=start_periods=1:start_silence=0.20:start_threshold=-45dB,"
        "areverse,"
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ac", "1", "-ar", str(AUDIO_HZ), str(sortie),
    ], label=f"nettoyage {sortie.name}")


def _synthese_edge(texte: str, sortie: Path, voix: str, vitesse: str,
                   pitch: str = "+0Hz") -> None:
    """Voix neuronale via edge-tts : pas de clé, pas de compte, pas de quota."""
    mp3 = sortie.with_suffix(".mp3")
    r = subprocess.run(
        [sys.executable, "-m", "edge_tts", "--voice", voix, f"--rate={vitesse}",
         f"--pitch={pitch}", "--text", texte, "--write-media", str(mp3)],
        capture_output=True, text=True,
    )
    if r.returncode != 0 or not mp3.exists():
        raise Echec((r.stderr or "edge-tts a échoué").strip().splitlines()[-1])
    try:
        nettoyer(mp3, sortie)
    finally:
        mp3.unlink(missing_ok=True)


def _synthese_say(texte: str, sortie: Path, voix: str, debit: int) -> None:
    """Repli hors ligne : voix système macOS."""
    aiff = sortie.with_suffix(".aiff")
    r = subprocess.run(["say", "-v", voix, "-r", str(debit), "-o", str(aiff), texte],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Echec(f"`say` a échoué : {r.stderr.strip()}")
    try:
        ffmpeg(["-i", str(aiff), "-ac", "1", "-ar", str(AUDIO_HZ), str(sortie)],
               label=f"say {sortie.stem}")
    finally:
        aiff.unlink(missing_ok=True)


def apercu(projet: Path, script: dict, moteur: str = MOTEUR_VOIX,
           voix: str | None = None, debit: int = 185,
           vitesse: str = VITESSE_EDGE) -> list[Path]:
    """Synthétise la voix de chaque beat.

    Quand la chaîne a des personnages, chaque réplique prend la voix de son
    locuteur : un dialogue lu par une seule voix n'est plus un dialogue. La
    voix passée en argument, elle, s'impose à tout le monde.
    """
    from . import formats

    f = formats.charger(script.get("format"))
    faits, bascule = [], False
    for beat in script["beats"]:
        texte = (beat.get("texte") or "").strip()
        if not texte:
            continue
        sortie = chemin(projet, beat["id"])
        reglages = formats.reglages_voix(f, beat, VOIX_EDGE, vitesse,
                                         script.get("langue", "fr-FR"))
        if voix:                       # une voix imposée s'applique à tout le monde
            reglages["voix"] = voix
        if moteur == "edge":
            try:
                _synthese_edge(texte, sortie, reglages["voix"],
                               reglages["vitesse"], reglages["pitch"])
            except Echec as e:
                if not bascule:
                    avertir(f"edge-tts indisponible ({e}) — repli sur la voix système.")
                    bascule = True
                moteur = "say"
        if moteur == "say":
            _synthese_say(texte, sortie, voix or VOIX_APERCU, debit)
        info(f"{beat['id']} : {duree(sortie):.1f}s"
             + (f"  [{formats.locuteur_du_beat(f, beat)}]"
                if formats.locuteur_du_beat(f, beat) else ""))
        faits.append(sortie)
    marquer_synthetiques(projet, [f.stem for f in faits])
    return faits


# ── Suivi des prises synthétiques ────────────────────────────────────────────
# Une seule prise réenregistrée ne « dé-synthétise » pas la vidéo : on garde la
# liste des beats encore en voix générée, beat par beat.

def _marqueur(projet: Path) -> Path:
    return projet / "audio" / "_synthetiques.json"


def marquer_synthetiques(projet: Path, ids: list[str]) -> None:
    existants = set(beats_synthetiques(projet)) | set(ids)
    _marqueur(projet).write_text(json.dumps(sorted(existants)), encoding="utf-8")


def demarquer(projet: Path, beat_id: str) -> None:
    restants = [b for b in beats_synthetiques(projet) if b != beat_id]
    if restants:
        _marqueur(projet).write_text(json.dumps(restants), encoding="utf-8")
    else:
        _marqueur(projet).unlink(missing_ok=True)


def beats_synthetiques(projet: Path) -> list[str]:
    f = _marqueur(projet)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def est_apercu(projet: Path) -> bool:
    return bool(beats_synthetiques(projet))


def etat(projet: Path, script: dict) -> list[tuple[str, float | None]]:
    out = []
    for beat in script["beats"]:
        f = chemin(projet, beat["id"])
        out.append((beat["id"], duree(f) if f.exists() else None))
    return out
