#!/usr/bin/env python3
"""tokscript — chaîne de production de vidéos TikTok courtes (FR).

  1. idées      python tok.py idees --theme "optique"
  2. script     python tok.py idees --prendre 3      (ou: nouveau "<sujet>")
  3. tournage   python tok.py tournage <slug>
  4. voix       python tok.py voix <slug>            (ou: apercu <slug>)
  5. montage    python tok.py monter <slug>
  6. publier    projets/<slug>/out/publication.md

  python tok.py web        # les six étapes dans le navigateur
    python tok.py plans <slug>          # prompts à coller dans Flow / Veo
    python tok.py voix <slug>           # enregistre ta voix, beat par beat
    python tok.py apercu <slug>         # voix de travail (macOS say) pour tester le montage
    python tok.py monter <slug>
    python tok.py etat <slug>
    python tok.py liste
    python tok.py web                   # tout ça dans le navigateur
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ts import (assemble, attribution, comfyui, formats, generation, idees, precision,
                publish, script_gen, serveur, tournage, traduction, transcript, verif,
                visuals, voice)
from ts.config import (CADRES, DUREE_CIBLE_S, EFFORT_CLI, MOTEUR_VOIX,
                       PROJETS, VITESSE_EDGE)
from ts.utils import (Echec, avertir, charger_script, coller, copier, dossier_projet,
                      duree, ecrire_script, etape, info)


def cmd_nouveau(a):
    etape("Écriture du script")
    slug, script = script_gen.creer_projet(a.sujet, a.angle, a.notes, a.vide,
                                           a.modele, a.effort, a.duree, a.format,
                                           a.cta)
    projet = PROJETS / slug
    (projet / "visuels").mkdir(parents=True, exist_ok=True)
    (projet / "audio").mkdir(parents=True, exist_ok=True)
    if a.cadre:
        # Le cadre est écrit dans le projet : les prompts visuels le réclameront,
        # et le montage s'y tiendra sans qu'on ait à le redire.
        script["cadre"] = a.cadre
        ecrire_script(slug, script)
        info(f"cadre : {a.cadre}")
    info(f"projet : {projet}")
    if not a.vide:
        print()
        for b in script["beats"]:
            print(f"  [{b['role']:>5}] {b['texte']}")
        print(f"\n  Accroche écran : {script['accroche_ecran']}")
        print(f"  Légende : {script['legende']}")
        print(f"  {' '.join(script['hashtags'])}")
        if script.get("a_verifier"):
            print("\n  À vérifier avant publication :")
            for v in script["a_verifier"]:
                print(f"   · {v}")
    visuals.exporter_prompts(projet, script)
    print(f"\n  Suite :  python tok.py voix {slug}")


def cmd_idees(a):
    """Étape 1 : proposer des sujets, ou reprendre la dernière liste."""
    liste = (idees.charger() if a.liste
             else idees.proposer(a.theme, a.nombre, a.modele, a.effort, a.format))
    if not liste:
        raise Echec("Aucune idée en mémoire. Lance `python tok.py idees`.")
    if a.prendre:
        if not 1 <= a.prendre <= len(liste):
            raise Echec(f"Choisis un numéro entre 1 et {len(liste)}.")
        idee = liste[a.prendre - 1]
        etape(f"Écriture du script — {idee['sujet']}")
        slug, script = script_gen.creer_projet(
            idee["sujet"], idee.get("angle"), f"Hook suggéré : {idee.get('hook', '')}",
            False, a.modele, a.effort, a.duree, a.format)
        _montrer_script(slug, script)
        return
    etape("Idées")
    print()
    for i, idee in enumerate(liste, 1):
        marque = {"facile": "●", "moyen": "◐", "difficile": "○"}[idee["tournage"]]
        print(f"  {i:>2}. {marque} {idee['sujet']}")
        print(f"      « {idee['hook']} »")
        if idee.get("materiel"):
            print(f"      à l'image : {', '.join(idee['materiel'])}")
        print()
    illustre = bool(formats.charger(a.format).get("personnages"))
    quoi = "à mettre en image" if illustre else "à filmer"
    info(f"● facile {quoi}  ◐ moyen  ○ difficile")
    info(f"Pour écrire un script :  python tok.py idees --prendre <numéro>")


def cmd_preciser(a):
    """Rend les plans visuels exacts : chaque scène nomme ce dont parle sa réplique."""
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape("Précision des plans")
    changes = precision.preciser(a.slug, projet, script, a.tout, a.modele, a.effort)
    info(f"{len(changes)} plans réécrits")


def cmd_tournage(a):
    """Étape 3 : plan de tournage à partir du script et des durées réelles."""
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape("Préparation du tournage")
    if a.fichier or a.coller:
        texte = Path(a.fichier).read_text(encoding="utf-8") if a.fichier else coller()
        tournage.depuis_reponse(projet, script, texte)
    elif a.prompt:
        texte = tournage.prompt_complet(projet, script)
        print()
        print(texte)
        print()
        if copier(texte):
            info("copié dans le presse-papiers.")
        info(f"Ensuite :  python tok.py tournage {a.slug} --coller")
        return
    else:
        tournage.preparer(projet, script, a.modele, a.effort)
    info("Filme, puis dépose les fichiers dans visuels/ (ou glisse-les dans l'interface).")


def _montrer_script(slug, script):
    info(f"projet : {PROJETS / slug}")
    print()
    for b in script["beats"]:
        print(f"  [{b['role']:>5}] {b['texte']}")
    print(f"\n  Accroche écran : {script['accroche_ecran']}")
    visuals.exporter_prompts(PROJETS / slug, script)
    print(f"\n  Suite :  python tok.py tournage {slug}")


def cmd_session(a):
    """Dit si un profil contient une session Google utilisable."""
    from ts import navigateur
    etape("État de la session")
    if a.profil:
        ok, detail = navigateur.session_active(navigateur.CHROME_SYSTEME, a.profil)
        info(f"{a.profil} (Chrome système) : {'✓' if ok else '✗'} {detail}")
    else:
        ok, detail = navigateur.session_active()
        info(f"profil dédié : {'✓' if ok else '✗'} {detail}")
    if not ok:
        info("Pour t'y connecter :  python tok.py connexion --site flow")


def cmd_navigateur(a):
    """Lance le navigateur unique, à garder ouvert pour toute la session."""
    etape("Navigateur de travail")
    generation.ouvrir_navigateur(a.site)
    info("Ensuite, sans fermer la fenêtre :")
    info("  python tok.py generer <slug> --attacher")


def cmd_connexion(a):
    """Se connecter au site dans un Chrome ordinaire, une fois pour toutes."""
    etape(f"Connexion à {a.site}")
    generation.connexion(a.site)
    info("Ensuite :  python tok.py generer <slug>")


def cmd_generer(a):
    """Étape 3bis : générer les plans sur un site sans API, via Chrome piloté, ou ComfyUI."""
    if a.site in ("comfy", "comfyui"):
        mode = "video" if getattr(a, "video", False) else "image"
        comfyui.generer_projet(a.slug, mode=mode, checkpoint=getattr(a, "checkpoint", None), ecraser=getattr(a, "ecraser", False))
        return
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    if a.inspecter:
        generation.inspecter(a.site, projet, a.profil, a.copie)
        return
    beats = a.beat.split(",") if a.beat else None
    if not beats and not a.veille and not a.sans_attribution:
        # Les variantes déjà récoltées avant de générer quoi que ce soit : une
        # interruption laisse souvent des clips utilisables qu'il suffit de placer.
        etape("Reprise : attribution des variantes déjà là")
        try:
            deja = attribution.attribuer(projet, script)
            info(f"{len(deja)} plans récupérés sans rien regénérer")
            script = charger_script(a.slug)
        except Echec as e:
            info(str(e))
    if a.veille:
        etape(f"Veille — génère dans ton navigateur, je range ({a.site})")
        faits = generation.veille(projet, script, a.site,
                                  Path(a.dossier) if a.dossier else None, beats)
    else:
        # Même chemin que l'interface : navigateur déjà ouvert, projet studio
        # dédié, récolte selon le mode du site.
        etape(f"Génération des plans ({a.site})")
        recolte = generation.recolter_projet(projet, script, a.site, beats)
        faits = [f for fichiers in recolte.values() for f in fichiers]
    info(f"{len(faits)} variantes rapportées")
    if not a.sans_attribution:
        # Le nom de fichier ne dit pas à quel beat la scène appartient : on
        # regarde avant de ranger.
        etape("Attribution des plans")
        choix = attribution.attribuer(projet, charger_script(a.slug))
        info(f"{len(choix)} plans attribués")
    info(f"Contrôle :  python tok.py verifier {a.slug}")


def cmd_comfyui(a):
    """Génération locale des plans visuels via ComfyUI (zéro quota, 100% local sur Apple Silicon)."""
    mode = "video" if getattr(a, "video", False) else "image"
    comfyui.generer_projet(a.slug, mode=mode, checkpoint=a.checkpoint or None, ecraser=a.ecraser)


def cmd_attribuer(a):
    """Fait regarder les variantes et attribue chaque plan à son beat."""
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape("Attribution des plans")
    choix = attribution.attribuer(projet, script, a.modele, not a.essai, a.tout)
    info(f"{len(choix)} plans attribués" + (" (essai, rien installé)" if a.essai else ""))


def cmd_traduire(a):
    """Décline un projet dans une autre langue, plans compris."""
    dossier_projet(a.slug)
    etape(f"Traduction en {traduction.LANGUES.get(a.langue, a.langue)}")
    nouveau, script = traduction.traduire(a.slug, a.langue, a.modele, a.effort)
    print()
    for b in script["beats"]:
        print(f"  [{b['role']:>9}] {b['texte']}")
    print(f"\n  Suite :  python tok.py apercu {nouveau}  puis  monter {nouveau}")


def cmd_verifier(a):
    """Contrôle technique des plans, puis planche contact à regarder."""
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape("Contrôle des plans")
    resultats = verif.controler(projet, script)
    print()
    for r in resultats:
        marque = "✓" if r["ok"] else "✗"
        detail = f"{r['fichier'] or '—':<22}"
        reelle = r.get("duree")
        if reelle:
            detail += f" {reelle:>5.1f}s / {r['besoin']:.1f}s requis"
        print(f"  {marque} {r['beat']:<8} {detail}")
        for alerte in r["alertes"]:
            print(f"      → {alerte}")
    print()
    bons = sum(1 for r in resultats if r["ok"])
    info(f"{bons}/{len(resultats)} plans exploitables")
    verif.planche(projet, script, resultats)


def cmd_transcript(a):
    """Écrit un script original à partir des faits d'un transcript."""
    etape("Lecture du transcript")
    if a.coller:
        source = coller()
        if not source.strip():
            raise Echec("Le presse-papiers est vide.")
    elif a.fichier:
        source = Path(a.fichier)
    elif not sys.stdin.isatty():
        source = sys.stdin.read()
    else:
        raise Echec("Donne un fichier, --coller, ou passe le texte sur l'entrée standard.")
    slug, script = transcript.creer_projet(source, a.duree, a.format,
                                           a.angle, a.modele, a.effort)
    _montrer_script(slug, script)


