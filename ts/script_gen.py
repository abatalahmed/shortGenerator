"""Écriture du script : sujet -> JSON structuré (hook, corps, chute, CTA).

Le prompt part dans le CLI `agy` en mode non interactif (`agy -p`), pas
dans l'API : pas de clé à gérer, c'est le CLI installé sur la machine
qui travaille. Sans schéma imposé côté serveur, le JSON est extrait puis validé
ici — un modèle qui bavarde autour de sa réponse ne casse pas le pipeline.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from datetime import date

from .config import (DELAI_CLI, DUREE_CIBLE_S, DUREE_MAX_BEAT_S, EFFORT_CLI,
                     MODELE_CLI, MODELE_CLI_CLAUDE, MOTS_PAR_SECONDE,
                     SEUIL_RELANCES_S)
from . import formats
from .utils import Echec, ecrire_script, info, slugifier

ROLES = ("hook", "corps", "chute", "cta")
ANGLES = ("le-sais-tu", "mythe-ou-realite", "pourquoi", "jamais-explique", "anecdote")

ROLES = ("hook", "retention", "relance", "reveal", "cta", "corps", "chute")

STRUCTURE_DEFAUT = """La vidéo suit une structure en quatre temps, et tu la respectes strictement :

1. HOOK — rôle `hook`, un seul beat, **3 secondes maximum**, 8 à 12 mots.

   Le spectateur décide de rester en moins d'une seconde : la surprise doit
   tenir dans les TROIS PREMIERS MOTS. « Ton téléphone te ment » accroche,
   « Il faut savoir que ton téléphone te ment » ne accroche plus.

   Quatre formes qui marchent, choisis celle que le sujet permet :
   - la négation d'une croyance : « Ton miroir n'inverse pas ta gauche. »
   - le chiffre qui déstabilise : « Ta banane émet des radiations. »
   - le défi : « Essaie de plier cette feuille huit fois. »
   - l'aveu de l'expert : « On t'a menti sur le QWERTY, et je vais te dire pourquoi. »

   Interdits, sans exception : toute salutation, « Aujourd'hui », « Dans cette
   vidéo », « Voici pourquoi », « Savais-tu que » employé seul sans affirmation
   derrière, et toute question dont la réponse est évidente.

   Le hook AFFIRME et ne livre pas. Il crée un écart entre ce que le spectateur
   croit et ce qu'il vient d'entendre — c'est cet écart qui le retient, pas la
   promesse d'une explication.

   Son `texte_ecran` fait 3 à 5 mots, se lit en une seconde, et dit autre chose
   que le texte prononcé : ensemble ils frappent deux fois.

2. RÉTENTION — rôles `retention` et `relance`, **au moins 12 secondes au total**.
   C'est le corps : tu y installes le problème, tu donnes les faits, et tu
   rouvres une boucle avant chaque baisse d'attention. La révélation n'arrive
   toujours pas.
3. REVEAL — rôle `reveal`, un seul beat. C'est la réponse promise par le hook,
   livrée d'un coup. Sans elle, la vidéo n'a pas tenu sa promesse.
4. CTA — rôle `cta`, un seul beat, deux phrases maximum.

   Première phrase : une question que SEULE cette vidéo peut provoquer. Pas
   « qu'en penses-tu ? » mais « ton wifi meurt dans quelle pièce ? ». Elle
   appelle une réponse personnelle, un désaccord, ou un chiffre — trois choses
   qu'on tape sans réfléchir. Le commentaire vaut plus que le like : il relance
   la vidéo.

   Deuxième phrase, facultative : une raison de s'abonner, liée au contenu.
   « J'en démonte un par semaine » vaut mieux que « abonne-toi ». On ne
   réclame pas, on donne une raison.

   Une seule action demandée. Empiler like, commentaire et abonnement n'en
   obtient aucun.

   Interdits : « n'oublie pas de », « si ça t'a plu », « pense à », « lâche un
   like », et toute formule qui pourrait clore n'importe quelle autre vidéo."""

SOCLE = """Tu écris des scripts de vidéos TikTok en français pour une chaîne de \
{domaine}.

{ecriture}

Contraintes non négociables :
- Le bloc `seo` vise la recherche, pas l'algorithme de recommandation : le \
mot-clé principal est ce qu'un humain tape vraiment, pas un mot savant.
- Contenu evergreen : jamais d'actualité, jamais de politique, jamais de santé ou \
de finance personnelle. Un fait vrai, vérifiable, daté si nécessaire.
{structure}

Le champ `texte` est ce qui est prononcé, mot pour mot, sans didascalie.
Le champ `texte_ecran` est un rappel de 2 à 5 mots affiché à l'écran, en \
majuscules, différent du texte prononcé.

Le tableau `beats` contient autant de beats de corps que la durée l'exige, mais \
un seul hook et un seul cta — et le cta est TOUJOURS le dernier beat du tableau. \
Les autres rôles suivent la structure ci-dessus. Le champ `locuteur` porte la clé \
du personnage qui prononce la réplique ; il est omis si la chaîne n'a pas de \
personnages.

Chaque `id` de beat est un identifiant simple : hook, b1, b2, r1, reveal, cta. \
Jamais de souligné en tête, jamais de champ d'explication glissé parmi les beats.

{bilingue}
Tu réponds UNIQUEMENT par un objet JSON valide. Pas de ```, pas de phrase avant \
ou après, pas de commentaire dans le JSON."""

