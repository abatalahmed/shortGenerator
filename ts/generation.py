"""Génération des plans sur un site sans API, via une fenêtre Chrome pilotée.

Deux modes, selon ce que le site accepte :

- **assisté** (défaut) : le script ouvre le site, met le prompt du plan dans le
  presse-papiers, et attend. Tu colles, tu lances, et dès que le clip est
  téléchargé il est renommé et rangé au bon endroit. Aucun sélecteur à connaître,
  rien ne casse quand le site change d'interface.
- **auto** : le script remplit le champ et clique, à partir des sélecteurs de
  `data/selecteurs.json`. Plus rapide, mais à réparer à chaque refonte du site.

Dans les deux cas, ni identifiants saisis, ni écran de vérification franchi.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from . import formats, navigateur, taches, visuals
from .config import (ATTENTE_QUOTA, CADRE_DEFAUT, PAUSE_ENTRE_PLANS,
                     PAUSE_ENTRE_PLANS_MAX, RACINE)
from .utils import Echec, avertir, bip, copier, ecrire_script, info

SELECTEURS = RACINE / "data" / "selecteurs.json"


def sites() -> dict:
    return json.loads(SELECTEURS.read_text(encoding="utf-8"))


def _site(nom: str) -> dict:
    tous = sites()
    if nom not in tous or nom.startswith("_"):
        dispo = ", ".join(k for k in tous if not k.startswith("_"))
        raise Echec(f"Site inconnu : {nom}. Disponibles : {dispo}")
    return tous[nom]


STYLE = ("Photoréaliste, lumière naturelle, caméra fixe ou mouvement très lent. "
         "Cadrage vertical 9:16, sujet centré, arrière-plan simple.")

# Le cadrage prime sur celui de la charte : on le redit en dernier, juste avant
# les interdits, pour qu'il ne se perde pas au milieu du style.
CADRAGES = {
    "9:16": "Cadrage VERTICAL 9:16, sujet centré dans le tiers haut de l'image.",
    "16:9": ("Cadrage HORIZONTAL 16:9, large, sujet dans le tiers gauche ou droit, "
             "de l'air au-dessus de la tête. Ce n'est pas une image verticale."),
    "1:1":  "Cadrage CARRÉ 1:1, sujet centré, marges égales de tous les côtés.",
}

INTERDITS = ("Aucun texte, aucun sous-titre, aucun logo, aucun chiffre à l'écran. "
             "Personne ne parle face caméra, pas de visage qui s'adresse au spectateur. "
             # Vus dans de vraies générations : peluches en feutrine, costumes de
             # mascotte portés par un humain, photos. Tout cela casse la série.
             "Ce n'est ni une peluche, ni une figurine en feutrine ou en tissu, ni un "
             "costume de mascotte porté par une personne, ni une photographie : c'est "
             "une image de synthèse 3D rendue, avec des surfaces lisses.")


# Ce qui, dans une scène, réclame du texte à l'image. Mots entiers seulement :
# « textures » ou « mot de passe » ne sont pas des demandes de texte.
_TEXTE_IMAGE = re.compile(
    r"\b(sous-titres?|textes?|typographi\w*|titres?|bulles?|lettres?|"
    r"captions?|légendes?|inscriptions?|écritures?|mots? (?:«|\"|affich|qui|en surbrillance))\b",
    re.I)


def _sans_texte(scene: str) -> str:
    """Retire de la scène les phrases qui demandent du texte à l'image.

    Les sous-titres sont ajoutés au montage. Une scène qui en réclame aussi
    produit un plan où deux textes se superposent — et le générateur, lui,
    écrit mal. Les anciennes scènes en contiennent : on les nettoie à l'envoi.
    """
    phrases = re.split(r"(?<=[.!?])\s+", scene.strip())
    gardees = [p for p in phrases
               if not _TEXTE_IMAGE.search(p) or re.search(r"\b(sans|aucun|pas de)\b", p, re.I)]
    return " ".join(gardees) if gardees else scene


def _prompts(projet: Path, script: dict) -> list[tuple[str, str]]:
    """Le prompt de chaque beat : plan de tournage, style commun, interdits.

    Trois couches, toujours dans cet ordre : ce qu'il faut voir (propre au
    beat), comment le voir (identique pour toute la vidéo, sinon les plans ne
    vont pas ensemble), et ce qu'on ne veut surtout pas (le texte incrusté est
    ajouté au montage — s'il vient aussi du générateur, il se superpose).
    """
    fiche = projet / "tournage.json"
    depuis_tournage = {}
    if fiche.exists():
        try:
            for plan in json.loads(fiche.read_text(encoding="utf-8")).get("plans", []):
                if plan.get("prompt_ia"):
                    depuis_tournage[plan["id"]] = plan["prompt_ia"]
        except json.JSONDecodeError:
            pass

    f = formats.charger(script.get("format"))
    charte = f.get("charte_visuelle") or STYLE
    # Le sujet de la vidéo en tête de chaque prompt : sans lui, un plan dérive
    # vers l'analogie de sa réplique et on se retrouve à filmer un entonnoir
    # dans une vidéo sur le réseau.
    contexte = (f"Cette vidéo parle de : {script.get('titre', '')}. "
                "Chaque plan doit rester dans cet univers concret.")
    # La charte du format décrit un cadrage ; le projet peut en vouloir un autre.
    # Le dernier mot revient au projet, sinon on génère du vertical pour une
    # vidéo qu'on montera en 16:9, et tout est recadré de travers.
    cadrage = CADRAGES.get(script.get("cadre") or CADRE_DEFAUT, "")
    if cadrage:
        # On retire la phrase de cadrage de la charte : deux consignes opposées
        # dans le même prompt, et le générateur suit celle qu'il veut.
        charte = re.sub(r"[^.]*[Cc]adrage[^.]*\.\s*", "", charte).strip()

    if f.get("style_en"):
        scenes = {}
        for beat in script["beats"]:
            scene = depuis_tournage.get(beat["id"]) or beat.get("visuel") or ""
            if scene:
                scenes[beat["id"]] = _sans_texte(scene)
        return _prompts_anglais(projet, script, f, scenes)

    sortie = []
    for beat in script["beats"]:
        scene = depuis_tournage.get(beat["id"]) or beat.get("visuel") or ""
        if not scene:
            continue
        scene = _sans_texte(scene)
        # Le texte prononcé oriente la scène : sans lui, le générateur illustre
        # le décor et rate le propos.
        propos = (beat.get("texte") or "").strip()
        # Seuls les personnages de CE plan sont décrits : décrire les autres
        # pousse le générateur à les faire entrer de force, quitte à les fondre
        # dans celui qui est là.
        presents = formats.personnages_du_plan(f, beat, scene)
        personnages = formats.fiche_personnages(f, presents)

        morceaux = [contexte, scene.rstrip(". ") + "."]
        if propos:
            morceaux.append(f"La scène doit illustrer cette idée : « {propos} »")
        if personnages:
            morceaux.append(personnages)
        morceaux += [charte, cadrage, INTERDITS]
        sortie.append((beat["id"], " ".join(morceaux)))
    return sortie


# ── Prompts anglais ──────────────────────────────────────────────────────────
#
# Mesuré sur Vibes : nos prompts français de ~2 500 caractères, avec la
# description détaillée d'une enfant, sortaient en « Couldn't generate ». Les
# mêmes scènes en anglais, en quelques lignes, décrivant tenue et coiffure sans
# âge ni corps, passaient du premier coup. C'est aussi le format qu'emploie
# l'extension Vibes Automation : « Create video with aspect ratio 9:16: … ».

TRADUCTION = """You turn French shot descriptions into short English prompts for an AI video generator.

For each shot:
- Keep only what is VISIBLE: the action, the setting, the camera framing.
- 45 words maximum.
- Refer to the recurring characters ONLY by the names given (for example
  "the girl", "the fox"). Never describe their appearance, clothes, age or
  body: this is added separately.
- Never mention anyone's age, and never describe a child's body.
- Never ask for text, letters, titles, subtitles or speech bubbles.
- Plain descriptive English, present tense.