def cmd_prompt(a):
    """Affiche le prompt à coller dans une invite `agy` déjà ouverte."""
    texte = script_gen.prompt_complet(a.sujet, a.angle, a.notes, a.duree)
    if a.brut:
        print(texte)
        return
    etape("Prompt à coller dans ton invite `agy`")
    print()
    print(texte)
    print()
    if copier(texte):
        info("copié dans le presse-papiers.")
    info("Ensuite, récupère la réponse :  python tok.py coller \"" + a.sujet + "\"")


def cmd_coller(a):
    """Crée le projet à partir d'une réponse obtenue ailleurs."""
    if a.fichier:
        texte = Path(a.fichier).read_text(encoding="utf-8")
        source = a.fichier
    elif not sys.stdin.isatty():
        texte, source = sys.stdin.read(), "l'entrée standard"
    else:
        texte, source = coller(), "le presse-papiers"
    etape(f"Lecture depuis {source}")
    slug, script = script_gen.depuis_reponse(texte, a.sujet, a.duree)
    info(f"projet : {PROJETS / slug}")
    print()
    for b in script["beats"]:
        print(f"  [{b['role']:>5}] {b['texte']}")
    visuals.exporter_prompts(PROJETS / slug, script)
    print(f"\n  Suite :  python tok.py tournage {slug}")


