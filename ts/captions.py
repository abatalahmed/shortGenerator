"""Sous-titres brûlés.

Ce build de ffmpeg est compilé sans libfreetype ni libass : ni `drawtext`, ni
`subtitles` ne sont disponibles. Chaque bloc de sous-titre est donc rendu en PNG
transparent avec Pillow, puis incrusté par `overlay` sur une plage de temps.
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .config import (COULEUR_ACCENT, COULEUR_CONTOUR, COULEUR_SOUS_TITRE_EN,
                     COULEUR_TEXTE, ECART_BILINGUE, EPAISSEUR_CONTOUR, HAUTEUR,
                     LARGEUR, MAX_CAR_PAR_CHUNK, POLICES, POLICES_CANDIDATES,
                     TAILLE_ACCROCHE, TAILLE_SOUS_TITRE, TAILLE_SOUS_TITRE_EN,
                     Y_ACCROCHE, Y_SOUS_TITRE)
from .utils import Echec

DUREE_MIN_CHUNK = 0.34


def police(taille: int) -> ImageFont.FreeTypeFont:
    """Première police lisible : override du projet, puis polices système."""
    perso = sorted(p for p in POLICES.glob("*") if p.suffix.lower() in (".ttf", ".otf"))
    for p in [*perso, *POLICES_CANDIDATES]:
        if not Path(p).exists():
            continue
        try:
            return ImageFont.truetype(str(p), taille)
        except OSError:
            continue  # fichier corrompu ou format non géré
    raise Echec("Aucune police utilisable. Dépose un .ttf dans assets/fonts/.")


def decouper(texte: str, max_car: int = MAX_CAR_PAR_CHUNK) -> list[str]:
    """Découpe une phrase en blocs de 2-3 mots lisibles d'un coup d'œil.

    Le découpage respecte d'abord la ponctuation : un bloc ne chevauche jamais
    deux phrases, sinon l'œil lit « bleu. Ton œil te » et décroche.
    """
    blocs: list[str] = []
    for phrase in re.split(r"(?<=[.!?…:;])\s+", texte.strip()):
        if not phrase:
            continue
        courant = ""
        morceaux: list[str] = []
        for mot in re.findall(r"\S+", phrase):
            essai = f"{courant} {mot}".strip()
            if courant and len(essai) > max_car:
                morceaux.append(courant)
                courant = mot
            else:
                courant = essai
        if courant:
            morceaux.append(courant)
        # Un mot esseulé en fin de phrase repart avec le bloc précédent.
        if len(morceaux) > 1 and len(morceaux[-1]) <= 7 and \
                len(morceaux[-2]) + len(morceaux[-1]) + 1 <= max_car + 8:
            morceaux[-2:] = [f"{morceaux[-2]} {morceaux[-1]}"]
        blocs += morceaux
    return blocs


def _repartir(texte: str, parts: int) -> list[str]:
    """La traduction de la réplique, entière, sous chaque bloc français.

    Découper la traduction au prorata du français donnait des fragments qui ne
    veulent rien dire — « you know an » — parce que les deux langues ne rangent
    pas leurs mots dans le même ordre. La phrase anglaise reste donc affichée
    entière pendant toute la réplique : elle sert à comprendre, pas à suivre mot
    à mot. C'est aussi ainsi que lisent les sous-titres bilingues.
    """
    return [(texte or "").strip()] * max(parts, 0)


def minuter(beats: list[dict], durees: dict[str, float], pause: float = 0.0,
            karaoke: bool = False, format_: dict | None = None,
            bilingue: bool = False) -> list[dict]:
    """Construit la timeline globale des sous-titres.

    Chaque beat possède sa propre piste audio : la durée d'un bloc est donc
    proportionnelle à son nombre de caractères *à l'intérieur de son beat*, ce
    qui évite toute dérive de synchronisation entre les beats.
    """
    timeline, t = [], 0.0
    for beat in beats:
        d = durees.get(beat["id"])
        if d is None:
            continue
        blocs = decouper(beat.get("texte", ""))
        if blocs:
            traductions = (_repartir(beat.get("texte_en", ""), len(blocs))
                           if bilingue else [""] * len(blocs))
            poids = [max(len(b), 6) for b in blocs]
            total = sum(poids)
            debut = t
            couleur = COULEUR_ACCENT
            if format_:
                from . import formats
                couleur = formats.couleur_du_beat(format_, beat, COULEUR_ACCENT)
            for bloc, p, en in zip(blocs, poids, traductions):
                longueur = max(DUREE_MIN_CHUNK, d * p / total)
                fin = min(debut + longueur, t + d)
                if karaoke:
                    timeline += _karaoke(bloc, debut, fin, t, beat, couleur, en)
                    debut += longueur
                    continue
                timeline.append({
                    "texte": bloc,
                    "debut": round(debut, 3),
                    "fin": round(fin, 3),
                    # Temps relatifs au début du beat : les sous-titres sont
                    # incrustés dans chaque segment, pas sur la vidéo entière.
                    "debut_rel": round(debut - t, 3),
                    "fin_rel": round(fin - t, 3),
                    "beat": beat["id"],
                    "accent": beat.get("role") in ("reveal", "chute", "relance"),
                    "couleur": list(couleur),
                    "en": en,
                })
                debut += longueur
        t += d + pause
    return timeline


def _lignes(texte: str, fonte, dessin, largeur_utile: int) -> list[list[str]]:
    """Découpe en lignes, en gardant les mots séparés (le karaoké en a besoin)."""
    lignes, courante = [], []
    for mot in texte.split():
        essai = " ".join(courante + [mot])
        if courante and dessin.textlength(essai, font=fonte) > largeur_utile:
            lignes.append(courante)
            courante = [mot]
        else:
            courante.append(mot)
    if courante:
        lignes.append(courante)
    return lignes


def _rendre(texte: str, sortie: Path, taille: int, y_frac: float,
            couleur, majuscules: bool = False, fond: bool = False,
            mot_actif: int | None = None, accent: tuple = COULEUR_ACCENT,
            en: str = "", dims: tuple[int, int] | None = None) -> Path:
    """Rend un bloc de sous-titre.

    `mot_actif` colore un seul mot en accent, les autres en blanc : c'est le
    karaoké. Les mots sont alors dessinés un par un, à leur position mesurée,
    au lieu d'une ligne d'un seul tenant.
    """
    # Le point et la virgule finale ne servent à rien à l'écran et mangent une ligne.
    texte = texte.strip().rstrip(".,;:")
    if majuscules:
        texte = texte.upper()
    largeur, hauteur = dims or (LARGEUR, HAUTEUR)
    img = Image.new("RGBA", (largeur, hauteur), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = police(taille)

    # La marge suit la largeur : sur un cadre large, une ligne qui court d'un
    # bord à l'autre devient illisible — l'œil perd le début en arrivant au bout.
    marge = int(90 * largeur / 1080)
    lignes = _lignes(texte, f, d, largeur - 2 * marge)
    interligne = int(taille * 1.18)
    hauteur_bloc = interligne * len(lignes)

    # La seconde langue se place sous le bloc français : l'ensemble est recentré
    # sur la même ligne d'horizon, sinon le français remonte d'une vidéo à l'autre
    # selon la longueur de la traduction.
    f_en = police(TAILLE_SOUS_TITRE_EN) if en else None
    lignes_en: list[list[str]] = []
    interligne_en = int(TAILLE_SOUS_TITRE_EN * 1.16)
    if f_en:
        lignes_en = _lignes(en.strip(), f_en, d, largeur - 2 * marge)
    hauteur_en = interligne_en * len(lignes_en)
    ecart = int(taille * (ECART_BILINGUE - 1) + 14) if lignes_en else 0
    y = int(hauteur * y_frac) - (hauteur_bloc + ecart + hauteur_en) // 2

    if fond:
        larg = max(d.textlength(" ".join(l), font=f) for l in lignes) + 56
        x0 = (largeur - larg) / 2
        d.rounded_rectangle(
            [x0, y - 26, x0 + larg, y + hauteur_bloc + 18], radius=22, fill=(0, 0, 0, 165)
        )

    rang = 0
    espace = d.textlength(" ", font=f)
    for i, mots in enumerate(lignes):
        ligne = " ".join(mots)
        y_ligne = y + i * interligne
        if mot_actif is None:
            d.text((largeur / 2, y_ligne), ligne, font=f, fill=couleur, anchor="ma",
                   stroke_width=EPAISSEUR_CONTOUR, stroke_fill=COULEUR_CONTOUR)
            continue
        x = (largeur - d.textlength(ligne, font=f)) / 2
        for mot in mots:
            d.text((x, y_ligne), mot, font=f,
                   fill=accent if rang == mot_actif else COULEUR_TEXTE,
                   anchor="la", stroke_width=EPAISSEUR_CONTOUR, stroke_fill=COULEUR_CONTOUR)
            x += d.textlength(mot, font=f) + espace
            rang += 1

    if f_en:
        y_en = y + hauteur_bloc + ecart
        for i, mots in enumerate(lignes_en):
            d.text((largeur / 2, y_en + i * interligne_en), " ".join(mots), font=f_en,
                   fill=COULEUR_SOUS_TITRE_EN, anchor="ma",
                   stroke_width=max(3, EPAISSEUR_CONTOUR - 3), stroke_fill=COULEUR_CONTOUR)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    img.save(sortie)
    return sortie


def _karaoke(bloc: str, debut: float, fin: float, depart_beat: float,
             beat: dict, couleur: tuple = COULEUR_ACCENT,
             en: str = "") -> list[dict]:
    """Un affichage par mot : le bloc reste entier, le mot dit passe en accent.

    Sans transcription forcée, le minutage d'un mot se déduit de sa longueur —
    approximation suffisante à ce rythme, où un mot tient trois dixièmes.
    """
    mots = bloc.split()
    if len(mots) < 2:
        return [{"texte": bloc, "debut": round(debut, 3), "fin": round(fin, 3),
                 "debut_rel": round(debut - depart_beat, 3),
                 "fin_rel": round(fin - depart_beat, 3),
                 "beat": beat["id"], "accent": False, "mot": 0,
                 "couleur": list(couleur), "en": en}]
    poids = [max(len(m), 3) for m in mots]
    total = sum(poids)
    sortie, t = [], debut
    for i, p in enumerate(poids):
        longueur = (fin - debut) * p / total
        sortie.append({
            "texte": bloc, "mot": i,
            "debut": round(t, 3), "fin": round(min(t + longueur, fin), 3),
            "debut_rel": round(t - depart_beat, 3),
            "fin_rel": round(min(t + longueur, fin) - depart_beat, 3),
            "beat": beat["id"], "accent": False, "couleur": list(couleur),
            "en": en,
        })
        t += longueur
    return sortie


def rendre_timeline(timeline: list[dict], dossier: Path,
                    dims: tuple[int, int] | None = None) -> list[dict]:
    dossier.mkdir(parents=True, exist_ok=True)
    for i, bloc in enumerate(timeline):
        png = dossier / f"st_{i:03d}.png"
        accent = tuple(bloc.get("couleur") or COULEUR_ACCENT)
        _rendre(bloc["texte"], png, TAILLE_SOUS_TITRE, Y_SOUS_TITRE,
                accent if bloc["accent"] else COULEUR_TEXTE, majuscules=True,
                mot_actif=bloc.get("mot"), accent=accent, en=bloc.get("en", ""),
                dims=dims)
        bloc["png"] = str(png)
    return timeline


def rendre_accroche(texte: str, dossier: Path,
                    dims: tuple[int, int] | None = None) -> Path:
    return _rendre(texte, dossier / "accroche.png", TAILLE_ACCROCHE, Y_ACCROCHE,
                   COULEUR_TEXTE, majuscules=True, fond=True, dims=dims)