BILINGUE = """
La chaîne est bilingue : le spectateur lit le français et l'anglais en même temps.
- Chaque beat porte un champ `texte_en` : la traduction anglaise de sa réplique, \
même sens, même longueur à peu près. Une traduction deux fois plus longue ne tient \
pas sous la ligne française.
- L'anglais est naturel, pas du mot-à-mot : c'est ce qu'un anglophone dirait dans \
la même situation.
- Le script porte aussi un `titre_en`, traduction courte du titre.
- Ce qui ne se traduit pas — un jeu de mots, une sonorité — est EXPLIQUÉ en une \
poignée de mots dans `texte_en`, entre parenthèses, plutôt que traduit de travers."""

FORMAT_COURT = """
Durée cible : {duree} secondes lues à voix haute, soit environ {mots} mots au \
total, répartis sur {beats} beats."""

FORMAT_LONG = """
Durée cible : {duree} secondes lues à voix haute, soit environ {mots} mots au \
total, répartis sur {beats} beats environ.

C'est un format long : la rétention ne tient pas toute seule. Tu la construis.
- Toutes les 12 à 15 secondes, un beat de rôle `relance` : une question, un \
retournement, un "et ce n'est pas le plus étrange", qui rouvre une boucle juste \
avant que l'attention retombe. Compte-en {relances} au minimum.
- Chaque relance annonce quelque chose que la suite doit livrer réellement. Une \
promesse non tenue au milieu d'une vidéo longue, c'est un abandon.
- Progression par paliers : le fait le plus contre-intuitif ne vient pas en \
premier, il vient après une relance, quand le spectateur est déjà engagé.
- La chute doit refermer la boucle ouverte par le hook, pas juste conclure."""


def _debit(format_: dict | None) -> float:
    """Mots par seconde attendus pour cette chaîne.

    Un vers chanté se tient bien plus longtemps qu'une phrase expliquée : au
    débit de la vulgarisation, une chanson de six vers passerait pour deux fois
    trop courte et le script serait rallongé à tort.
    """
    return float((format_ or {}).get("mots_par_seconde") or MOTS_PAR_SECONDE)