def cmd_plans(a):
    projet = dossier_projet(a.slug)
    visuals.exporter_prompts(projet, charger_script(a.slug))


def cmd_voix(a):
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    if a.micros:
        print(voice.peripheriques())
        return
    beats = [b for b in script["beats"] if not a.beat or b["id"] == a.beat]
    if not beats:
        raise Echec(f"Beat inconnu : {a.beat}")
    if a.chanson:
        # Un chant arrive d'un seul tenant : il se découpe, il ne s'enregistre
        # pas beat par beat.
        voice.importer_chanson(projet, script, Path(a.chanson).expanduser())
        return
    if a.importer:
        if len(beats) != 1:
            raise Echec("--importer exige --beat <id>")
        voice.importer(projet, beats[0]["id"], Path(a.importer))
        return
    for b in beats:
        print(f"\n  À lire : {b['texte']}")
        input("  [entrée] pour démarrer l'enregistrement…")
        voice.enregistrer(projet, b["id"], a.micro)


def cmd_apercu(a):
    projet = dossier_projet(a.slug)
    etape(f"Voix de synthèse ({a.moteur})")
    faits = voice.apercu(projet, charger_script(a.slug), a.moteur, a.voix, 185, a.vitesse)
    info(f"{len(faits)} beats synthétisés")