Answer ONLY with a JSON object: {"shots": {"<id>": "<english prompt>", ...}}"""


def _scenes_anglaises(projet: Path, scenes: dict[str, str], noms: dict[str, str]) -> dict[str, str]:
    """Les scènes en anglais, traduites une fois pour toutes et mises en cache.

    Une seule requête par projet, pour toutes les scènes qui manquent : le
    cache est indexé par l'empreinte du texte français, donc une scène
    réécrite est retraduite et les autres ne coûtent rien.
    """
    import hashlib
    from . import script_gen

    cache_f = projet / "prompts_en.json"
    try:
        cache = json.loads(cache_f.read_text(encoding="utf-8")) if cache_f.exists() else {}
    except json.JSONDecodeError:
        cache = {}
    cle = {b: hashlib.sha1(t.encode("utf-8")).hexdigest()[:16] for b, t in scenes.items()}
    manquants = {b: t for b, t in scenes.items() if cle[b] not in cache}
    if manquants:
        info(f"traduction de {len(manquants)} scène(s) en anglais…")
        demande = ("Recurring characters and the names to use: "
                   + (", ".join(f"{fr} → \"{en}\"" for fr, en in noms.items()) or "none")
                   + "\n\nShots:\n" + "\n".join(f"[{b}] {t}" for b, t in manquants.items()))
        try:
            reponse = script_gen.demander_json(TRADUCTION, demande)
        except Echec as e:
            # Le filtre de Gemini se déclenche sur les scènes d'enfant, même
            # anodines (vu aussi sur l'attribution). On bascule d'abord sur Sonnet
            # via Antigravity (agy:sonnet), puis sur le CLI Claude en dernier recours.
            info(f"traduction refusée par le moteur par défaut ({str(e).splitlines()[0][:70]}…) "
                 "— nouvel essai avec Sonnet (Antigravity)")
            try:
                reponse = script_gen.demander_json(TRADUCTION, demande, modele="agy:sonnet")
            except Echec as e_sonnet:
                info(f"agy:sonnet a échoué ({str(e_sonnet).splitlines()[0][:70]}…) — essai CLI Claude")
                reponse = script_gen.demander_json(TRADUCTION, demande, modele="claude:sonnet")
        plans = reponse.get("shots") or {}
        for b in manquants:
            if plans.get(b):
                cache[cle[b]] = str(plans[b]).strip()
        cache_f.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    absents = [b for b in scenes if cle[b] not in cache]
    if absents:
        raise Echec(f"Traduction incomplète pour : {', '.join(absents)}. "
                    "Relance, ou change de moteur (--cli claude).")
    return {b: cache[cle[b]] for b in scenes}


def _prompts_anglais(projet: Path, script: dict, f: dict,
                     scenes: dict[str, str]) -> list[tuple[str, str]]:
    """Le prompt court et anglais que Vibes accepte."""
    ratio = script.get("cadre") or CADRE_DEFAUT
    noms = {p.get("role", p["cle"]): p["nom_en"]
            for p in (f.get("personnages") or []) if p.get("nom_en")}
    anglais = _scenes_anglaises(projet, scenes, noms)
    beats = {b["id"]: b for b in script["beats"]}
    sortie = []
    for bid, scene_fr in scenes.items():
        # Qui est dans le plan se lit sur la scène ANGLAISE, où la traduction
        # nomme les personnages exactement (« the girl », « the fox »). En
        # français, « chambre d'enfant » faisait croire que l'enfant était là,
        # et on la décrivait dans un plan qui ne montrait que le renard.
        scene_en = anglais[bid].lower()
        presents = [p for p in (f.get("personnages") or [])
                    if p.get("nom_en") and p["nom_en"].lower().replace("the ", "") in scene_en]
        if not presents:
            presents = formats.personnages_du_plan(f, beats[bid], scene_fr)
        fiches = [f"{p['nom_en'][0].upper()}{p['nom_en'][1:]} is {p['description_en']}."
                  for p in presents if p.get("description_en")]
        if len(fiches) > 1:
            fiches.append("They are two separate characters, never merged.")
        morceaux = [f"Create video with aspect ratio {ratio}:", f["style_en"],
                    anglais[bid].rstrip(". ") + ".", *fiches,
                    "No text, letters or subtitles on screen."]
        sortie.append((bid, " ".join(m for m in morceaux if m)))
    return sortie


def _ranger(fichier: Path, projet: Path, beat_id: str) -> Path:
    for ancien in (projet / "visuels").glob(f"{beat_id}.*"):
        ancien.unlink()
    cible = projet / "visuels" / f"{beat_id}{fichier.suffix.lower()}"
    cible.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(fichier), cible)
    return cible


def ouvrir_navigateur(nom_site: str, url_initiale: str | None = None) -> None:
    """Lance le navigateur de ce site, à garder ouvert."""
    site = _site(nom_site)
    url = url_initiale or site["url"]
    navigateur.lancer_pour_attache(url,
                                   navigateur.profil(site.get("profil")),
                                   site.get("port", navigateur.PORT_DEBOGAGE))


def _session(projet: Path, profil: str | None, copie: bool = False,
             attache: bool = False, site: dict | None = None):
    """Fenêtre Chrome : navigateur du site déjà ouvert, copie, ou profil vierge."""
    telechargements = projet / "visuels" / "_telechargements"
    telechargements.mkdir(parents=True, exist_ok=True)
    port = (site or {}).get("port", navigateur.PORT_DEBOGAGE)
    if attache:
        return navigateur.attacher(port)
    try:
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                info(f"Connexion au Chrome actif sur le port {port}…")
                return navigateur.attacher(port)
    except Exception:
        pass
    if profil and copie:
        return navigateur.ouvrir(telechargements,
                                 sous_profil=navigateur.copier_profil(profil))
    if profil:
        return navigateur.ouvrir_profil_systeme(telechargements, profil)
    return navigateur.ouvrir(telechargements)


def veille(projet: Path, script: dict, nom_site: str = "flow",
           dossier: Path | None = None, seulement: list[str] | None = None) -> list[Path]:
    """Génération sans pilotage : tu produis, le script range.

    Aucune fenêtre n'est automatisée. Tu travailles dans TON navigateur, déjà
    connecté, où rien n'est détecté ni révoqué. Le script se contente de donner
    le prompt de chaque plan et de surveiller ton dossier de téléchargements :
    dès qu'une vidéo arrive, elle est renommée et rangée au bon beat.

    C'est le seul mode qui survit à la révocation de session que Google applique
    aux navigateurs pilotés — voir le journal des essais dans le README.
    """
    site = _site(nom_site)
    dossier = dossier or Path.home() / "Downloads"
    if not dossier.is_dir():
        raise Echec(f"Dossier de téléchargements introuvable : {dossier}")
    plans = [(b, p) for b, p in _prompts(projet, script)
             if (not seulement or b in seulement)
             and (seulement or visuals.source(projet, b) is None)]
    if not plans:
        raise Echec("Aucun plan à générer — ils existent déjà, ou aucun prompt trouvé.")

    info(f"{len(plans)} plans à produire sur {site['nom']} ({site['url']})")
    info(f"surveillance de {dossier}")
    faits = []
    for beat_id, prompt in plans:
        print(f"\n  ── {beat_id} ──")
        print(f"  {prompt}")
        copier(prompt)
        info("prompt copié. Génère-le dans ton navigateur et télécharge le clip.")
        avant = set(dossier.iterdir())
        fichier = navigateur.attendre_fichier(dossier, avant,
                                              site.get("delai_generation", 900))
        cible = _ranger(fichier, projet, beat_id)
        info(f"rangé : {cible.name}")
        faits.append(cible)
    return faits


def _valider_visuel(src: Path) -> list[str]:
    from . import verif
    from .utils import est_video

    if not src.exists() or src.stat().st_size == 0:
        return ["fichier vide ou absent"]

    alertes = []
    if est_video(src):
        if verif.duree_ou_none(src) is None:
            alertes.append("illisible")
        else:
            lum = verif._luminance(src)
            if lum is not None and lum < verif.LUMINANCE_MIN:
                alertes.append(f"image noire (luminance {lum:.0f})")
            if verif._fige(src):
                alertes.append("plan figé")
            dims = verif._dimensions(src)
            if dims and dims[0] > dims[1]:
                alertes.append("format paysage")
    else:
        # C'est une image statique (jpg, png, webp) animée au montage
        try:
            from PIL import Image, ImageStat
            with Image.open(src) as im:
                w, h = im.size
                if w > h:
                    alertes.append("format paysage")
                stat = ImageStat.Stat(im.convert("L"))
                if stat.mean[0] < verif.LUMINANCE_MIN:
                    alertes.append(f"image noire (luminance {stat.mean[0]:.0f})")
        except Exception:
            alertes.append("image illisible")
    return alertes


def _a_besoin(projet: Path, beat_id: str) -> tuple[bool, str]:
    """Ce beat a-t-il déjà une scène exploitable ?

    Un fichier présent ne suffit pas : un clip noir, figé ou trop court ne
    tient pas à l'écran. On regarde donc son état réel, pas son existence — et
    les variantes déjà récoltées comptent, pour ne pas regénérer ce qui attend
    seulement d'être attribué.
    """
    src = visuals.source(projet, beat_id)
    if src is not None:
        alertes = _valider_visuel(src)
        if not alertes:
            return False, src.name

    # Si aucun visuel installé ou s'il est invalide, vérifier si une variante
    # exploitable a déjà été récoltée pour ce beat dans variantes/
    dossier_var = dossier_variantes(projet)
    EXTS = (".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp")
    variantes = sorted(
        [f for f in dossier_var.glob(f"{beat_id}_*") if f.is_file() and not f.name.startswith("_") and f.suffix.lower() in EXTS] +
        [f for f in dossier_var.glob(f"{beat_id}.*") if f.is_file() and not f.name.startswith("_") and f.suffix.lower() in EXTS]
    )
    for var in variantes:
        alertes_var = _valider_visuel(var)
        if not alertes_var:
            try:
                installer(projet, beat_id, var.name)
                return False, f"variante {var.name} installée"
            except Exception:
                return False, f"variante {var.name} disponible"

    if src is not None and alertes:
        return True, "à refaire : " + ", ".join(alertes)
    return True, "aucun plan"


def dossier_variantes(projet: Path) -> Path:
    d = projet / "variantes"
    d.mkdir(parents=True, exist_ok=True)
    return d


MEMOIRE = Path.home() / ".tokscript" / "empreintes.json"
TENTATIVES = 3          # un prompt refusé ne doit pas arrêter la série


def _empreintes_connues(dossier: Path) -> set[str]:
    """Tout ce qui a déjà été rapporté — pour ce projet ET pour les autres.

    Le studio de génération garde toutes les vidéos d'un même compte dans la
    même grille : sans mémoire commune, la récolte d'un projet ramasse les clips
    d'un projet précédent et les colle sur le mauvais beat.
    """
    import hashlib
    import json

    connus = set()
    if MEMOIRE.exists():
        try:
            connus |= set(json.loads(MEMOIRE.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass
    for motif in ("*.mp4", "*.jpg", "*.png", "*.webp"):
        connus |= {hashlib.sha256(f.read_bytes()).hexdigest() for f in dossier.glob(motif)}
    return connus


def _memoriser(empreintes: set[str]) -> None:
    import json
    MEMOIRE.parent.mkdir(parents=True, exist_ok=True)
    MEMOIRE.write_text(json.dumps(sorted(empreintes)), encoding="utf-8")


def creer_projet_studio(driver, site: dict, nom_site: str, slug: str, script: dict) -> str | None:
    """Crée un projet propre dédié à cette vidéo sur le studio (ex: Vibes).

    Chaque vidéo possède son projet propre pour ne pas mélanger les clips entre vidéos.
    """
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys

    studios = script.setdefault("studios", {})
    url_base = site["url"]
    driver.get(url_base)
    time.sleep(4)

    # 1. Rechercher un bouton ou lien de création de projet (FR ou EN)
    candidats_textes = [
        "créer", "create", "nouveau projet", "new project", "créer un projet", "create project",
        "+ nouveau", "+ new", "+", "add new project"
    ]
    libelle_specifique = (site.get("nouveau_projet") or "").lower()
    if libelle_specifique and libelle_specifique not in candidats_textes:
        candidats_textes.insert(0, libelle_specifique)

    clique = False

    # Chercher d'abord par correspondance exacte ou sous-chaîne de texte ou aria-label
    for tag in ["button", "a", "div[role='button']"]:
        for elem in driver.find_elements(By.CSS_SELECTOR, tag):
            try:
                if not elem.is_displayed():
                    continue
                texte = (elem.text or "").strip().lower()
                aria = (elem.get_attribute("aria-label") or "").strip().lower()
                if (texte in candidats_textes or aria in candidats_textes
                        or any(c == texte or c == aria or c in texte.split("\n")
                               or (len(c) >= 4 and c in texte) for c in candidats_textes)):
                    driver.execute_script("arguments[0].click();", elem)
                    clique = True
                    break
            except Exception:
                continue
        if clique:
            break

    # Essayer ensuite par sélecteurs CSS courants pour bouton de création
    if not clique:
        selecteurs_bouton = [
            "button.mdc-fab",
            "button[aria-label*='create' i]",
            "button[aria-label*='créer' i]",
            "button[aria-label*='project' i]",
            "button[aria-label*='projet' i]",
            "button[aria-label*='nouveau' i]",
            "a[href*='/project/new']",
            "a[href*='/projects/new']",
            "a[href*='/new']",
        ]
        for sel in selecteurs_bouton:
            for elem in driver.find_elements(By.CSS_SELECTOR, sel):
                try:
                    if elem.is_displayed():
                        driver.execute_script("arguments[0].click();", elem)
                        clique = True
                        break
                except Exception:
                    continue
            if clique:
                break

    # 2. Si un champ de saisie de nom de projet apparaît, on le remplit avec le titre de la vidéo
    time.sleep(2)
    try:
        titre_video = script.get("titre") or slug
        for inp in driver.find_elements(By.CSS_SELECTOR, "input[type='text'], input:not([type])"):
            if inp.is_displayed():
                ph = (inp.get_attribute("placeholder") or "").lower()
                aria = (inp.get_attribute("aria-label") or "").lower()
                name = (inp.get_attribute("name") or "").lower()
                if any(k in ph or k in aria or k in name for k in ["project", "projet", "nom", "name", "title", "titre"]):
                    inp.clear()
                    inp.send_keys(titre_video)
                    inp.send_keys(Keys.ENTER)
                    break
    except Exception:
        pass

    # 3. Attendre la nouvelle URL du projet
    motifs = [site.get("motif_projet", "/project"), "/projects/", "/project/", "/editor/", "/canvas/"]
    for _ in range(12):
        time.sleep(2)
        cur = driver.current_url.split("?")[0]
        if any(m in cur for m in motifs) and cur.rstrip("/") != url_base.rstrip("/"):
            studios[nom_site] = cur
            ecrire_script(slug, script)
            info(f"projet {site['nom']} propre créé : {cur}")
            try:
                titre_video = script.get("titre") or slug
                time.sleep(1)
                edit_btns = driver.find_elements(By.CSS_SELECTOR, "button[aria-label*='Edit project name' i], button[aria-label*='project name' i]")
                if edit_btns and edit_btns[0].is_displayed():
                    driver.execute_script("arguments[0].click();", edit_btns[0])
                    time.sleep(0.5)
                    for inp in driver.find_elements(By.CSS_SELECTOR, "input"):
                        if inp.is_displayed():
                            inp.send_keys(Keys.COMMAND, "a")
                            inp.send_keys(titre_video)
                            inp.send_keys(Keys.ENTER)
                            info(f"nom du projet Vibes défini : « {titre_video} »")
                            break
            except Exception:
                pass
            return cur

    # Si l'URL a changé et n'est plus l'accueil, on la retient
    cur = driver.current_url.split("?")[0]
    if cur.rstrip("/") != url_base.rstrip("/") and ("vibes" in cur or "flow" in cur):
        studios[nom_site] = cur
        ecrire_script(slug, script)
        info(f"projet {site['nom']} lié : {cur}")
        return cur

    avertir(f"Création automatique d'un nouveau projet {site['nom']} non confirmée.")
    return None


def _pilote_vivant(driver) -> bool:
    try:
        _ = driver.current_url
        return True
    except Exception:
        return False


def _remettre_sur_le_projet(driver, site: dict, script: dict, nom_site: str):
    """Remet un pilote en état sur le projet de cette vidéo, et le rend.

    Vibes ferme parfois son onglet au milieu d'une série : le pilote attaché
    meurt avec lui, et toutes les tentatives suivantes échouent pour la même
    raison — « invalid session id ». La fenêtre Chrome, elle, est toujours là :
    on s'y rattache, on retrouve l'onglet du projet, et la série reprend.

    Ne lève jamais : un échec de reprise doit laisser la boucle passer au beat
    suivant, pas interrompre la production.
    """
    if not _pilote_vivant(driver):
        avertir("l'onglet piloté a disparu — je me rattache à Chrome")
        try:
            driver = navigateur.attacher(site.get("port", navigateur.PORT_DEBOGAGE))
        except Echec as e:
            avertir(str(e).splitlines()[0])
            return driver
    url = (script.get("studios") or {}).get(nom_site)
    if not url:
        return driver
    marque = url.rstrip("/").split("/")[-1]
    try:
        # Plusieurs onglets peuvent traîner sur le studio : on se place sur
        # celui du bon projet, sinon on l'ouvre là où on est.
        for poignee in driver.window_handles:
            driver.switch_to.window(poignee)
            if marque in (driver.current_url or ""):
                break
        else:
            driver.get(url)
        if marque not in (driver.current_url or ""):
            driver.get(url)
        time.sleep(6)
        info("studio rechargé")
    except Exception as e:
        avertir(f"rechargement impossible ({type(e).__name__})")
    return driver


# Ce que le studio affiche quand il refuse. Deux causes bien distinctes, et
# deux conduites opposées : on attend pour un quota, on renonce pour un refus.
REFUS_QUOTA = (
    "too many requests", "trop de requêtes", "trop de demandes",
    "rate limit", "rate_limit", "429", "quota exceeded",
    "you've reached the limit", "limit reached",
    "veuillez patienter", "patienter avant de générer",
    "atteint votre limite", "réessayer plus tard"
)
REFUS_PROMPT = ("couldn't generate", "could not be generated",
                "impossible de générer", "try a different prompt")

# Sélecteur CSS du composant d'erreur Vibes (extrait de l'extension officielle).
# La carte apparaît sur la page quand un prompt est refusé ou bloque.
_CSS_ERREUR_VIBES = ("div.pos_absolute svg:has(path[d^='M18.88 11.882'])",
                     "div[class*='error'] svg",
                     "[data-error='true']")


def _refus_affiche(driver) -> str:
    """« quota », « prompt » ou "" — ce que la page reproche à la génération.

    Vérifie le texte de la page (y compris toasts/alertes), puis les éléments DOM
    d'erreur de Vibes.
    """
    from selenium.webdriver.common.by import By
    try:
        corps = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
    except Exception:
        corps = ""
    if any(m in corps for m in REFUS_QUOTA):
        return "quota"
    if any(m in corps for m in REFUS_PROMPT):
        return "prompt"

    # Vérification dans les toasts / bannières d'alerte spécifiques
    try:
        alertes = driver.find_elements(By.CSS_SELECTOR, "[role=alert], [class*=toast], [class*=banner], [class*=notification]")
        for a in alertes:
            txt = (a.text or "").lower()
            if any(m in txt for m in REFUS_QUOTA):
                return "quota"
            if any(m in txt for m in REFUS_PROMPT):
                return "prompt"
    except Exception:
        pass
    # Vérification par éléments DOM (plus fiable quand l'erreur est visuelle)
    try:
        for css in _CSS_ERREUR_VIBES:
            elems = driver.find_elements(By.CSS_SELECTOR, css)
            if any(e.is_displayed() for e in elems):
                # Carte d'erreur visible : regarder le texte autour pour savoir
                # si c'est un blocage (quota) ou un refus de prompt.
                if any(m in corps for m in REFUS_PROMPT):
                    return "prompt"
                return "quota"  # par défaut : un blocage temporaire
    except Exception:
        pass
    return ""


def _notifier_blocage(secondes: int, beat: str) -> None:
    """Émet une ligne parseable par l'interface web pour signaler un blocage.

    Format reconnu par l'app : commence par « 🚫 BLOQUÉ ».
    La pause de récupération est indiquée en temps réel.
    """
    bip("bloque")
    print(f"🚫 BLOQUÉ par Vibes (too many requests) — pause de {secondes}s avant "
          f"de réessayer {beat}", flush=True)
    debut = time.time()
    intervalle = 15   # mettre à jour l'affichage toutes les 15 s
    while True:
        restant = secondes - int(time.time() - debut)
        if restant <= 0:
            break
        print(f"🚫 BLOQUÉ — reprise dans {restant}s…", flush=True)
        time.sleep(min(intervalle, restant))


# Les studios changent de langue selon le compte : « Nouveau projet » ici,
# « New project » ailleurs. On accepte les deux plutôt que de dépendre du
# libellé exact écrit dans la configuration.
LIBELLES_CREATION = ("nouveau projet", "new project", "créer un projet",
                     "create project", "créer", "create")


def _bouton_present(driver, libelle: str = "") -> bool:
    from selenium.webdriver.common.by import By
    voulus = [libelle.strip().lower()] if libelle.strip() else []
    voulus += [m for m in LIBELLES_CREATION if m not in voulus]
    try:
        elements = driver.find_elements(By.CSS_SELECTOR, "button,[role=button],a")
    except Exception:
        return False
    for e in elements:
        try:
            if not e.is_displayed():
                continue
            texte = ((e.get_attribute("aria-label") or "") + " "
                     + (e.text or "")).strip().lower()
        except Exception:
            continue
        if any(v and v in texte for v in voulus):
            return True
    return False


def _studio_utilisable(driver, site: dict) -> bool:
    """Le champ de prompt répond-il ? Sinon la page a décroché ou n'existe plus."""
    from selenium.webdriver.common.by import By
    for _ in range(5):
        try:
            if any(e.is_displayed()
                   for e in driver.find_elements(By.CSS_SELECTOR, site["invite"])):
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def _projet_studio(driver, site: dict, nom_site: str, slug: str, script: dict) -> None:
    """Amène le navigateur sur le projet du studio dédié à cette vidéo."""
    studios = script.setdefault("studios", {})
    connu = studios.get(nom_site)
    if connu:
        if connu not in driver.current_url:
            driver.get(connu)
            time.sleep(4)
        # Un projet de studio peut avoir été supprimé entre deux séances : la
        # page rend alors un 404 sans champ de prompt, et la génération
        # échouait trois fois de suite sans le moindre message. On le détecte
        # et on en refait un plutôt que de buter dessus.
        if _studio_utilisable(driver, site):
            info(f"projet {site['nom']} dédié : {connu}")
            return
        avertir(f"le projet {site['nom']} enregistré n'existe plus — j'en crée un neuf")
        studios.pop(nom_site, None)
        ecrire_script(slug, script)

    # Pas de projet configuré pour cette vidéo : en créer un propre
    info(f"création d'un projet propre sur {site['nom']} pour éviter de mélanger les vidéos…")
    nouveau = creer_projet_studio(driver, site, nom_site, slug, script)
    if nouveau:
        return

    avertir(f"Attention : aucun projet {site['nom']} propre n'est enregistré pour cette vidéo. "
            f"Crée un projet dédié dans {site['nom']} et colle son URL dans l'interface web.")


