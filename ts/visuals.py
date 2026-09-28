"""Plans visuels : une image ou un clip par beat, recadré en 9:16.

Dépose tes fichiers dans projets/<slug>/visuels/ nommés d'après l'id du beat
(hook.jpg, b1.mp4, chute.png...). Un beat sans fichier reçoit une carte de
remplacement, pour que le montage tourne dès le premier jet.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from .config import FPS, HAUTEUR, LARGEUR
from .captions import police
from .utils import Echec, est_video, ffmpeg, info

EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov", ".m4v")

# Tous les segments doivent sortir avec le MÊME format de pixel et la même
# plage de couleurs : une image fixe part en plage complète (yuvj420p) et suffit
# à faire reconfigurer le graphe de filtres à la concaténation — voir segment().
NORMALISATION = "scale=in_range=full:out_range=tv,format=yuv420p"

# Les clips générés sortent souvent en 464x832 : agrandis en bicubique, ils
# bouillent. Lanczos rend les contours, un léger masque flou compense la perte.
# Cela ne crée pas de détail — ça évite seulement de le perdre deux fois.
AGRANDISSEMENT = "unsharp=5:5:0.55:5:5:0.0"

# Amplitude du panoramique, en fraction de l'image agrandie.
MARGE_PANO = 0.06

# Un mouvement de caméra par rôle. `on` est le numéro d'image dans zoompan.
MOUVEMENTS = {
    "hook":      {"zoom": "min(1.0+0.0016*on,1.22)",
                  "x": "iw/2-(iw/zoom/2)", "y": "ih/2-(ih/zoom/2)"},
    "retention": {"zoom": "min(1.04+0.00035*on,1.16)", "miroir": True,
                  "x": "iw/2-(iw/zoom/2)+(iw*{marge})*(on/500-0.5)",
                  "x_bis": "iw/2-(iw/zoom/2)-(iw*{marge})*(on/500-0.5)",
                  "y": "ih/2-(ih/zoom/2)"},
    "relance":   {"zoom": "max(1.18-0.0009*on,1.02)",
                  "x": "iw/2-(iw/zoom/2)", "y": "ih/2-(ih/zoom/2)"},
    "reveal":    {"zoom": "min(1.0+0.0022*on,1.30)",
                  "x": "iw/2-(iw/zoom/2)", "y": "ih/2-(ih/zoom/2)"},
    "cta":       {"zoom": "min(1.06+0.0002*on,1.12)",
                  "x": "iw/2-(iw/zoom/2)", "y": "ih/2-(ih/zoom/2)"},
}
MOUVEMENTS["corps"] = MOUVEMENTS["retention"]
MOUVEMENTS["chute"] = MOUVEMENTS["reveal"]

PALETTE = [((18, 24, 38), (46, 62, 96)), ((32, 20, 38), (86, 46, 92)),
           ((16, 34, 32), (40, 92, 80)), ((38, 26, 16), (104, 66, 34))]


def dossier_visuels(projet: Path) -> Path:
    d = projet / "visuels"
    d.mkdir(parents=True, exist_ok=True)
    return d


def source(projet: Path, beat_id: str) -> Path | None:
    d = dossier_visuels(projet)
    for ext in EXTENSIONS:
        f = d / f"{beat_id}{ext}"
        if f.exists():
            return f
    return None


def carte_remplacement(beat: dict, sortie: Path, index: int,
                       dims: tuple[int, int] | None = None) -> Path:
    """Carte dégradée portant la description du plan manquant."""
    haut, bas = PALETTE[index % len(PALETTE)]
    largeur, hauteur = dims or (LARGEUR, HAUTEUR)
    img = Image.new("RGB", (largeur, hauteur))
    d = ImageDraw.Draw(img)
    for y in range(hauteur):
        k = y / hauteur
        d.line([(0, y), (largeur, y)],
               fill=tuple(int(h + (b - h) * k) for h, b in zip(haut, bas)))
    f_petite, f_grande = police(38), police(52)
    d.text((largeur / 2, hauteur * 0.40), f"PLAN MANQUANT · {beat['id']}".upper(),
           font=f_petite, fill=(255, 255, 255, 140), anchor="ma")
    texte = beat.get("visuel") or "(pas de description)"
    mots, lignes, courant = texte.split(), [], ""
    for mot in mots:
        essai = f"{courant} {mot}".strip()
        if courant and d.textlength(essai, font=f_grande) > largeur - 200:
            lignes.append(courant)
            courant = mot
        else:
            courant = essai
    lignes.append(courant)
    for i, ligne in enumerate(lignes[:6]):
        d.text((largeur / 2, hauteur * 0.46 + i * 64), ligne,
               font=f_grande, fill=(255, 255, 255, 220), anchor="ma")
    sortie.parent.mkdir(parents=True, exist_ok=True)
    img.save(sortie)
    return sortie


def _est_petit(src: Path, dims: tuple[int, int] | None = None) -> bool:
    """La source est-elle plus petite que la cible ? (donc agrandie au montage)"""
    import subprocess
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=height", "-of", "csv=p=0", str(src)],
        capture_output=True, text=True)
    try:
        largeur, hauteur = dims or (LARGEUR, HAUTEUR)
        return int(r.stdout.strip().split(",")[0]) < max(largeur, hauteur)
    except (ValueError, IndexError):
        return False


def segment(beat: dict, duree_cible: float, projet: Path, sortie: Path, index: int,
            incrustations: list[dict] | None = None,
            dims: tuple[int, int] | None = None) -> Path:
    """Produit un clip muet, au cadre du projet, de la durée demandée.

    Les sous-titres du beat sont brûlés ici, dans un graphe court, plutôt que sur
    la vidéo entière : une chaîne de cent `overlay` sur trois mille images met des
    dizaines de minutes, la même chaîne découpée par segment met quelques secondes.

    Format de sortie strictement identique d'un segment à l'autre (`setsar=1`,
    plage TV, yuv420p) : au moindre changement de paramètre, ffmpeg reconfigure
    le graphe de filtres pendant le montage, les entrées PNG des sous-titres
    sont alors déjà en fin de flux, et plus aucun sous-titre ne s'affiche après
    ce point — sans la moindre erreur.
    """
    largeur, hauteur = dims or (LARGEUR, HAUTEUR)
    src = source(projet, beat["id"])
    if src is None:
        src = carte_remplacement(beat, projet / "build" / f"carte_{beat['id']}.png",
                                 index, dims)

    frames = max(2, int(round(duree_cible * FPS)))
    incrustations = incrustations or []
    entrees_st, chaine_st = [], ""
    for i, inc in enumerate(incrustations, start=1):
        entrees_st += ["-loop", "1", "-framerate", str(FPS), "-i", inc["png"]]
        entree, sortie_st = f"[v{i - 1}]" if i > 1 else "[base]", f"[v{i}]"
        chaine_st += (f";{entree}[{i}:v]overlay=0:0:"
                      f"enable='between(t,{inc['debut']},{inc['fin']})'{sortie_st}")
    fin_chaine = f"[v{len(incrustations)}]" if incrustations else "[base]"

    if est_video(src):
        # Recadrage plein cadre, boucle si le plan est plus court que la voix.
        base = (f"[0:v]scale={largeur}:{hauteur}:force_original_aspect_ratio=increase,"
                f"crop={largeur}:{hauteur},fps={FPS},setsar=1,{NORMALISATION}[base]")
        ffmpeg([
            "-stream_loop", "-1", "-i", str(src), *entrees_st,
            "-t", f"{duree_cible:.3f}", "-an",
            "-filter_complex", base + chaine_st, "-map", fin_chaine,
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p", "-color_range", "tv", str(sortie),
        ], label=f"segment vidéo {beat['id']}")
    else:
        # Le mouvement raconte : on pousse quand on affirme, on recule quand on
        # ouvre une question, on dérive pendant qu'on explique. Une image fixe
        # six secondes fait décrocher ; un mouvement au hasard fatigue. C'est
        # donc le rôle du beat qui décide.
        m = MOUVEMENTS.get(beat.get("role") or "corps", MOUVEMENTS["corps"])
        z = m["zoom"]
        x = (m["x_bis"] if (index % 2 and m.get("miroir")) else m["x"])
        x, y = x.format(marge=MARGE_PANO), m["y"].format(marge=MARGE_PANO)
        agrandi = _est_petit(src, dims)
        base = (f"[0:v]scale={largeur*2}:{hauteur*2}:"
                f"force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={largeur*2}:{hauteur*2},"
                f"zoompan=z='{z}':d={frames}:x='{x}':y='{y}'"
                f":s={largeur}x{hauteur}:fps={FPS},setsar=1,"
                + (f"{AGRANDISSEMENT}," if agrandi else "")
                + f"{NORMALISATION}[base]")
        ffmpeg([
            "-loop", "1", "-i", str(src), *entrees_st,
            "-t", f"{duree_cible:.3f}", "-an",
            "-filter_complex", base + chaine_st, "-map", fin_chaine,
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p", "-color_range", "tv", str(sortie),
        ], label=f"segment image {beat['id']}")
    return sortie


def etat(projet: Path, script: dict) -> list[tuple[str, str]]:
    lignes = []
    for beat in script["beats"]:
        src = source(projet, beat["id"])
        lignes.append((beat["id"], src.name if src else "—"))
    return lignes


def exporter_prompts(projet: Path, script: dict) -> Path:
    """Fiche de prompts à coller dans Flow / Veo, un plan par beat.

    Exactement les prompts que le pilotage automatique enverrait : charte de la
    chaîne et fiche des personnages comprises. Sans elles, un plan collé à la
    main donne une mascotte différente à chaque vidéo — ce qui défait
    précisément ce que la bible de personnages sert à tenir.
    """
    from . import generation

    lignes = [f"# Plans à générer — {script.get('titre', projet.name)}", ""]
    lignes.append("Format 9:16, sans texte incrusté, sans voix. Un fichier par beat,")
    lignes.append(f"à déposer dans {projet / 'visuels'} sous le nom <id>.mp4 ou <id>.jpg.")
    lignes.append("")
    prompts = dict(generation._prompts(projet, script))
    roles = {b["id"]: b for b in script["beats"]}
    for beat_id, prompt in prompts.items():
        b = roles.get(beat_id, {})
        lignes += [f"## {beat_id}  ({b.get('role', '')})",
                   f"Voix off : {b.get('texte', '')}",
                   f"Prompt : {prompt}", ""]
    f = projet / "plans_a_generer.md"
    f.write_text("\n".join(lignes), encoding="utf-8")
    info(f"Prompts écrits : {f}")
    return f
