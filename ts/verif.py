"""Contrôle des plans générés : ce qui se mesure, puis ce qui se regarde.

Une vidéo générée peut être techniquement valide et visuellement inutilisable :
noire, figée, en paysage, trop courte pour son beat. Les quatre défauts se
mesurent — le reste se juge à l'œil, d'où la planche contact.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import NotRequired, TypedDict

from PIL import Image, ImageDraw

from . import visuals, voice
from .captions import police
from .utils import duree_estimee, duree_ou_none, ffmpeg, info

class Verdict(TypedDict):
    """Résultat du contrôle d'un plan — le contrat entre `controler` et `planche`."""
    beat: str
    fichier: str | None
    besoin: float
    alertes: list[str]
    ok: bool
    dimensions: NotRequired[str]
    duree: NotRequired[float | None]
    luminance: NotRequired[int]


VIGNETTE = (168, 298)
LUMINANCE_MIN = 18          # en dessous, le plan est noir ou quasi
GEL_SECONDES = 2.0          # image identique plus longtemps = plan figé
# Un studio rend parfois une PLANCHE de vignettes au lieu d'un plan : la même
# scène répétée en deux ou trois bandes. Mesurée sur de vrais plans, la
# différence entre bandes tourne autour de 50 ; sur une planche, autour de 5.
ECART_TUILAGE = 15