def diagnostic_studio(nom_site: str = "vibes", url: str = "") -> dict:
    """L'état du studio, avant de lancer quoi que ce soit.

    Après vingt-quatre heures d'essais, la question « est-ce encore utilisable
    maintenant ? » se pose avant chaque série. Y répondre coûte dix secondes ;
    l'ignorer coûte une génération entière qui échoue plan par plan.
    """
    site = _site(nom_site)
    etat = {"site": site["nom"], "utilisable": False, "motif": "", "detail": ""}
    try:
        driver = navigateur.attacher(site.get("port", navigateur.PORT_DEBOGAGE))
    except Echec as e:
        etat["motif"] = "navigateur"
        etat["detail"] = str(e).splitlines()[0]
        return etat

    try:
        # On vérifie la page qu'on va VRAIMENT utiliser : contrôler l'accueil
        # alors qu'un projet est enregistré ne dit rien de ce projet, et le
        # déclarait inutilisable à tort.
        cible = url or site["url"]

        def meme_page(a: str, b: str) -> bool:
            # Égalité, pas inclusion : « vibes.ai/projects/… » contient
            # « vibes.ai/ », et le diagnostic restait sur un 404 en se croyant
            # sur l'accueil.
            norme = lambda u: (u or "").split("?")[0].split("#")[0].rstrip("/")
            return norme(a) == norme(b)

        if not meme_page(cible, driver.current_url):
            # Le projet est peut-être déjà ouvert dans un autre onglet.
            trouve = False
            if url:
                for poignee in driver.window_handles:
                    driver.switch_to.window(poignee)
                    if meme_page(url, driver.current_url):
                        trouve = True
                        break
            if not trouve:
                driver.get(cible)
                time.sleep(7)
        if bloque := navigateur.page_bloquee(driver):
            etat["motif"] = "connexion"
            etat["detail"] = f"la page affiche un {bloque}"
            return etat
        refus = _refus_affiche(driver)
        if refus == "quota":
            etat["motif"] = "quota"
            etat["detail"] = ("le studio refuse de nouvelles générations "
                              "(« too many requests ») — attends avant de relancer")
            return etat
        if _studio_utilisable(driver, site):
            etat["utilisable"] = True
            etat["detail"] = "champ de prompt présent, aucun refus affiché"
            return etat
        # Chez Flow le champ de prompt n'existe qu'à l'intérieur d'un projet :
        # sur l'accueil, pouvoir en créer un suffit à dire que c'est utilisable.
        libelle = site.get("nouveau_projet")
        if libelle and _bouton_present(driver, libelle):
            etat["utilisable"] = True
            etat["detail"] = (f"accueil accessible, bouton « {libelle} » présent — "
                              "un projet sera créé au lancement")
            return etat
        etat["motif"] = "interface"
        etat["detail"] = ("ni champ de prompt ni bouton de création — projet "
                          "supprimé, interface changée, ou page pas chargée")
    except Exception as e:
        etat["motif"] = type(e).__name__
        etat["detail"] = str(e).splitlines()[0][:110]
    return etat