def systeme(duree: int = DUREE_CIBLE_S, format_: dict | None = None) -> str:
    """Prompt système, ajusté à la durée visée et au format de la chaîne.

    La structure n'est pas la même d'une chaîne à l'autre : une comptine n'a pas
    de « reveal », une histoire du soir finit apaisée et non sur une révélation.
    Un format qui déclare sa propre `structure` remplace donc celle par défaut.
    """
    f = format_ or formats.charger()
    mots = int(duree * _debit(f))
    beats = max(4, round(duree / 5.5))
    socle = SOCLE.format(max_beat=DUREE_MAX_BEAT_S,
                         domaine=f.get("domaine", "culture générale"),
                         ecriture=f.get("ecriture", ""),
                         structure=f.get("structure") or STRUCTURE_DEFAUT,
                         bilingue=BILINGUE if f.get("bilingue") else "")
    if duree > SEUIL_RELANCES_S:
        forme = FORMAT_LONG.format(duree=duree, mots=mots, beats=beats,
                                   relances=max(2, duree // 15))
    else:
        forme = FORMAT_COURT.format(duree=duree, mots=mots, beats=beats)
    return socle + "\n" + forme


SYSTEME = systeme()

GABARIT = """{
  "titre": "titre interne court",{titre_en}
  "angle": "un de : le-sais-tu | mythe-ou-realite | pourquoi | jamais-explique | anecdote",
  "accroche_ecran": "3 à 6 mots en majuscules, affichés en haut pendant le hook",
  "beats": [
    {"id": "hook",   "role": "hook",      "locuteur": "...", "texte": "3 s max", "texte_ecran": "..."{en}, "visuel": "..."},
    {"id": "b1",     "role": "retention", "locuteur": "...", "texte": "...", "texte_ecran": "..."{en}, "visuel": "..."},
    {"id": "r1",     "role": "relance",   "locuteur": "...", "texte": "...", "texte_ecran": "..."{en}, "visuel": "..."},
    {"id": "b2",     "role": "retention", "locuteur": "...", "texte": "...", "texte_ecran": "..."{en}, "visuel": "..."},
    {"id": "reveal", "role": "reveal",    "locuteur": "...", "texte": "...", "texte_ecran": "..."{en}, "visuel": "..."},
    {"id": "cta",    "role": "cta",       "locuteur": "...", "texte": "...", "texte_ecran": "..."{en}, "visuel": "..."}
  ],
  "_note_structure": "les rôles et leur nombre suivent la structure imposée plus haut",
  "legende": "légende de publication, 1 à 2 phrases",
  "hashtags": ["#...", "#...", "#..."],
  "seo": {
    "titre_publication": "titre court et cliquable, moins de 60 caractères, contient le mot-clé principal",
    "mot_cle_principal": "l'expression que les gens tapent réellement dans la recherche",
    "requetes": ["3 à 6 recherches plausibles auxquelles cette vidéo répond, en langage naturel"],
    "description": "2 à 3 phrases pour YouTube Shorts ou une description longue, avec le mot-clé principal dans la première",
    "texte_couverture": "3 à 5 mots en majuscules pour la vignette"
  },
  "a_verifier": ["affirmation factuelle à contrôler avant publication"]
}"""


def gabarit(format_: dict | None = None) -> str:
    """Le gabarit JSON attendu, avec les champs anglais si la chaîne est bilingue.

    Substitution littérale et non `.format()` : le gabarit est du JSON, ses
    accolades sont du contenu.
    """
    bilingue = bool((format_ or {}).get("bilingue"))
    return (GABARIT
            .replace("{en}", ', "texte_en": "traduction anglaise"' if bilingue else "")
            .replace("{titre_en}",
                     '\n  "titre_en": "titre traduit en anglais, court",' if bilingue else ""))


# ── Appel du CLI ─────────────────────────────────────────────────────────────

def _trouver_agy() -> str:
    """Localise l'exécutable agy dans le PATH ou dans les répertoires standards."""
    binaire = shutil.which("agy")
    if binaire:
        return binaire
    candidats = [
        Path.home() / ".local" / "bin" / "agy",
        Path.home() / ".gemini" / "antigravity-cli" / "bin" / "agy",
        Path("/usr/local/bin/agy"),
        Path("/opt/homebrew/bin/agy"),
    ]
    for c in candidats:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return ""


ALIASES_MODELES = {
    "opus": "claude-opus-4-6-thinking",
    "sonnet": "claude-sonnet-4-6",
    "flash": "gemini-3.8-flash-medium",
    "flash-high": "gemini-3.8-flash-high",
    "flash-medium": "gemini-3.8-flash-medium",
    "flash-low": "gemini-3.8-flash-low",
    "pro": "gemini-3.1-pro-high",
}


def normaliser_modele(modele: str) -> str:
    """Traduit les alias de modèles ou raccourcis vers un modèle agy."""
    m = (modele or "").strip().lower()
    return ALIASES_MODELES.get(m, modele)


def _appeler_agy(prompt: str, modele: str = MODELE_CLI,
                 effort: str = EFFORT_CLI, systeme_: str | None = None) -> str:
    binaire = _trouver_agy()
    if not binaire:
        raise Echec(
            "Le CLI `agy` (Antigravity) est introuvable dans le PATH (ni dans ~/.local/bin/agy).\n"
            "    Installe-le, ou écris le script à la main :\n"
            "    python tok.py nouveau \"<sujet>\" --vide"
        )
    prompt_final = prompt
    sys_txt = (systeme_ or SYSTEME).strip()
    if sys_txt:
        prompt_final = f"{sys_txt}\n\n---\n\n{prompt}"

    modele_cible = normaliser_modele(modele)
    commande = [
        binaire, "-p", prompt_final,
        "--output-format", "json",
        "--disable-slash-commands",
    ]
    if modele_cible:
        commande.extend(["--model", modele_cible])
    # --effort n'est pas supporté par les modèles claude dans agy. Et les
    # modèles gemini portent déjà leur niveau dans leur nom
    # (gemini-3.8-flash-high) : y ajouter --effort est refusé net par le CLI.
    NIVEAUX = ("-low", "-medium", "-high", "-xhigh", "-max")
    if (effort and not modele_cible.startswith("claude-")
            and not modele_cible.lower().endswith(NIVEAUX)):
        commande.extend(["--effort", effort])

    info(f"agy -p … (modèle {modele_cible})")
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=DELAI_CLI)
    except subprocess.TimeoutExpired:
        raise Echec(f"Le CLI `agy` n'a pas répondu en {DELAI_CLI}s.") from None
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()
        raise Echec("Le CLI `agy` a échoué :\n    " + "\n    ".join(detail[-4:]))

    try:
        enveloppe = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise Echec(f"Réponse illisible du CLI `agy` :\n{r.stdout[:400]}") from None
    if enveloppe.get("status") != "SUCCESS":
        erreur = enveloppe.get("error") or enveloppe.get("response") or "Erreur inconnue"
        raise Echec(f"Le CLI `agy` a renvoyé une erreur : {erreur[:400]}")
    _resumer_cout(enveloppe)
    return enveloppe.get("response", "")


# ── Le second moteur : le CLI Claude d'Anthropic ─────────────────────────────

# Les noms de modèles d'Antigravity ne veulent rien dire pour le CLI Claude :
# « claude-sonnet-4-6 » est un modèle servi PAR Antigravity. On les ramène donc
# aux alias que le CLI Claude comprend.
EQUIVALENTS_CLAUDE = {
    "claude-opus-4-6-thinking": "opus",
    "claude-opus-4-6": "opus",
    "claude-sonnet-4-6": "sonnet",
    "opus": "opus",
    "sonnet": "sonnet",
    "haiku": "haiku",
}


def _modele_claude(modele: str) -> str:
    """Le modèle à passer à `claude --model`."""
    m = (modele or "").strip()
    if not m:
        return MODELE_CLI_CLAUDE
    return EQUIVALENTS_CLAUDE.get(m.lower(), m)


def _appeler_claude(prompt: str, modele: str = MODELE_CLI_CLAUDE,
                    effort: str = EFFORT_CLI, systeme_: str | None = None) -> str:
    """Même contrat que `_appeler_agy`, sur le CLI Claude.

    Ni MCP ni outils : c'est de la rédaction. Et pas de trace dans l'historique
    du CLI — un script raté n'a pas à polluer tes sessions.
    """
    if not shutil.which("claude"):
        raise Echec(
            "Le CLI `claude` est introuvable dans le PATH.\n"
            "    Installe-le, choisis un modèle Antigravity, ou écris le script "
            "à la main :\n"
            "    python tok.py nouveau \"<sujet>\" --vide"
        )
    modele_cible = _modele_claude(modele)
    commande = [
        "claude", "-p", prompt,
        "--system-prompt", systeme_ or SYSTEME,
        "--output-format", "json",
        "--model", modele_cible,
        "--no-session-persistence",
        "--strict-mcp-config",
        "--mcp-config", '{"mcpServers":{}}',
        "--disallowedTools", "Bash Edit Write Read Glob Grep WebSearch WebFetch Task",
    ]
    if effort:
        commande.extend(["--effort", effort])

    info(f"claude -p … (modèle {modele_cible})")
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=DELAI_CLI)
    except subprocess.TimeoutExpired:
        raise Echec(f"Le CLI `claude` n'a pas répondu en {DELAI_CLI}s.") from None
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()
        raise Echec("Le CLI `claude` a échoué :\n    " + "\n    ".join(detail[-4:]))

    try:
        enveloppe = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise Echec(f"Réponse illisible du CLI `claude` :\n{r.stdout[:400]}") from None
    if enveloppe.get("is_error"):
        raise Echec("Le CLI `claude` a renvoyé une erreur : "
                    f"{str(enveloppe.get('result', ''))[:400]}")
    _resumer_cout_claude(enveloppe)
    return enveloppe.get("result", "")


