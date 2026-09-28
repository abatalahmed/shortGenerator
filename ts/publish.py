"""Fiche de publication — la mise en ligne reste manuelle.

Il n'existe pas d'API TikTok grand public fiable pour publier : cette étape
s'arrête donc à un fichier prêt à copier-coller au moment de l'upload.
"""
from __future__ import annotations

from pathlib import Path

from . import voice
from .utils import duree, info


def _bloc_seo(script: dict) -> list[str]:
    """Ce qui se colle au moment de publier : titre, mot-clé, requêtes visées."""
    seo = script.get("seo") or {}
    if not seo:
        return []
    lignes = ["## Référencement", ""]
    if seo.get("titre_publication"):
        lignes += [f"**Titre** — {seo['titre_publication']}", ""]
    if seo.get("mot_cle_principal"):
        lignes += [f"**Mot-clé principal** — {seo['mot_cle_principal']}", ""]
    if seo.get("description"):
        lignes += ["**Description longue** (YouTube Shorts, Reels)", "",
                   seo["description"], ""]
    if seo.get("requetes"):
        lignes += ["**Recherches visées**", ""]
        lignes += [f"- {r}" for r in seo["requetes"]]
        lignes.append("")
    if seo.get("texte_couverture"):
        lignes += [f"**Texte de couverture** — {seo['texte_couverture']}", ""]
    lignes += ["Le mot-clé principal se place dans la légende, dans le texte à l'écran",
               "des deux premières secondes, et se prononce à voix haute : TikTok lit les",
               "trois.", ""]
    return lignes


def _credit_musique(script: dict) -> list[str]:
    """La mention de la piste utilisée, à recopier telle quelle dans la description."""
    from . import ambiance, formats

    voulue = formats.charger(script.get("format")).get("musique")
    mention = ambiance.credit(voulue) if voulue else ""
    if not mention:
        return []
    return ["## Mention à recopier dans la description", "",
            "La licence de la musique l'exige — sans elle, la piste n'est plus libre.",
            "", "```", mention, "```", ""]


def fiche(slug: str, projet: Path, script: dict, video: Path) -> Path:
    synthetiques = voice.beats_synthetiques(projet)
    lignes = [
        f"# {script.get('titre', slug)}",
        "",
        f"Fichier : `{video}`  ({duree(video):.1f}s)",
        f"Couverture : `{video.with_name(video.stem + '_couverture.jpg')}`",
        "",
        "## Légende",
        "",
        script.get("legende", "").strip(),
        "",
        " ".join(script.get("hashtags", [])),
        "",
        *_credit_musique(script),
        *_bloc_seo(script),
        "## Avant de publier",
        "",
        "- [ ] Les 2 premières secondes tiennent sans le son (texte à l'écran lisible)",
        "- [ ] Aucune faute dans les sous-titres incrustés",
    ]
    if synthetiques:
        lignes.append(f"- [ ] **Voix de synthèse sur {', '.join(synthetiques)}** : réenregistre "
                      "avec ta voix (`python tok.py voix <slug> --beat <id>`) avant publication")
    else:
        lignes.append("- [x] Voix personnelle enregistrée")
    for verif in script.get("a_verifier", []):
        lignes.append(f"- [ ] Vérifier : {verif}")
    lignes += [
        "- [ ] Étiquette « contenu généré par IA » si des plans viennent de Veo/Flow "
        "(TikTok la détecte de toute façon via le filigrane invisible)",
        "- [ ] Publier entre 12h-14h ou 19h-21h",
        "- [ ] Répondre aux 10 premiers commentaires dans l'heure",
        "",
        "## Script prononcé",
        "",
    ]
    for beat in script["beats"]:
        lignes.append(f"**{beat['id']}** ({beat['role']}) — {beat['texte']}")
        lignes.append("")

    f = projet / "out" / "publication.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lignes), encoding="utf-8")
    info(f"Fiche de publication : {f}")
    return f