def recolter_projet(projet: Path, script: dict, nom_site: str = "vibes",
                    beats: list[str] | None = None) -> dict[str, list[str]]:
    """Génère et rapporte les variantes de chaque plan, sur le navigateur attaché.

    Rien n'est installé d'office : les variantes atterrissent dans `variantes/`
    et c'est toi qui choisis, à l'écran. Un modèle ne sait pas quel plan sert le
    propos — il sait seulement en fabriquer plusieurs.
    """
    site = _site(nom_site)
    # Un seul studio, une seule série à la fois — toutes sources confondues
    # (app, terminal, plusieurs projets). Sans ce verrou, deux séries pilotaient
    # le même navigateur et Vibes recevait plusieurs prompts en même temps.
    import fcntl
    verrou_chemin = navigateur.PROFILS / f"serie-{nom_site}.lock"
    verrou_chemin.parent.mkdir(parents=True, exist_ok=True)
    verrou = open(verrou_chemin, "w")
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        info(f"une autre série tourne déjà sur {site['nom']} — j'attends qu'elle finisse…")
        fcntl.flock(verrou, fcntl.LOCK_EX)
    # Dix secondes de vérification valent mieux qu'une série qui échoue plan
    # par plan : on sait tout de suite si le studio est bloqué, et pourquoi.
    enregistre = (script.get("studios") or {}).get(nom_site, "")
    etat = diagnostic_studio(nom_site, enregistre)
    if not etat["utilisable"] and enregistre:
        # Le projet enregistré a peut-être été supprimé côté studio (vu deux
        # fois, sur deux comptes). On l'oublie et on vérifie l'accueil : si on
        # peut y créer un projet, la série continue sur un projet neuf.
        avertir(f"le projet {site['nom']} enregistré ne répond plus — "
                "je l'oublie et j'en créerai un neuf")
        script.get("studios", {}).pop(nom_site, None)
        ecrire_script(projet.name, script)
        etat = diagnostic_studio(nom_site)
    if not etat["utilisable"]:
        if etat.get("motif") == "quota":
            _notifier_blocage(ATTENTE_QUOTA, "le diagnostic initial")
        raise Echec(f"{etat['site']} n'est pas utilisable ({etat['motif']}) : "
                    f"{etat['detail']}")
    driver = navigateur.attacher(site.get("port", navigateur.PORT_DEBOGAGE))
    dossier = dossier_variantes(projet)
    connus = _empreintes_connues(dossier)
    prompts = dict(_prompts(projet, script))
    if beats:
        vises = beats
    else:
        vises = []
        for beat in script["beats"]:
            if beat["id"] not in prompts:
                continue
            besoin, raison = _a_besoin(projet, beat["id"])
            if besoin:
                vises.append(beat["id"])
                info(f"{beat['id']:<8} à générer — {raison}")
            else:
                info(f"{beat['id']:<8} déjà servi — {raison}")
    if not vises:
        raise Echec("Chaque beat a déjà une scène exploitable. "
                    "Précise un beat pour en refaire un.")

    # L'onglet de travail : celui du site demandé, sinon un projet ouvert.
    domaine = site["url"].split("//")[-1].split("/")[0]
    for h in driver.window_handles:
        driver.switch_to.window(h)
        if domaine in driver.current_url:
            break
    _projet_studio(driver, site, nom_site, projet.name, script)

    resultat: dict[str, list[str]] = {}
    echecs = []
    for beat in vises:
        # Entre deux plans, et seulement là : arrêter au milieu d'une récolte
        # laisserait un fichier à moitié écrit.
        taches.verifier()
        if beat not in prompts:
            avertir(f"{beat} : aucun prompt, ignoré")
            continue
        info(f"── {beat}")
        # Le studio refuse parfois un prompt, ou rend la main sans rien produire.
        # On réessaie, puis on passe au suivant : un beat raté ne doit pas
        # interrompre la série. Relancer la commande reprend là où ça s'est
        # arrêté, puisque les beats déjà servis sont exclus d'office.
        for tentative in range(1, TENTATIVES + 1):
            try:
                # Un onglet fermé au beat précédent condamnerait tous les
                # suivants : on s'en assure avant chaque prompt.
                if not _pilote_vivant(driver):
                    driver = _remettre_sur_le_projet(driver, site, script, nom_site)
                fichiers, connus = recolter(driver, site, prompts[beat], dossier, beat, connus)
                _memoriser(connus)
                resultat[beat] = [f.name for f in fichiers]
                if fichiers:
                    try:
                        installer(projet, beat, fichiers[0].name)
                    except Exception as e_inst:
                        info(f"installation immédiate {beat} : {e_inst}")
                bip("etape")
                break
            except Exception as e:
                brut = str(e).strip().splitlines()
                detail = (brut[0][:120] if brut and brut[0].strip()
                          else type(e).__name__)

                # Un prompt refusé le sera encore : insister brûle du quota
                # pour rien et n'apporte aucune image.
                if "PROMPT REFUSÉ" in detail:
                    avertir(f"{beat} : {detail}")
                    echecs.append(beat)
                    break
                # Un quota se reconstitue : on souffle au lieu de s'acharner.
                if "QUOTA" in detail and tentative < TENTATIVES:
                    avertir(f"{beat} : {detail}")
                    _notifier_blocage(ATTENTE_QUOTA, f"({tentative + 1}/{TENTATIVES})")
                    continue

                if tentative == TENTATIVES:
                    avertir(f"{beat} abandonné après {TENTATIVES} tentatives : {detail}")
                    echecs.append(beat)
                else:
                    avertir(f"{beat} : {detail} — nouvelle tentative "
                            f"({tentative + 1}/{TENTATIVES})")
                    time.sleep(6)
                    # Le studio décroche parfois en cours de série : on le remet
                    # sur le projet de cette vidéo avant de réessayer, sinon la
                    # tentative suivante échoue pour la même raison.
                    driver = _remettre_sur_le_projet(driver, site, script, nom_site)
        # Une respiration entre deux beats : enchaîner sans pause est ce qui
        # déclenche le « too many requests » au bout de quelques plans.
        if beat != vises[-1] and PAUSE_ENTRE_PLANS:
            # Une pause aléatoire, pas un métronome : un rythme parfaitement
            # régulier est la signature d'un script.
            import random
            pause = random.uniform(PAUSE_ENTRE_PLANS, PAUSE_ENTRE_PLANS_MAX)
            info(f"pause de {pause:.0f}s avant le plan suivant")
            time.sleep(pause)
    if echecs:
        avertir(f"{len(echecs)} beats sans variante : {', '.join(echecs)}")
        avertir("Relance la génération : elle reprendra exactement ceux-là.")
        bip("erreur")
    else:
        bip("succes")
    return resultat