def _resumer_cout_claude(enveloppe: dict) -> None:
    """Le coût affiché par le CLI Claude est un équivalent API, pas une facture."""
    u = enveloppe.get("usage") or {}
    cout = enveloppe.get("total_cost_usd")
    lu = u.get("cache_read_input_tokens", 0)
    ecrit = u.get("cache_creation_input_tokens", 0)
    sortie = u.get("output_tokens", 0)
    if cout is None:
        return
    detail = f"contexte {ecrit} mis en cache + {lu} relus · sortie {sortie}"
    facture = ("facturé" if os.environ.get("ANTHROPIC_API_KEY") else
               "équivalent API, décompté de l'abonnement — rien n'est facturé")
    info(f"claude : {cout:.3f} $ ({facture}) — {detail}")


# ── Choix du moteur ──────────────────────────────────────────────────────────

MOTEURS = {"agy": "Antigravity (agy)", "claude": "CLI Claude"}


def decouper_moteur(modele: str | None = None) -> tuple[str, str]:
    """(moteur, modèle) à partir du nom de modèle demandé.

    Le moteur n'est pas un réglage à part : il se lit dans le nom du modèle.
    « claude:opus » part dans le CLI Claude, « agy:pro » dans Antigravity, et un
    nom nu suit MOTEUR_CLI. Un modèle gemini reste chez Antigravity quoi qu'il
    arrive — le CLI Claude ne sait pas le servir.
    """
    m = (modele or "").strip()
    if ":" in m:
        tete, reste = m.split(":", 1)
        if tete.strip().lower() in MOTEURS:
            moteur = tete.strip().lower()
            reste = reste.strip()
            defaut = MODELE_CLI_CLAUDE if moteur == "claude" else MODELE_CLI
            return moteur, reste or defaut
    if m.lower().startswith("gemini"):
        return "agy", m
    from . import reglages
    moteur = reglages.moteur()
    if moteur not in MOTEURS:
        moteur = "agy"
    return moteur, m or (MODELE_CLI_CLAUDE if moteur == "claude" else MODELE_CLI)


def imposer_moteur(modele: str, moteur: str) -> str:
    """Réécrit un nom de modèle pour qu'il passe par le moteur demandé.

    Sert au drapeau `--cli` : on garde le modèle voulu quand il a un sens pour
    ce moteur, et on retombe sur son défaut sinon — un modèle gemini n'existe
    pas côté CLI Claude.
    """
    voulu = (moteur or "").strip().lower()
    if voulu not in MOTEURS:
        raise Echec(f"Moteur inconnu : {moteur}. "
                    f"Disponibles : {', '.join(sorted(MOTEURS))}")
    _, nu = decouper_moteur(modele)
    if voulu == "claude":
        nu = MODELE_CLI_CLAUDE if nu.lower().startswith("gemini") else _modele_claude(nu)
    return f"{voulu}:{nu}"


def _appeler_cli(prompt: str, modele: str = "",
                 effort: str = EFFORT_CLI, systeme_: str | None = None) -> str:
    """Envoie le prompt au moteur que désigne le nom du modèle."""
    moteur, modele_ = decouper_moteur(modele)
    if moteur == "claude":
        return _appeler_claude(prompt, modele_, effort, systeme_)
    return _appeler_agy(prompt, modele_, effort, systeme_)