def _luminance(chemin: Path) -> float | None:
    """Luminance moyenne sur les premières images (0-255)."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "lavfi",
         f"movie={chemin}:s=v,signalstats", "-show_entries",
         "frame_tags=lavfi.signalstats.YAVG", "-of", "csv=p=0",
         "-read_intervals", "%+#40"],
        capture_output=True, text=True,
    )
    valeurs = [float(v) for v in r.stdout.split() if v.replace(".", "", 1).isdigit()]
    return sum(valeurs) / len(valeurs) if valeurs else None


def _fige(chemin: Path) -> bool:
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(chemin), "-vf",
         f"freezedetect=n=0.003:d={GEL_SECONDES}", "-map", "0:v", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    return "freeze_start" in r.stderr


def _tuilage(chemin: Path) -> int | None:
    """Le plan est-il une planche de vignettes ? Rend le nombre de bandes.

    Un plan monté à partir d'une planche donne une vidéo où le personnage
    apparaît trois fois, empilé — le montage n'y peut rien, c'est la source
    qu'il faut remplacer.
    """
    import tempfile

    from PIL import ImageChops, ImageStat

    with tempfile.TemporaryDirectory() as dossier:
        image = Path(dossier) / "f.jpg"
        r = subprocess.run(["ffmpeg", "-v", "quiet", "-ss", "1", "-i", str(chemin),
                            "-frames:v", "1", str(image), "-y"], capture_output=True)
        if r.returncode != 0 or not image.exists():
            return None
        try:
            vue = Image.open(image).convert("L").resize((96, 168))
        except OSError:
            return None

    def ecart(a: Image.Image, b: Image.Image) -> float:
        return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]

    for bandes in (3, 2):
        h = vue.height // bandes
        morceaux = [vue.crop((0, i * h, vue.width, (i + 1) * h)) for i in range(bandes)]
        ecarts = [ecart(morceaux[i], morceaux[i + 1]) for i in range(bandes - 1)]
        if max(ecarts) < ECART_TUILAGE:
            return bandes
    return None


def _dimensions(chemin: Path) -> tuple[int, int] | None:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "csv=p=0:s=x", str(chemin)],
        capture_output=True, text=True,
    )
    try:
        l, h = r.stdout.strip().split("x")[:2]
        return int(l), int(h)
    except ValueError:
        return None


def _replier(texte: str, fonte, dessin, largeur: int) -> list[str]:
    """Coupe un libellé sur plusieurs lignes plutôt que de le tronquer."""
    lignes, courant = [], ""
    for mot in texte.split():
        essai = f"{courant} {mot}".strip()
        if courant and dessin.textlength(essai, font=fonte) > largeur:
            lignes.append(courant)
            courant = mot
        else:
            courant = essai
    if courant:
        lignes.append(courant)
    return lignes


def controler(projet: Path, script: dict) -> list[Verdict]:
    """Un verdict par beat, du plus grave au plus anodin."""
    resultats: list[Verdict] = []
    for beat in script["beats"]:
        besoin = duree_ou_none(voice.chemin(projet, beat["id"])) \
            or duree_estimee(beat.get("texte", ""))
        src = visuals.source(projet, beat["id"])
        ligne: Verdict = {"beat": beat["id"], "fichier": src.name if src else None,
                          "besoin": round(besoin, 1), "alertes": [], "ok": False}
        if src is None:
            ligne["alertes"].append("aucun plan")
            resultats.append(ligne)
            continue

        dims = _dimensions(src)
        if dims:
            ligne["dimensions"] = f"{dims[0]}x{dims[1]}"
            if dims[0] > dims[1]:
                ligne["alertes"].append("paysage — recadrage 9:16 destructeur")
            elif dims[1] < 1280:
                ligne["alertes"].append(f"définition faible ({dims[1]}p)")

        if src.suffix.lower() in {".mp4", ".mov", ".m4v", ".webm"}:
            d = duree_ou_none(src)
            ligne["duree"] = round(d, 1) if d else None
            if d is None:
                ligne["alertes"].append("illisible")
            elif d < besoin - 0.2:
                ligne["alertes"].append(f"trop court ({d:.1f}s pour {besoin:.1f}s) — bouclé")
            if _fige(src):
                ligne["alertes"].append(f"figé plus de {GEL_SECONDES:.0f}s")

        bandes = _tuilage(src)
        if bandes:
            ligne["alertes"].append(
                f"planche de {bandes} vignettes, pas un plan — choisis une autre variante")

        lum = _luminance(src)
        if lum is not None:
            ligne["luminance"] = round(lum)
            if lum < LUMINANCE_MIN:
                ligne["alertes"].append(f"image très sombre (luminance {lum:.0f})")

        ligne["ok"] = not ligne["alertes"]
        resultats.append(ligne)
    return resultats


def planche(projet: Path, script: dict, resultats: list[Verdict]) -> Path:
    """Planche contact : trois images par plan, une ligne par beat."""
    travail = projet / "build" / "verif"
    travail.mkdir(parents=True, exist_ok=True)
    marge, gouttiere, largeur_libelle = 14, 8, 200
    lignes = []

    for res in resultats:
        src = visuals.source(projet, res["beat"])
        vignettes = []
        if src:
            d = duree_ou_none(src) or 1.0
            for i, t in enumerate((0.1, d / 2, max(0.1, d - 0.3))):
                png = travail / f"{res['beat']}_{i}.png"
                try:
                    ffmpeg(["-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
                            "-vf", f"scale={VIGNETTE[0]}:{VIGNETTE[1]}:"
                                   "force_original_aspect_ratio=decrease,"
                                   f"pad={VIGNETTE[0]}:{VIGNETTE[1]}:-1:-1:color=black",
                            str(png)], label=f"vignette {res['beat']}")
                    vignettes.append(Image.open(png).convert("RGB"))
                except Exception:
                    continue
        lignes.append((res, vignettes))

    hauteur_ligne = VIGNETTE[1] + gouttiere
    largeur = largeur_libelle + 3 * (VIGNETTE[0] + gouttiere) + marge
    image = Image.new("RGB", (largeur, marge + hauteur_ligne * len(lignes)), (14, 16, 20))
    d = ImageDraw.Draw(image)
    f_titre, f_petit = police(21), police(15)

    for i, (res, vignettes) in enumerate(lignes):
        y = marge + i * hauteur_ligne
        couleur = (61, 220, 132) if res["ok"] else (255, 91, 91)
        d.text((marge, y + 4), res["beat"], font=f_titre, fill=couleur)
        detail = [f"{res['besoin']:.1f}s requis"]
        reelle = res.get("duree")
        if reelle:
            detail.append(f"{reelle:.1f}s réel")
        dims = res.get("dimensions")
        if dims:
            detail.append(dims)
        neutres = len(detail)
        detail += res["alertes"] or ["ok"]
        ligne_y = y + 30
        for j, texte in enumerate(detail):
            for morceau in _replier(texte, f_petit, d, largeur_libelle - marge - 6):
                d.text((marge, ligne_y), morceau, font=f_petit,
                       fill=(180, 190, 205) if j < neutres else couleur)
                ligne_y += 18
                if ligne_y > y + VIGNETTE[1] - 10:
                    break
        for j, vignette in enumerate(vignettes[:3]):
            image.paste(vignette, (largeur_libelle + j * (VIGNETTE[0] + gouttiere), y))

    sortie = projet / "verification.png"
    image.save(sortie)
    info(f"Planche contact : {sortie}")
    return sortie