def installer(projet: Path, beat: str, nom_variante: str) -> Path:
    """Promeut une variante en plan officiel du beat, et note le choix."""
    import json

    source = dossier_variantes(projet) / nom_variante
    if not source.is_file():
        raise Echec(f"Variante introuvable : {nom_variante}")
    for ancien in (projet / "visuels").glob(f"{beat}.*"):
        ancien.unlink()
    cible = projet / "visuels" / f"{beat}{source.suffix}"
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(source.read_bytes())

    # Le choix se garde dans le script : l'interface peut alors marquer la
    # variante retenue, et un remontage ne perd pas l'information.
    fichier = projet / "script.json"
    script = json.loads(fichier.read_text(encoding="utf-8"))
    for b in script["beats"]:
        if b["id"] == beat:
            b["variante"] = nom_variante
    fichier.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    info(f"{beat} ← {nom_variante}")
    return cible


def connexion(nom_site: str) -> None:
    """Étape préalable : se connecter au site, une fois, sans automatisation."""
    site = _site(nom_site)
    navigateur.connexion_manuelle(site["url"], navigateur.profil(site.get("profil")))


def inspecter(nom_site: str, projet: Path, profil: str | None = None,
              copie: bool = False) -> None:
    """Ouvre le site et liste ses champs : de quoi remplir data/selecteurs.json."""
    site = _site(nom_site)
    driver = _session(projet, profil, copie, site=site)
    try:
        driver.get(site["url"])
        time.sleep(4)
        _attendre_connexion(driver, site)
        print(navigateur.inspecter(driver))
        info("Reporte les sélecteurs utiles dans data/selecteurs.json, puis --auto.")
        input("  [entrée] pour fermer la fenêtre…")
    finally:
        driver.quit()