def _resumer_cout(enveloppe: dict) -> None:
    """Affiche les statistiques d'utilisation du CLI agy (jetons et durée)."""
    u = enveloppe.get("usage") or {}
    entree = u.get("input_tokens", 0)
    sortie = u.get("output_tokens", 0)
    pensee = u.get("thinking_tokens", 0)
    cache = u.get("cache_read_tokens", 0)
    duree = enveloppe.get("duration_seconds")

    details = []
    if entree:
        details.append(f"{entree} entrée")
    if cache:
        details.append(f"{cache} cache")
    if sortie:
        details.append(f"{sortie} sortie")
    if pensee:
        details.append(f"dont {pensee} raisonnement")

    msg = " · ".join(details)
    if duree is not None:
        msg = f"{duree:.1f}s — {msg}" if msg else f"{duree:.1f}s"
    if msg:
        info(f"agy : {msg}")


# ── Extraction et validation ─────────────────────────────────────────────────

def _extraire_json(texte: str) -> dict:
    """Récupère l'objet JSON même si le modèle l'entoure de texte ou de ```."""
    texte = texte.strip()
    if not texte:
        # Vu sur les prompts longs : le modèle consomme tout son budget de
        # sortie en raisonnement et ne rend rien. Ce n'est pas un JSON cassé,
        # c'est une réponse vide — et le message doit le dire.
        raise Echec(
            "Le modèle n'a rien renvoyé. Il a probablement épuisé son budget de "
            "sortie en raisonnement.\n"
            "    Réessaie, baisse --effort, ou change de modèle :\n"
            "    python tok.py nouveau \"<sujet>\" --effort low\n"
            "    python tok.py nouveau \"<sujet>\" --cli claude"
        )
    if texte.startswith("```"):
        texte = texte.split("```")[1] if "```" in texte[3:] else texte[3:]
        texte = texte[4:] if texte.lower().startswith("json") else texte
    try:
        return json.loads(texte)
    except json.JSONDecodeError:
        pass
    debut = texte.find("{")
    if debut == -1:
        raise Echec(f"Aucun JSON dans la réponse :\n{texte[:400]}")
    profondeur, dans_chaine, echappe = 0, False, False
    for i, c in enumerate(texte[debut:], debut):
        if dans_chaine:
            if echappe:
                echappe = False
            elif c == "\\":
                echappe = True
            elif c == '"':
                dans_chaine = False
            continue
        if c == '"':
            dans_chaine = True
        elif c == "{":
            profondeur += 1
        elif c == "}":
            profondeur -= 1
            if profondeur == 0:
                try:
                    return json.loads(texte[debut:i + 1])
                except json.JSONDecodeError as e:
                    raise Echec(f"JSON mal formé : {e}") from None
    raise Echec(f"JSON incomplet dans la réponse :\n{texte[:400]}")


def _secondes(texte: str, format_: dict | None = None) -> float:
    return len(texte.split()) / _debit(format_)


OUVERTURES_FAIBLES = ("salut", "bonjour", "aujourd'hui", "dans cette vidéo",
                      "voici pourquoi", "je vais vous", "on va voir",
                      "vous êtes-vous déjà demandé", "attention les amis")
CTA_FAIBLES = ("n'oublie pas", "si ça t'a plu", "pense à", "lâche un like",
               "qu'en penses-tu", "dis-moi ce que tu en penses", "abonne-toi pour plus")


def _reglages_verif(format_: dict | None) -> dict:
    """Les seuils de contrôle, que le format peut desserrer.

    Une comptine n'a pas de révélation, une blague n'a pas douze secondes de
    rétention : appliquer partout les seuils d'une vidéo de vulgarisation ne
    produirait que du bruit dans le journal.
    """
    defauts = {"hook_max_mots": 13, "hook_max_s": 3.6, "retention_min_s": 12,
               "reveal_obligatoire": True, "cta_question_obligatoire": True}
    return {**defauts, **((format_ or {}).get("verifications") or {})}


def _verifier_accroche(beats: list[dict], format_: dict | None = None) -> None:
    """Le hook et le CTA sont les deux bouts qui décident de tout."""
    from .utils import avertir

    seuils = _reglages_verif(format_)
    hook = beats[0]
    texte = hook.get("texte", "").strip()
    minuscule = texte.lower()
    mots = texte.split()
    if len(mots) > seuils["hook_max_mots"]:
        avertir(f"Hook de {len(mots)} mots : au-delà de "
                f"{seuils['hook_max_mots'] - 1}, l'accroche arrive trop tard.")
    for ouverture in OUVERTURES_FAIBLES:
        if minuscule.startswith(ouverture):
            avertir(f"Hook : ouverture faible (« {ouverture}… »)")
            break
    ecran = hook.get("texte_ecran", "").strip()
    if len(ecran.split()) > 6:
        avertir(f"Texte à l'écran du hook : {len(ecran.split())} mots, il faut le lire en une seconde.")

    cta = next((b for b in beats if b.get("role") == "cta"), None)
    if not cta:
        return
    texte_cta = cta.get("texte", "").lower()
    for faible in CTA_FAIBLES:
        if faible in texte_cta:
            avertir(f"CTA : formule passe-partout (« {faible}… »)")
            break
    if seuils["cta_question_obligatoire"] and "?" not in cta.get("texte", ""):
        avertir("CTA : aucune question — un commentaire se déclenche par une question précise.")
    actions = sum(m in texte_cta for m in ("commentaire", "abonne", "like", "partage"))
    if actions > 1:
        avertir(f"CTA : {actions} actions demandées — n'en garde qu'une.")