def cmd_monter(a):
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    if a.cadre:
        # Remonter dans un autre cadre ne touche pas au script : on ne fait
        # qu'imposer le format d'image de CE montage.
        script = {**script, "cadre": a.cadre}
    video = assemble.monter(a.slug, projet, script)
    publish.fiche(a.slug, projet, script, video)
    etape("Terminé")
    info(str(video))
    if voice.est_apercu(projet):
        avertir("Montage fait avec la voix de synthèse : c'est un brouillon, pas une publication.")


def cmd_etat(a):
    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape(f"{script.get('titre', a.slug)}  ({script.get('angle', '?')})")
    print(f"  {'beat':<8} {'rôle':<7} {'voix':>8}  visuel")
    for beat in script["beats"]:
        f = voice.chemin(projet, beat["id"])
        d = f"{duree(f):.1f}s" if f.exists() else "—"
        src = visuals.source(projet, beat["id"])
        print(f"  {beat['id']:<8} {beat['role']:<7} {d:>8}  {src.name if src else '—'}")
    if restants := voice.beats_synthetiques(projet):
        avertir(f"Voix de synthèse sur : {', '.join(restants)}")


def cmd_web(a):
    serveur.demarrer(a.port, recharger=not a.sans_rechargement)


def cmd_formats(a):
    """Les formats de chaîne disponibles."""
    etape("Formats")
    for cle in formats.tous():
        # `charger` et non `tous` : un format qui hérite d'un gabarit n'a ses
        # champs complets qu'une fois l'héritage résolu.
        f = formats.charger(cle)
        print(f"\n  {cle}")
        print(f"    {f['nom']}")
        print(f"    domaine     : {f.get('domaine', '')[:80]}")
        if f.get("personnages"):
            print(f"    personnages : {', '.join(p['role'] for p in f['personnages'])}")
        print(f"    durée       : {f.get('duree_conseillee', '?')}s"
              + ("  · sous-titres FR/EN" if f.get("bilingue") else ""))
        print(f"    karaoké     : {'oui' if f.get('karaoke') else 'non'}")
    print()
    info("À la création :  python tok.py nouveau \"<sujet>\" --format tech-duo")


def cmd_chanter(a):
    """Fait chanter le script par ACE-Step, en local."""
    from ts import chant

    projet = dossier_projet(a.slug)
    script = charger_script(a.slug)
    etape("Chant")
    fichier = chant.chanter(projet, script, a.duree, installer=not a.sans_installer)
    etape("Terminé")
    info(str(fichier))
    if not a.sans_installer:
        info(f"Suite :  python tok.py monter {a.slug}")