def _attendre_connexion(driver, site: dict) -> None:
    """Laisse la main à l'utilisateur tant que la page réclame une connexion.

    Le script ne saisit jamais d'identifiants : il ouvre la fenêtre, attend, et
    vérifie à nouveau. La session reste ensuite dans le profil dédié.
    """
    if not navigateur.page_bloquee(driver):
        return
    raise Echec(
        f"{site['nom']} ne reconnaît pas la session.\n"
        f"    Connecte-toi d'abord, hors automatisation :\n"
        f"        python tok.py connexion --site {[k for k, v in sites().items() if v is site][0]}\n"
        "    (Google refuse la connexion dans une fenêtre pilotée ; cette commande\n"
        "     ouvre un Chrome ordinaire sur le même profil.)"
    )


def generer(projet: Path, script: dict, nom_site: str = "flow", auto: bool = False,
            seulement: list[str] | None = None, profil: str | None = None,
            copie: bool = False, attache: bool = False) -> list[Path]:
    """Enchaîne les plans manquants sur le site choisi."""
    site = _site(nom_site)
    plans = [(b, p) for b, p in _prompts(projet, script)
             if (not seulement or b in seulement)
             and (seulement or visuals.source(projet, b) is None)]
    if not plans:
        raise Echec("Aucun plan à générer — ils existent déjà, ou aucun prompt trouvé. "
                    "Lance `python tok.py tournage <slug>` d'abord.")
    if auto and not (site.get("invite") and site.get("envoyer")):
        avertir(f"Sélecteurs absents pour {site['nom']} — passage en mode assisté.")
        auto = False

    telechargements = projet / "visuels" / "_telechargements"
    driver = _session(projet, profil, copie, attache, site)
    faits = []
    try:
        if not attache:
            driver.get(site["url"])
            time.sleep(4)
        _attendre_connexion(driver, site)
        info(f"{len(plans)} plans à générer sur {site['nom']}")

        for beat_id, prompt in plans:
            print(f"\n  ── {beat_id} ──")
            print(f"  {prompt}")
            avant = set(telechargements.iterdir())
            if auto:
                _soumettre(driver, site, prompt)
            else:
                copier(prompt)
                info("prompt copié — colle-le dans la fenêtre Chrome et lance la génération.")
                input("  [entrée] une fois le téléchargement lancé…")
            navigateur.garde(driver)
            fichier = navigateur.attendre_fichier(
                telechargements, avant, site.get("delai_generation", 600))
            cible = _ranger(fichier, projet, beat_id)
            info(f"rangé : {cible.name}")
            faits.append(cible)
    finally:
        # Un navigateur rejoint appartient à l'utilisateur : on le laisse ouvert.
        if not attache:
            driver.quit()
    return faits


# Récupération du clip : la page le sert depuis un CDN signé. On le télécharge
# DANS la page, avec ses propres cookies, plutôt que de rejouer l'URL dehors.
JS_TELECHARGER = """
const cb = arguments[arguments.length - 1];
fetch(arguments[0]).then(r => r.blob()).then(b => {
  const fr = new FileReader();
  fr.onloadend = () => cb(fr.result);
  fr.readAsDataURL(b);
}).catch(e => cb("ERREUR:" + e));
"""


def _sources_video(driver) -> list[str]:
    from selenium.webdriver.common.by import By
    vues, sortie = set(), []
    for v in driver.find_elements(By.TAG_NAME, "video"):
        src = v.get_attribute("src") or v.get_attribute("currentSrc") or ""
        if src and src not in vues:
            vues.add(src)
            sortie.append(src)
    return sortie


def _validation_en_attente(driver, libelles: list[str]) -> bool:
    """Une décision de dépense attend-elle dans la page ?

    On cherche les BOUTONS, pas la phrase : le studio garde son message dans
    l'historique de la conversation longtemps après que tu as tranché.
    """
    from selenium.webdriver.common.by import By

    for libelle in libelles:
        for bouton in driver.find_elements(By.XPATH, f"//button[contains(., '{libelle}')]"):
            try:
                if bouton.is_displayed():
                    return True
            except Exception:
                continue
    return False


def _sources_images(driver) -> list[str]:
    """Images du studio, directement lisibles dans la page.

    Les vidéos d'un studio comme Flow ne s'exposent qu'une fois ouvertes, mais
    ses images sont déjà là, en 9:16 et en meilleure définition. Le montage sait
    les animer : autant récolter des images et leur donner le mouvement nous-mêmes.
    """
    from selenium.webdriver.common.by import By

    vues, sortie = set(), []
    for img in driver.find_elements(By.TAG_NAME, "img"):
        src = img.get_attribute("src") or ""
        if "/image/" in src and "flow-content" in src and src not in vues:
            vues.add(src)
            sortie.append(src)
    return sortie


def _vignettes(driver) -> list:
    """Vignettes de médias visibles dans la grille du projet."""
    from selenium.webdriver.common.by import By

    return [i for i in driver.find_elements(By.TAG_NAME, "img")
            if "flow-content" in (i.get_attribute("src") or "") and i.is_displayed()]