def _verifier_structure(beats: list[dict], duree: int,
                        format_: dict | None = None) -> None:
    """Hook court, corps assez long, un reveal, un CTA — dans cet ordre."""
    from .utils import avertir

    seuils = _reglages_verif(format_)
    hook = _secondes(beats[0]["texte"], format_)
    if hook > seuils["hook_max_s"]:
        avertir(f"Hook de {hook:.1f}s : au-delà de "
                f"{seuils['hook_max_s']:.0f} s, l'accroche passe mal.")
    minimum = seuils["retention_min_s"]
    retention = sum(_secondes(b["texte"], format_) for b in beats
                    if b["role"] in ("retention", "relance", "corps"))
    if minimum and retention < minimum and duree >= 25:
        avertir(f"Corps de {retention:.0f}s seulement : il en faut {minimum:.0f} au minimum.")
    if beats[-1]["role"] != "cta":
        avertir(f"Le dernier beat est « {beats[-1]['role']} » : le CTA doit fermer la vidéo.")
    attendus = [("cta", "CTA")]
    if seuils["reveal_obligatoire"]:
        attendus.insert(0, ("reveal", "reveal"))
    for role, nom in attendus:
        combien = sum(1 for b in beats if b["role"] == role)
        if combien == 0 and role == "reveal" and any(b["role"] == "chute" for b in beats):
            continue          # ancien script : `chute` tenait ce rôle
        if combien != 1:
            avertir(f"{combien} beat(s) « {nom} » — il en faut exactement un.")


MARQUEURS_INDIRECTS = ("répond le", "demande l", "dit le", "dit l'", "explique le",
                       "s'exclame", "ajoute le", "reprend le", "lance l", "conclut le")


def _verifier_dialogue(beats: list[dict], format_: dict) -> None:
    """Un locuteur par réplique, et rien qui raconte au lieu de faire parler."""
    from .utils import avertir

    cles = {p["cle"] for p in (format_.get("personnages") or []) if p.get("cle")}
    if not cles:
        return
    for beat in beats:
        if beat.get("locuteur") not in cles:
            avertir(f"{beat['id']} : locuteur « {beat.get('locuteur')} » inconnu — "
                    f"attendu {', '.join(sorted(cles))}")
        minuscule = beat.get("texte", "").lower()
        for marque in MARQUEURS_INDIRECTS:
            if marque in minuscule:
                avertir(f"{beat['id']} : discours indirect détecté (« {marque}… ») — "
                        "une réplique ne se raconte pas")
                break


def _seo(script: dict) -> dict:
    """Bloc SEO complété : le modèle peut l'oublier, le projet ne doit pas."""
    brut = script.get("seo")
    seo: dict = brut if isinstance(brut, dict) else {}
    titre = script.get("titre", "")
    seo.setdefault("titre_publication", titre[:60])
    seo.setdefault("mot_cle_principal", titre.lower())
    seo.setdefault("requetes", [])
    seo.setdefault("description", script.get("legende", ""))
    seo.setdefault("texte_couverture", script.get("accroche_ecran", ""))
    seo["requetes"] = [r for r in seo["requetes"] if isinstance(r, str)][:6]
    return seo


def _appliquer_gabarits(script: dict, format_: dict | None) -> None:
    """Titre, description et hashtags de publication, selon les gabarits de la chaîne.

    Une chaîne se reconnaît autant à la forme de ses titres qu'à ses images. Le
    modèle écrit le fond ; la forme, elle, est décidée une fois pour toutes ici,
    sinon elle dérive d'une vidéo à l'autre.
    """
    f = format_ or {}
    if not f:
        return
    seo = script.setdefault("seo", {})

    imposes = [h if h.startswith("#") else f"#{h}" for h in f.get("hashtags") or []]
    if imposes:
        # Ceux de la chaîne d'abord : ce sont eux qui font la série.
        proposes = [h for h in script.get("hashtags") or [] if h not in imposes]
        script["hashtags"] = (imposes + proposes)[:5]

    gab_titre = f.get("titre_gabarit")
    if gab_titre:
        titre_fr = script.get("titre", "")
        seo["titre_publication"] = gab_titre.format(
            emoji=f.get("emoji", ""),
            titre_fr=titre_fr,
            titre_en=script.get("titre_en") or titre_fr,
        ).strip()

    etiquette = f.get("etiquette_ia", "")
    gab_desc = f.get("description_gabarit")
    if gab_desc:
        cta = next((b for b in reversed(script.get("beats") or [])
                    if b.get("role") == "cta"), None)
        seo["description"] = gab_desc.format(
            legende=script.get("legende", ""),
            cta=(cta or {}).get("texte", ""),
            etiquette=etiquette,
        ).strip()
    elif etiquette and etiquette not in seo.get("description", ""):
        seo["description"] = (seo.get("description", "") + "\n" + etiquette).strip()

    if etiquette and etiquette not in script.get("legende", ""):
        script["legende"] = (script.get("legende", "") + " " + etiquette).strip()