def cmd_studio(a):
    """L'état du studio de génération, avant de lancer une série."""
    from ts import generation

    etape("État du studio")
    for nom in ([a.site] if a.site else
                [c for c in generation.sites() if not c.startswith("_")]):
        e = generation.diagnostic_studio(nom)
        marque = "✓ utilisable" if e["utilisable"] else f"✗ {e['motif']}"
        print(f"\n  {nom:8} {marque}")
        print(f"           {e['detail']}")
    print()


def cmd_musique(a):
    """État des ambiances musicales, et pose d'une piste téléchargée."""
    from ts import ambiance

    if a.poser:
        if not a.pour:
            raise Echec("Indique l'ambiance :  --poser <fichier> --pour calme-berceuse")
        ambiance.poser(Path(a.poser).expanduser(), a.pour, a.credit or "")
        return
    etape("Ambiances musicales")
    presentes = {f.stem: f for f in ambiance.pistes_disponibles()}
    for nom, formats_ in ambiance.ambiances_attendues().items():
        piste = presentes.get(nom)
        marque = f"✓ {piste.name}" if piste else "✗ manquante"
        print(f"\n  {nom:20} {marque}")
        if mention := ambiance.credit(nom):
            print(f"    à créditer : {mention.splitlines()[0][:66]}")
        for f in formats_:
            print(f"    · {f}")
    autres = [f.name for n, f in presentes.items()
              if n not in ambiance.ambiances_attendues()]
    if autres:
        print(f"\n  autres pistes : {', '.join(autres)}")
    print()
    info("Pixabay, Uppbeat ou YouTube Audio Library ; évite les pistes marquées")
    info("« Content ID Registered », elles peuvent déclencher une revendication.")
    info("Puis :  python tok.py musique --poser ~/Downloads/<piste>.mp3 --pour <ambiance>")


def cmd_profils(a):
    """Les profils du Chrome de la machine, pour en choisir un déjà connecté."""
    from ts import navigateur
    profils = navigateur.profils_disponibles()
    if not profils:
        raise Echec("Aucun profil Chrome trouvé sur cette machine.")
    etape("Profils Chrome")
    for dossier, nom, compte in profils:
        print(f"  {dossier:<12} {nom:<22} {compte or '(pas de compte)'}")
    print()
    info("Utilise-le ainsi :  python tok.py generer <slug> --profil \"Profile 14\"")
    if navigateur.chrome_en_cours():
        info("Chrome est ouvert : quitte-le (Cmd-Q) avant de lancer la génération, "
             "il refuse de partager un profil entre deux instances.")


def cmd_liste(a):
    if not PROJETS.exists() or not any(PROJETS.iterdir()):
        info("Aucun projet. `python tok.py nouveau \"<sujet>\"`")
        return
    for d in sorted(p for p in PROJETS.iterdir() if p.is_dir()):
        sortie = d / "out"
        marque = "✓" if sortie.exists() and any(sortie.glob("*.mp4")) else " "
        print(f"  {marque} {d.name}")