def _sources_par_vignettes(driver, maximum: int = 12) -> list[str]:
    """Ouvre les clips un à un pour lire leur adresse.

    Certains studios n'exposent que des vignettes : la vidéo n'existe dans la
    page qu'une fois le clip ouvert, et son adresse est signée pour ce chemin
    précis — impossible de la deviner depuis la vignette. Il faut donc ouvrir.
    Le double-clic est ce qui déclenche l'ouverture ; un simple clic ne fait rien.
    """
    from selenium.webdriver.common.action_chains import ActionChains
    from selenium.webdriver.common.keys import Keys

    vues, sortie = set(), []
    for vignette in _vignettes(driver)[:maximum]:
        try:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", vignette)
            time.sleep(0.6)
            ActionChains(driver).move_to_element(vignette).double_click().perform()
        except Exception:
            continue
        for _ in range(6):
            time.sleep(1.2)
            trouvees = [s for s in _sources_video(driver) if "/video/" in s and s not in vues]
            if trouvees:
                vues.update(trouvees)
                sortie += trouvees
                break
        try:
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
            time.sleep(0.5)
        except Exception:
            pass
    info(f"{len(sortie)} clips ouverts depuis les vignettes")
    return sortie


def _attendre_clips(driver, delai: int, marqueurs: list[str] | None = None,
                    validation: list[str] | None = None,
                    mode: str = "video") -> list[str]:
    """Attend la fin de la génération, puis rend toutes les sources de la page.

    Les URL du CDN sont re-signées à chaque chargement : une source « nouvelle »
    peut très bien être un ancien clip sous une autre adresse. On ne se fie donc
    pas à l'URL pour distinguer les nouveautés — c'est le contenu téléchargé qui
    tranche, par empreinte, dans `recolter`.
    """
    from selenium.webdriver.common.by import By

    marqueurs = marqueurs or ["Génération en cours"]
    fn_sources = _sources_images if mode == "images" else _sources_video

    def texte():
        try:
            return driver.find_element(By.TAG_NAME, "body").text
        except Exception:
            return ""

    def en_cours(t: str) -> bool:
        t_low = t.lower()
        if any(m.lower() in t_low for m in marqueurs):
            return True
        try:
            for btn in driver.find_elements(By.CSS_SELECTOR, "button, [role='button']"):
                if btn.is_displayed():
                    txt = (btn.text or "").strip().lower()
                    aria = (btn.get_attribute("aria-label") or "").strip().lower()
                    if txt == "stop" or any(s in aria for s in ["stop", "arrêter la génération", "annuler la génération"]):
                        return True
        except Exception:
            pass
        return False

    # Certains studios demandent ton accord avant de dépenser des crédits. Le
    # script ne clique JAMAIS sur cette confirmation : c'est une dépense, elle
    # t'appartient. Il attend que tu tranches dans la fenêtre.
    prevenu = False
    nb_depart = len(fn_sources(driver))

    # Attente courte que la génération se lance
    limite = time.time() + 10
    while time.time() < limite and not en_cours(texte()) and len(fn_sources(driver)) == nb_depart:
        time.sleep(1)

    limite = time.time() + delai
    while time.time() < limite:
        courant = texte()
        if validation and _validation_en_attente(driver, validation):
            if mode == "images":
                # En mode images, la demande de validation marque la FIN de ce
                # qui nous intéresse : les images sont prêtes, la suite ne
                # produirait que des vidéos, facturées. On s'arrête ici.
                info("images prêtes — la génération vidéo n'est pas lancée")
                time.sleep(1)
                return fn_sources(driver)
            if not prevenu:
                ligne = next((l for l in courant.split("\n")
                              if "crédit" in l.lower() or "voulez-vous" in l.lower()),
                             "une confirmation est demandée")
                avertir(ligne.strip()[:140])
                avertir("Le script ne valide pas une dépense à ta place : "
                        "approuve ou refuse dans la fenêtre, j'attends.")
                prevenu = True
            time.sleep(4)
            continue
        if not en_cours(courant):
            # Les variantes arrivent : on attend que leur nombre se stabilise
            stable, precedent = 0, -1
            while stable < 2:
                combien = len(fn_sources(driver))
                if combien > nb_depart and combien == precedent and not en_cours(texte()):
                    stable += 1
                elif combien > nb_depart:
                    stable, precedent = 0, combien
                time.sleep(2)
                if stable >= 2:
                    return fn_sources(driver)
            return fn_sources(driver)
        time.sleep(2)
    raise Echec(f"Génération toujours en cours après {delai}s.")


def _telecharger(driver, src: str, cible: Path) -> Path:
    import base64
    driver.set_script_timeout(240)
    data = driver.execute_async_script(JS_TELECHARGER, src)
    if not data or str(data).startswith("ERREUR"):
        raise Echec(f"Téléchargement refusé : {str(data)[:120]}")
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(base64.b64decode(data.split(",", 1)[1]))
    return cible


# ── Vibes : suivre les cartes de la galerie ──────────────────────────────────
#
# Méthode reprise de l'extension Vibes Automation, observée sur la vraie page :
# chaque variante est une carte. En cours, elle n'a pas de vidéo et affiche le
# prompt ; refusée, elle dit « Couldn't generate » ; finie, elle a une vidéo.
# On ne lit plus le texte de toute la page — qui gardait les erreurs des essais
# précédents et faisait renvoyer un prompt pendant que le premier tournait.

SONDE_CARTES = """
  const r = {videos: [], refus: 0, quota: 0, attente: 0};
  for (const c of document.querySelectorAll(arguments[0])) {
    const b = c.getBoundingClientRect();
    if (b.width < 60 || b.height < 60) continue;
    const v = c.querySelector('video');
    const t = (c.innerText || '').trim().toLowerCase();
    if (v && v.src) { r.videos.push(v.src); continue; }
    if (/couldn.t generate|could not be generated|impossible de générer|try a different prompt/.test(t)) {
      r.refus++;
      continue;
    }
    const aErreur = c.querySelector("svg path[d^='M18.88 11.882'], div[class*='error'] svg, [data-error='true']");
    if (/too many requests|rate limit|rate_limit|trop de requêtes|trop de demandes|patienter avant de générer|veuillez patienter|atteint votre limite|réessayer plus tard|quota exceeded|limit reached|429/i.test(t) || aErreur) {
      r.quota++;
      continue;
    }
    // Une carte « en cours » a un indicateur visible : un spinner, une barre
    // de progression, ou un mot annonçant la génération. Une carte sans rien
    // de tout ça (texte vide, résidu de rendu) n'est pas comptée — sinon une
    // carte fantôme bloque la boucle d'attente pour toujours.
    const aSpinner = c.querySelector('[role=progressbar], svg circle, [class*=spin], [class*=loading], [class*=skeleton]');
    const motCle = /g[ée]n[ée]r|loading|processing|%/.test(t);
    if (aSpinner || motCle) r.attente++;
  }
  return r;
"""


def _sonder(driver, site: dict) -> dict:
    return driver.execute_script(SONDE_CARTES, site.get("carte", "div.group"))


def _chemin(url: str) -> str:
    """L'identité d'une vidéo : son chemin, sans la signature du CDN qui change."""
    return (url or "").split("?")[0]