def _valider(script: dict, duree: int = DUREE_CIBLE_S,
             format_: dict | None = None) -> dict:
    """Le CLI n'impose aucun schéma : le contrat se vérifie ici."""
    manques = [c for c in ("titre", "beats", "legende") if not script.get(c)]
    if manques:
        raise Echec(f"Champs absents du script : {', '.join(manques)}")
    beats = script["beats"]
    if not isinstance(beats, list) or not 3 <= len(beats) <= 30:
        raise Echec(f"Nombre de beats inattendu : {len(beats) if isinstance(beats, list) else '?'}")

    # Un id souligné n'est pas une réplique : c'est une note du modèle qui a
    # fui dans le tableau. On l'écarte avant toute autre vérification.
    parasites = [b["id"] for b in beats if str(b.get("id", "")).startswith("_")]
    if parasites:
        from .utils import avertir
        avertir(f"beats écartés (ce ne sont pas des répliques) : {', '.join(parasites)}")
        beats = [b for b in beats if not str(b.get("id", "")).startswith("_")]
        script["beats"] = beats

    vus = set()
    for i, beat in enumerate(beats):
        for champ in ("id", "role", "texte"):
            if not beat.get(champ):
                raise Echec(f"Beat {i + 1} : champ `{champ}` manquant.")
        if beat["role"] not in ROLES:
            raise Echec(f"Beat {beat['id']} : rôle inconnu « {beat['role']} ».")
        if beat["id"] in vus:
            raise Echec(f"Deux beats portent l'id « {beat['id']} ».")
        vus.add(beat["id"])
        beat.setdefault("texte_ecran", "")
        beat.setdefault("visuel", "")
        beat.setdefault("locuteur", "")
        beat.setdefault("texte_en", "")

    if beats[0]["role"] != "hook":
        raise Echec("Le premier beat doit être le hook.")
    _verifier_structure(beats, duree, format_)
    _verifier_accroche(beats, format_)
    if format_:
        _verifier_dialogue(beats, format_)
    script.setdefault("accroche_ecran", "")
    script.setdefault("a_verifier", [])
    script["hashtags"] = [h if h.startswith("#") else f"#{h}"
                          for h in script.get("hashtags") or []][:5]
    script["seo"] = _seo(script)
    _appliquer_gabarits(script, format_)
    # Une reprise se publie sous la responsabilité de celui qui publie : le
    # statut « traditionnel » est une affirmation du modèle, pas une preuve.
    source = script.get("chanson_source")
    if isinstance(source, dict) and source.get("statut") == "traditionnelle":
        verif = (f"« {source.get('titre', '?')} » est bien dans le domaine public "
                 f"(paroles ET mélodie traditionnelles ; {source.get('origine', 'origine à préciser')})")
        if verif not in script["a_verifier"]:
            script["a_verifier"].insert(0, verif)
        info(f"reprise d'une chanson traditionnelle : {source.get('titre')}")
    elif isinstance(source, dict) and source.get("statut") == "protegee":
        from .utils import avertir
        avertir(f"« {source.get('titre')} » est protégée : chanson originale écrite à la place")
    if (format_ or {}).get("chantable") and not script.get("style_musical"):
        from .utils import avertir
        avertir("Pas de `style_musical` propre à cette chanson : ACE-Step utilisera le style "
                 "générique du format, qui suppose une berceuse lente.")
    if (format_ or {}).get("bilingue"):
        sans_en = [b["id"] for b in beats if not b.get("texte_en")]
        if sans_en:
            from .utils import avertir
            avertir(f"Pas de traduction anglaise pour : {', '.join(sans_en)} — "
                    "les sous-titres bilingues seront incomplets.")
    if script.get("angle") not in ANGLES:
        script["angle"] = "le-sais-tu"

    mots = sum(len(b["texte"].split()) for b in beats)
    estimee = mots / _debit(format_)
    relances = sum(1 for b in beats if b["role"] == "relance")
    detail = f"{len(beats)} beats"
    if relances:
        detail += f" dont {relances} relances"
    info(f"{detail} · {mots} mots (~{estimee:.0f}s à l'oral, visé {duree}s)")
    if script["seo"].get("mot_cle_principal"):
        info(f"mot-clé : {script['seo']['mot_cle_principal']}")
    if estimee < duree * 0.7 or estimee > duree * 1.3:
        from .utils import avertir
        avertir(f"Le script s'écarte de la durée visée ({estimee:.0f}s au lieu de {duree}s).")
    script["duree_cible_s"] = duree
    return script


def demander_json(systeme: str, demande: str, modele: str = "",
                  effort: str = EFFORT_CLI) -> dict:
    """Appel CLI générique renvoyant un objet JSON — mutualisé par les étapes."""
    return _extraire_json(_appeler_cli(demande, modele, effort, systeme))


# ── Mode manuel : le prompt se colle dans une invite `agy` ou LLM ────────────

