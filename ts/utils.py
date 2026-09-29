"""Utilitaires partagés : ffmpeg, slugs, chargement de projet."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

from .config import PROJETS


class Echec(RuntimeError):
    """Erreur attendue, affichée proprement à l'utilisateur."""


def slugifier(texte: str, longueur: int = 48) -> str:
    texte = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    texte = re.sub(r"[^a-zA-Z0-9]+", "-", texte).strip("-").lower()
    return texte[:longueur].strip("-") or "sans-titre"


def ffmpeg(args: list[str], label: str = "") -> None:
    """Lance ffmpeg en silence, remonte les dernières lignes d'erreur si échec."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        detail = "\n".join(r.stderr.strip().splitlines()[-6:])
        raise Echec(f"ffmpeg a échoué ({label or 'sans label'}) :\n{detail}")


def duree(chemin: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(chemin)],
        capture_output=True, text=True,
    )
    val = r.stdout.strip()
    if r.returncode != 0 or not val or val == "N/A":
        raise Echec(f"Durée illisible : {chemin}")
    try:
        return float(val)
    except ValueError:
        raise Echec(f"Durée invalide ({val}) : {chemin}")


def duree_ou_none(chemin: Path) -> float | None:
    """Durée, ou None si le fichier manque, est en cours d'écriture, ou illisible."""
    try:
        return duree(chemin)
    except (Echec, OSError, ValueError):
        return None


def est_video(chemin: Path) -> bool:
    return chemin.suffix.lower() in {".mp4", ".mov", ".m4v", ".webm"}


def dossier_projet(slug: str) -> Path:
    d = PROJETS / slug
    if not d.exists():
        raise Echec(f"Projet inconnu : {slug}. `python tok.py liste` pour voir les projets.")
    return d


def charger_script(slug: str) -> dict:
    f = dossier_projet(slug) / "script.json"
    if not f.exists():
        raise Echec(f"Pas de script.json dans {f.parent}. Lance d'abord `python tok.py script`.")
    return json.loads(f.read_text(encoding="utf-8"))


def ecrire_script(slug: str, data: dict) -> Path:
    f = PROJETS / slug / "script.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return f


def texte_narration(script: dict) -> str:
    return " ".join(b["texte"] for b in script["beats"])


def duree_estimee(texte: str) -> float:
    from .config import CAR_PAR_SECONDE
    return max(0.8, len(texte) / CAR_PAR_SECONDE)


def copier(texte: str) -> bool:
    """Met le texte dans le presse-papiers (pbcopy). False si indisponible."""
    try:
        subprocess.run(["pbcopy"], input=texte, text=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def coller() -> str:
    """Contenu du presse-papiers (pbpaste), vide si indisponible."""
    try:
        r = subprocess.run(["pbpaste"], capture_output=True, text=True, check=True)
        return r.stdout
    except (OSError, subprocess.CalledProcessError):
        return ""


def info(msg: str) -> None:
    print(f"  {msg}")


def etape(msg: str) -> None:
    print(f"\n▸ {msg}")


def avertir(msg: str) -> None:
    print(f"  ⚠ {msg}", file=sys.stderr)


def bip(genre: str = "succes") -> None:
    """Émet un bip système macOS selon l'événement (asynchrone, non-bloquant).

    Genres :
      - 'succes' : tâche ou série terminée avec succès (Glass.aiff)
      - 'etape'  : un plan / beat récolté ou étape intermédiaire franchie (Pop.aiff)
      - 'bloque' : studio bloqué / trop de demandes (Basso.aiff)
      - 'erreur' : échec d'une tâche (Sosumi.aiff)
    """
    sons = {
        "succes": "/System/Library/Sounds/Glass.aiff",
        "etape": "/System/Library/Sounds/Pop.aiff",
        "bloque": "/System/Library/Sounds/Basso.aiff",
        "erreur": "/System/Library/Sounds/Sosumi.aiff",
    }
    cible = sons.get(genre, sons["succes"])
    try:
        subprocess.Popen(["afplay", cible], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        try:
            print("\a", end="", flush=True)
        except Exception:
            pass