def _generer_par_cartes(driver, site: dict, prompt: str) -> list[str]:
    """Envoie UN prompt, attend SA génération, rend SES vidéos — et rien d'autre."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys

    delai = site.get("delai_generation", 900)

    # 1. Une seule génération à la fois : si une précédente tourne encore,
    #    on attend qu'elle finisse au lieu d'empiler un second prompt.
    limite = time.time() + 600
    while _sonder(driver, site)["attente"] and time.time() < limite:
        info("une génération précédente est encore en cours — j'attends…")
        time.sleep(15)

    avant = _sonder(driver, site)
    deja = {_chemin(v) for v in avant["videos"]}

    # 2. Saisie comme au clavier, puis Entrée.
    champ = driver.find_element(By.CSS_SELECTOR, site["invite"])
    champ.click()
    time.sleep(0.4)
    driver.execute_script(
        "arguments[0].focus(); document.execCommand('selectAll');"
        "document.execCommand('insertText', false, arguments[1]);", champ, prompt)
    time.sleep(1)
    recu = driver.execute_script("return (arguments[0].innerText||'').length", champ)
    if recu < 0.9 * len(prompt):
        raise Echec(f"Le champ n'a reçu que {recu}/{len(prompt)} caractères.")
    champ.send_keys(Keys.ENTER)
    info("prompt envoyé")
    time.sleep(5)
    if driver.execute_script("return (arguments[0].innerText||'').length", champ) > 20:
        # Entrée n'a pas pris : on passe par le bouton d'envoi.
        for b in driver.find_elements(By.CSS_SELECTOR, site.get("bouton_envoi", "button")):
            if b.is_displayed() and b.is_enabled():
                driver.execute_script("arguments[0].click();", b)
                break

    # 3. La génération doit démarrer : une carte en attente, ou déjà un résultat.
    debut = time.time()
    while time.time() - debut < 90:
        s = _sonder(driver, site)
        refus_page = _refus_affiche(driver)
        if s["quota"] > avant["quota"] or refus_page == "quota":
            raise Echec("QUOTA : le studio refuse de nouvelles générations "
                        "pour l'instant (« too many requests »).")
        if s["refus"] > avant["refus"] or refus_page == "prompt":
            raise Echec("PROMPT REFUSÉ : le studio n'a pas voulu de ce prompt "
                        "(« couldn't generate »). Reformule le plan.")
        if (s["attente"] > avant["attente"] or len(s["videos"]) > len(avant["videos"])):
            break
        time.sleep(3)
    else:
        raise Echec("La génération n'a pas démarré (aucune carte nouvelle en 90 s).")
    info("génération démarrée")

    # 4. Jusqu'à la fin : plus de carte en attente que ce qu'il y avait avant.
    dernier = -1
    while time.time() - debut < delai:
        s = _sonder(driver, site)
        nouvelles = [v for v in s["videos"] if _chemin(v) not in deja]
        refus_page = _refus_affiche(driver)
        if s["quota"] > avant["quota"] or refus_page == "quota":
            raise Echec("QUOTA : le studio refuse de nouvelles générations "
                        "pour l'instant (« too many requests »).")
        if s["attente"] <= avant["attente"]:
            if nouvelles:
                time.sleep(6)           # les dernières sources se posent
                s = _sonder(driver, site)
                nouvelles = [v for v in s["videos"] if _chemin(v) not in deja]
                info(f"{len(nouvelles)} vidéo(s) générée(s) en {time.time() - debut:.0f}s")
                return nouvelles
            if s["refus"] > avant["refus"] or refus_page == "prompt":
                raise Echec("PROMPT REFUSÉ : le studio n'a pas voulu de ce prompt "
                            "(« couldn't generate »). Reformule le plan.")
        if len(nouvelles) != dernier:
            info(f"  {len(nouvelles)} prête(s), {s['attente'] - avant['attente']} en cours "
                 f"— {time.time() - debut:.0f}s")
            dernier = len(nouvelles)
        time.sleep(4)
    s = _sonder(driver, site)
    nouvelles = [v for v in s["videos"] if _chemin(v) not in deja]
    if nouvelles:
        avertir(f"délai atteint : je garde les {len(nouvelles)} vidéo(s) déjà prêtes")
        return nouvelles
    raise Echec(f"Génération toujours en cours après {delai}s.")


def recolter(driver, site: dict, prompt: str, dossier: Path, prefixe: str,
             connus: set[str] | None = None) -> tuple[list[Path], set[str]]:
    """Envoie un prompt, attend les variantes, et télécharge celles qui sont neuves.

    Le choix entre variantes reste un jugement : le module les rapporte, il ne
    décide pas à ta place.
    """
    import hashlib

    connus = set(connus or ())
    if site.get("detection") == "cartes":
        sources = _generer_par_cartes(driver, site, prompt)
    else:
        _soumettre(driver, site, prompt)
        sources = _attendre_clips(driver, site.get("delai_generation", 900),
                                  site.get("marqueurs_attente"),
                                  site.get("boutons_validation"),
                                  site.get("recolte", "video"))
    if site.get("detection") == "cartes":
        pass
    elif site.get("recolte") == "images":
        sources = _sources_images(driver)
        info(f"{len(sources)} images disponibles dans la page")
    elif site.get("recolte") == "vignettes":
        sources = _sources_par_vignettes(driver)
    dossier.mkdir(parents=True, exist_ok=True)
    extension = site.get("extension", ".mp4")
    fichiers, temporaire = [], dossier / f"_tampon{extension}"
    # La numérotation reprend APRÈS les variantes déjà là : repartir de zéro
    # écrasait celles de la récolte précédente, qu'on avait peut-être retenues.
    rang = 0
    for ancienne in dossier.glob(f"{prefixe}_*{extension}"):
        suffixe = ancienne.stem.rsplit("_", 1)[-1]
        if suffixe.isdigit():
            rang = max(rang, int(suffixe) + 1)
    for src in sources:
        try:
            _telecharger(driver, src, temporaire)
        except Echec as e:
            avertir(str(e))
            continue
        empreinte = hashlib.sha256(temporaire.read_bytes()).hexdigest()
        if empreinte in connus:
            continue           # déjà vu : ancien clip re-signé par le CDN
        connus.add(empreinte)
        cible = dossier / f"{prefixe}_{rang}{extension}"
        rang += 1
        temporaire.replace(cible)
        info(f"  {cible.name} — {cible.stat().st_size / 1e6:.1f} Mo")
        fichiers.append(cible)
    temporaire.unlink(missing_ok=True)
    if not fichiers:
        # Le studio dit souvent pourquoi, en toutes lettres, sur ses cartes.
        # Sans ça on renvoyait « aucune variante » pour trois causes opposées.
        motif = _refus_affiche(driver)
        if motif == "quota":
            raise Echec("QUOTA : le studio refuse de nouvelles générations "
                        "pour l'instant (« too many requests »).")
        if motif == "prompt":
            raise Echec("PROMPT REFUSÉ : le studio n'a pas voulu de ce prompt "
                        "(« couldn't generate »). Le réessayer tel quel ne "
                        "changera rien — reformule le plan.")
        raise Echec("Aucune variante nouvelle — la génération a-t-elle abouti ?")
    info(f"{len(fichiers)} variantes nouvelles")
    return fichiers, connus


def _soumettre(driver, site: dict, prompt: str) -> None:
    """Écrit le prompt et lance la génération.

    Le champ de Flow est un éditeur riche (ProseMirror) : il ignore une
    affectation de valeur et n'écoute que de vraies frappes clavier. D'où le
    clic puis `send_keys`, plutôt qu'un `execute_script`.
    """
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    attente = WebDriverWait(driver, navigateur.ATTENTE_DEFAUT)
    champ = attente.until(EC.element_to_be_clickable((By.CSS_SELECTOR, site["invite"])))
    champ.click()
    time.sleep(0.3)
    champ.send_keys(Keys.COMMAND, "a")
    champ.send_keys(Keys.DELETE)
    time.sleep(0.2)
    champ.send_keys(prompt)
    time.sleep(0.8)
    # Dans ProseMirror / Google Flow, l'appui sur Entrée déclenche la génération
    champ.send_keys(Keys.ENTER)
    time.sleep(0.5)
    # Tenter également de cliquer sur le bouton d'envoi s'il est encore présent
    try:
        selecteurs_envoyer = [
            site.get("envoyer"),
            "button.generate-icon-button",
            "button[aria-label*='génération' i]",
            "button[aria-label*='generate' i]",
            "button[type='submit']",
        ]
        for sel in selecteurs_envoyer:
            if not sel:
                continue
            for b in driver.find_elements(By.CSS_SELECTOR, sel):
                if b.is_displayed():
                    driver.execute_script("arguments[0].click();", b)
                    break
    except Exception:
        pass
    info("prompt envoyé")