# Une seule action demandée : le socle l'impose déjà, ces consignes disent
# LAQUELLE. Empiler like, commentaire et abonnement n'en obtient aucun.
CTA_DEMANDES = {
    "commentaire": (
        "Le CTA doit provoquer un COMMENTAIRE, et rien d'autre : ni like, ni "
        "abonnement, ni partage. Pose une question que seule cette vidéo peut "
        "provoquer, qui appelle une réponse personnelle, un désaccord ou un "
        "chiffre — trois choses qu'on tape sans réfléchir."),
    "abonnement": (
        "Le CTA doit provoquer un ABONNEMENT, et rien d'autre. Donne une raison "
        "liée au contenu : ce que la chaîne publie ensuite, et à quel rythme. "
        "« J'en démonte un par semaine » vaut mieux que « abonne-toi »."),
    "like": (
        "Le CTA doit provoquer un LIKE, et rien d'autre. Rattache-le à ce que le "
        "spectateur vient d'apprendre, sans le réclamer platement."),
    "partage": (
        "Le CTA doit provoquer un PARTAGE, et rien d'autre. Nomme la personne à "
        "qui envoyer la vidéo — « envoie-la à celui qui croit encore que… »."),
    "enregistrement": (
        "Le CTA doit provoquer un ENREGISTREMENT de la vidéo, et rien d'autre. "
        "Donne la raison de la garder : pour la refaire, la remontrer, s'en servir."),
}


def _demande(sujet: str, angle: str | None = None, notes: str = "",
             duree: int = DUREE_CIBLE_S, format_: dict | None = None,
             cta: str | None = None) -> str:
    lignes = [f"Sujet : {sujet}"]
    if angle:
        lignes.append(f"Angle imposé : {angle}")
    if notes:
        lignes.append(f"Contraintes ou précisions : {notes}")
    if consigne := CTA_DEMANDES.get((cta or "").strip().lower()):
        lignes.append(consigne)
    lignes.append(f"Durée visée : {duree} secondes.")
    if format_ and format_.get("personnages"):
        roles = ", ".join(f"« {p['cle']} » ({p['role']})" for p in format_["personnages"])
        lignes.append(f"Locuteurs possibles : {roles}. Chaque beat en porte un.")
    lignes.append("\nÉcris le script complet, en respectant exactement cette forme :\n")
    lignes.append(gabarit(format_))
    return "\n".join(lignes)


def prompt_complet(sujet: str, angle: str | None = None, notes: str = "",
                   duree: int = DUREE_CIBLE_S) -> str:
    """Prompt autonome : les règles de la chaîne + la demande, en un seul bloc.

    Le CLI en mode `-p` reçoit les règles avec le prompt ; ici elles font
    partie du texte, pour être collées telles quelles dans une session ouverte.
    """
    return f"{systeme(duree)}\n\n---\n\n{_demande(sujet, angle, notes, duree)}"


def depuis_reponse(texte: str, sujet: str,
                   duree: int = DUREE_CIBLE_S) -> tuple[str, dict]:
    """Crée le projet à partir d'une réponse obtenue ailleurs (copier-coller)."""
    if not texte.strip():
        raise Echec("Rien à lire : la réponse est vide.")
    script = _valider(_extraire_json(texte), duree)
    return _finaliser(script, sujet)


# ── Entrées publiques ────────────────────────────────────────────────────────

def generer(sujet: str, angle: str | None = None, notes: str = "",
            modele: str = "", effort: str = EFFORT_CLI,
            duree: int = DUREE_CIBLE_S, format_: str | None = None,
            cta: str | None = None) -> dict:
    f = formats.charger(format_)
    script = _valider(_extraire_json(_appeler_cli(
        _demande(sujet, angle, notes, duree, f, cta), modele, effort, systeme(duree, f))),
        duree, f)
    script["format"] = f["cle"]
    return script


def gabarit_vide(sujet: str) -> dict:
    """Script prêt à remplir à la main, sans appel au modèle."""
    return {
        "titre": sujet,
        "angle": "le-sais-tu",
        "accroche_ecran": "À REMPLIR",
        "beats": [
            {"id": "hook", "role": "hook", "texte": "", "texte_ecran": "", "visuel": ""},
            {"id": "b1", "role": "corps", "texte": "", "texte_ecran": "", "visuel": ""},
            {"id": "b2", "role": "corps", "texte": "", "texte_ecran": "", "visuel": ""},
            {"id": "chute", "role": "chute", "texte": "", "texte_ecran": "", "visuel": ""},
            {"id": "cta", "role": "cta", "texte": "", "texte_ecran": "", "visuel": ""},
        ],
        "legende": "",
        "hashtags": ["#culturegenerale", "#sciences", "#lesaistu"],
        "a_verifier": [],
        "duree_cible_s": DUREE_CIBLE_S,
    }


def _finaliser(script: dict, sujet: str) -> tuple[str, dict]:
    slug = slugifier(script.get("titre") or sujet)
    script["slug"] = slug
    script["sujet"] = sujet
    script["cree_le"] = date.today().isoformat()
    ecrire_script(slug, script)
    return slug, script


def creer_projet(sujet: str, angle: str | None = None, notes: str = "",
                 vide: bool = False, modele: str = "",
                 effort: str = EFFORT_CLI, duree: int = DUREE_CIBLE_S,
                 format_: str | None = None,
                 cta: str | None = None) -> tuple[str, dict]:
    if vide:
        script = gabarit_vide(sujet)
        script["format"] = formats.charger(format_)["cle"]
    else:
        script = generer(sujet, angle, notes, modele, effort, duree, format_, cta)
    return _finaliser(script, sujet)