def main():
    p = argparse.ArgumentParser(prog="tok.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("nouveau", help="écrit un script et crée le projet")
    n.add_argument("sujet")
    n.add_argument("--angle", choices=["le-sais-tu", "mythe-ou-realite", "pourquoi",
                                       "jamais-explique", "anecdote"])
    n.add_argument("--notes", default="", help="contraintes supplémentaires")
    n.add_argument("--format", default=None, metavar="CLE",
                   help="format de chaîne : standard, tech-duo… (`python tok.py formats`)")
    n.add_argument("--duree", type=int, default=DUREE_CIBLE_S, metavar="S",
                   help="durée visée en secondes ; au-delà de 60 s, le script passe "
                        "en format long avec relances")
    n.add_argument("--modele", default="",
                   help="modèle explicite ; vide = celui du moteur actif "
                        "(voir --cli)")
    n.add_argument("--effort", default=EFFORT_CLI,
                   choices=["low", "medium", "high", "xhigh", "max"],
                   help="profondeur de raisonnement — le poste de coût principal")
    n.add_argument("--cta", choices=list(script_gen.CTA_DEMANDES), default=None,
                   help="action demandée au spectateur : commentaire, abonnement, "
                        "like, partage, enregistrement")
    n.add_argument("--cadre", choices=list(CADRES), default=None,
                   help="format d'image : 9:16 (défaut, TikTok), 16:9 (YouTube), 1:1")
    n.add_argument("--vide", action="store_true", help="gabarit à remplir, sans appel au modèle")
    n.set_defaults(func=cmd_nouveau)

    id_ = sub.add_parser("idees", help="propose des sujets tournables (étape 1)")
    id_.add_argument("--theme", default="", help="thème ou contrainte")
    id_.add_argument("--nombre", type=int, default=8)
    id_.add_argument("--liste", action="store_true", help="réafficher la dernière liste")
    id_.add_argument("--prendre", type=int, metavar="N", help="écrire le script de l'idée N")
    id_.add_argument("--format", default=None, metavar="CLE")
    id_.add_argument("--duree", type=int, default=DUREE_CIBLE_S, metavar="S",
                     help="durée visée du script écrit avec --prendre")
    id_.add_argument("--modele", default="")
    id_.add_argument("--effort", default=EFFORT_CLI,
                     choices=["low", "medium", "high", "xhigh", "max"])
    id_.set_defaults(func=cmd_idees)

    pc = sub.add_parser("preciser", help="réécrit les plans visuels trop vagues")
    pc.add_argument("slug")
    pc.add_argument("--tout", action="store_true", help="réécrire tous les plans, pas seulement les vagues")
    pc.add_argument("--modele", default="")
    pc.add_argument("--effort", default=EFFORT_CLI,
                    choices=["low", "medium", "high", "xhigh", "max"])
    pc.set_defaults(func=cmd_preciser)

    to = sub.add_parser("tournage", help="plan de tournage du projet (étape 3)")
    to.add_argument("slug")
    to.add_argument("--prompt", action="store_true", help="afficher le prompt, sans appel")
    to.add_argument("--coller", action="store_true", help="lire la réponse du presse-papiers")
    to.add_argument("--fichier", help="lire la réponse dans un fichier")
    to.add_argument("--modele", default="")
    to.add_argument("--effort", default=EFFORT_CLI,
                    choices=["low", "medium", "high", "xhigh", "max"])
    to.set_defaults(func=cmd_tournage)

    se = sub.add_parser("session", help="vérifie si un profil est connecté à Google")
    se.add_argument("--profil", metavar="DOSSIER",
                    help="profil du Chrome système, ex. \"Profile 14\"")
    se.set_defaults(func=cmd_session)

    nv = sub.add_parser("navigateur", help="lance le navigateur unique, à garder ouvert")
    nv.add_argument("--site", default="flow")
    nv.set_defaults(func=cmd_navigateur)

    cx = sub.add_parser("connexion", help="se connecter au site de génération, sans automatisation")
    cx.add_argument("--site", default="flow")
    cx.set_defaults(func=cmd_connexion)

    ge = sub.add_parser("generer", help="génère les plans via Chrome piloté (sans API)")
    ge.add_argument("slug")
    ge.add_argument("--site", default="flow", help="flow, vibes… (voir data/selecteurs.json)")
    ge.add_argument("--auto", action="store_true",
                    help="remplir et cliquer via les sélecteurs, au lieu du mode assisté")
    ge.add_argument("--beat", help="ne régénérer que ces beats (séparés par des virgules)")
    ge.add_argument("--profil", metavar="DOSSIER",
                    help="profil Chrome déjà connecté à réutiliser, ex. \"Profile 14\" "
                         "(Chrome doit être fermé ; voir `python tok.py profils`)")
    ge.add_argument("--sans-attribution", dest="sans_attribution", action="store_true",
                    help="ne pas attribuer les variantes après la génération")
    ge.add_argument("--attacher", action="store_true",
                    help="rejoindre le navigateur déjà ouvert par `tok.py navigateur`")
    ge.add_argument("--veille", action="store_true",
                    help="ne pilote aucun navigateur : tu génères dans le tien, "
                         "le script surveille les téléchargements et range")
    ge.add_argument("--dossier", help="dossier surveillé (défaut ~/Downloads)")
    ge.add_argument("--copier", dest="copie", action="store_true",
                    help="travailler sur une copie du profil — la session Google ne suit pas")
    ge.add_argument("--inspecter", action="store_true",
                    help="ouvrir le site et lister ses champs, pour régler les sélecteurs")
    ge.add_argument("--checkpoint", default="", help="modèle checkpoint pour ComfyUI")
    ge.add_argument("--video", action="store_true", help="générer de vrais clips vidéo MP4 (LTX-Video) avec ComfyUI")
    ge.add_argument("--ecraser", action="store_true", help="écraser les plans déjà existants")
    ge.set_defaults(func=cmd_generer)

    cf = sub.add_parser("comfyui", help="génère les plans avec ComfyUI en local sur Apple Silicon (zéro quota)")
    cf.add_argument("slug")
    cf.add_argument("--video", action="store_true", help="générer de vrais clips vidéo MP4 5s avec LTX-Video au lieu d'images")
    cf.add_argument("--checkpoint", default="", help="nom du checkpoint dans ComfyUI")
    cf.add_argument("--ecraser", action="store_true", help="écraser les plans existants")
    cf.set_defaults(func=cmd_comfyui)

    at = sub.add_parser("attribuer", help="choisit le bon plan pour chaque beat, en les regardant")
    at.add_argument("slug")
    at.add_argument("--modele", default="")
    at.add_argument("--essai", action="store_true", help="proposer sans installer")
    at.add_argument("--tout", action="store_true",
                    help="remettre en jeu même les beats déjà servis")
    at.set_defaults(func=cmd_attribuer)

    td = sub.add_parser("traduire", help="décline un projet dans une autre langue")
    td.add_argument("slug")
    td.add_argument("--langue", default="en-GB", choices=list(traduction.LANGUES))
    td.add_argument("--modele", default="")
    td.add_argument("--effort", default=EFFORT_CLI,
                    choices=["low", "medium", "high", "xhigh", "max"])
    td.set_defaults(func=cmd_traduire)

    ve = sub.add_parser("verifier", help="contrôle les plans et produit une planche contact")
    ve.add_argument("slug")
    ve.set_defaults(func=cmd_verifier)

    tr = sub.add_parser("transcript",
                        help="écrit un script original à partir d'un transcript (.txt/.srt/.vtt/.md)")
    tr.add_argument("fichier", nargs="?", help="fichier .txt/.srt/.vtt/.md ; sinon --coller")
    tr.add_argument("--coller", action="store_true", help="lire le transcript du presse-papiers")
    tr.add_argument("--format", default=None, metavar="CLE")
    tr.add_argument("--duree", type=int, default=DUREE_CIBLE_S, metavar="S")
    tr.add_argument("--angle", choices=list(script_gen.ANGLES))
    tr.add_argument("--modele", default="")
    tr.add_argument("--effort", default=EFFORT_CLI,
                    choices=["low", "medium", "high", "xhigh", "max"])
    tr.set_defaults(func=cmd_transcript)

    pr = sub.add_parser("prompt", help="affiche le prompt à coller dans `agy` (aucun appel)")
    pr.add_argument("sujet")
    pr.add_argument("--angle", choices=list(script_gen.ANGLES))
    pr.add_argument("--notes", default="")
    pr.add_argument("--duree", type=int, default=DUREE_CIBLE_S, metavar="S")
    pr.add_argument("--brut", action="store_true", help="le prompt seul, sans décor")
    pr.set_defaults(func=cmd_prompt)

    co = sub.add_parser("coller", help="crée le projet depuis une réponse copiée")
    co.add_argument("sujet", help="sujet d'origine, sert de repli pour le nom du projet")
    co.add_argument("--duree", type=int, default=DUREE_CIBLE_S, metavar="S")
    co.add_argument("--fichier", help="lire la réponse dans un fichier au lieu du presse-papiers")
    co.set_defaults(func=cmd_coller)

    pl = sub.add_parser("plans", help="exporte les prompts visuels")
    pl.add_argument("slug"); pl.set_defaults(func=cmd_plans)

    v = sub.add_parser("voix", help="enregistre ou importe la voix off")
    v.add_argument("slug"); v.add_argument("--beat")
    v.add_argument("--micro", default="1", help="index du micro (voir --micros)")
    v.add_argument("--micros", action="store_true", help="liste les micros")
    v.add_argument("--importer", help="fichier audio existant pour ce beat")
    v.add_argument("--chanson", metavar="FICHIER",
                   help="chant d'un seul tenant pour toute la vidéo : il est "
                        "découpé par beat, sans rognage des silences")
    v.set_defaults(func=cmd_voix)

    ap = sub.add_parser("apercu", help="voix de synthèse (neuronale par défaut)")
    ap.add_argument("slug")
    ap.add_argument("--moteur", default=MOTEUR_VOIX, choices=["edge", "say"],
                    help="edge = voix neuronale sans clé ; say = voix système hors ligne")
    ap.add_argument("--voix", help="nom de voix, ex. fr-FR-DeniseNeural ou Thomas")
    # argparse interprète les %% de l'aide : la valeur par défaut doit être échappée.
    ap.add_argument("--vitesse", default=VITESSE_EDGE, metavar="N%",
                    help="débit de la voix, par ex. -8%% (plus lent) ou +6%% (plus rapide) ; "
                         "défaut " + VITESSE_EDGE.replace("%", "%%"))
    ap.set_defaults(func=cmd_apercu)

    m = sub.add_parser("monter", help="montage final")
    m.add_argument("slug")
    m.add_argument("--cadre", choices=list(CADRES), default=None,
                   help="remonter dans un autre format d'image, sans toucher au script")
    m.set_defaults(func=cmd_monter)

    e = sub.add_parser("etat", help="état d'un projet")
    e.add_argument("slug"); e.set_defaults(func=cmd_etat)

    ch = sub.add_parser("chanter", help="voix chantée du script, via ACE-Step en local")
    ch.add_argument("slug")
    ch.add_argument("--duree", type=int, metavar="S",
                    help="durée du morceau ; par défaut celle visée par le script")
    ch.add_argument("--sans-installer", dest="sans_installer", action="store_true",
                    help="produire le fichier sans l'installer comme voix du projet")
    ch.set_defaults(func=cmd_chanter)

    st = sub.add_parser("studio", help="le studio est-il utilisable maintenant ?")
    st.add_argument("--site", default=None, help="vibes, flow… (tous par défaut)")
    st.set_defaults(func=cmd_studio)

    mu = sub.add_parser("musique", help="ambiances musicales : état et installation")
    mu.add_argument("--poser", metavar="FICHIER",
                    help="piste téléchargée à installer")
    mu.add_argument("--pour", metavar="AMBIANCE",
                    help="ambiance visée, ex. calme-berceuse")
    mu.add_argument("--credit", metavar="TEXTE",
                    help="mention exigée par la licence (CC BY) ; elle ressortira "
                         "dans la fiche de publication de chaque vidéo")
    mu.set_defaults(func=cmd_musique)

    w = sub.add_parser("web", help="interface web locale")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--sans-rechargement", dest="sans_rechargement", action="store_true",
                   help="ne pas redémarrer automatiquement quand le code change")
    w.set_defaults(func=cmd_web)

    sub.add_parser("formats", help="liste les formats de chaîne").set_defaults(func=cmd_formats)

    sub.add_parser("profils", help="liste les profils Chrome de la machine") \
        .set_defaults(func=cmd_profils)

    sub.add_parser("liste", help="liste les projets").set_defaults(func=cmd_liste)

    # Le moteur d'écriture s'ajoute partout où un modèle se choisit : les deux
    # CLI rendent le même service, le drapeau dit lequel reçoit le prompt.
    for sp in sub.choices.values():
        if sp.get_default("modele") is not None:
            sp.add_argument("--cli", choices=sorted(script_gen.MOTEURS),
                            help="moteur d'écriture : agy (Antigravity) ou claude "
                                 "(CLI Claude) — remplace le modèle par celui du "
                                 "moteur si besoin")

    a = p.parse_args()
    if getattr(a, "cli", None):
        a.modele = script_gen.imposer_moteur(a.modele, a.cli)
    try:
        a.func(a)
    except Echec as err:
        print(f"\n✖ {err}\n", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n  interrompu", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
