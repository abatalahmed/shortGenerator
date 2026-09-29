"""Interface web locale.

Le pipeline lit et écrit des fichiers et appelle ffmpeg : l'interface tourne donc
sur la machine, en http://127.0.0.1:8765, et non sur une page distante.

Serveur volontairement en bibliothèque standard : la seule dépendance du projet
reste Pillow.
"""
from __future__ import annotations

import io
import json
import mimetypes
import re
import subprocess
import threading
import time
import traceback
import uuid
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import (assemble, attribution, chant, comfyui, formats, generation, idees,
               navigateur, precision, publish, reglages, script_gen, taches,
               tournage, traduction, transcript, visuals, voice)
from .config import (CADRE_DEFAUT, CADRES, DUREE_CIBLE_S, EFFORT_CLI, MOTEUR_VOIX,
                     PROJETS, RACINE, VITESSE_EDGE)
from .utils import (Echec, avertir, bip, charger_script, duree_ou_none, ecrire_script,
                    etape, info)

WEB = RACINE / "web"
TAILLE_MAX = 512 * 1024 * 1024  # 512 Mo par envoi

# ── Tâches de fond ───────────────────────────────────────────────────────────

_taches: dict[str, dict] = {}
_verrou = threading.Lock()


class _Journal(io.TextIOBase):
    """Redirige les print() du pipeline vers le journal d'une tâche."""

    def __init__(self, tache_id: str):
        self.id = tache_id
        self.tampon = ""

    def write(self, texte: str) -> int:
        self.tampon += texte
        while "\n" in self.tampon:
            ligne, self.tampon = self.tampon.split("\n", 1)
            with _verrou:
                _taches[self.id]["lignes"].append(ligne.rstrip())
        return len(texte)


# Les drapeaux d'arrêt, hors des tâches : celles-ci voyagent en JSON.
_arrets: dict[str, threading.Event] = {}


def lancer(libelle: str, fonction, slug: str | None = None) -> str:
    """Démarre une tâche de fond ; une seule à la fois par projet."""
    if slug and _occupe(slug):
        raise Echec("Une tâche tourne déjà sur ce projet.")
    tid = uuid.uuid4().hex[:12]
    with _verrou:
        _taches[tid] = {"libelle": libelle, "etat": "en cours", "lignes": [],
                        "resultat": None, "slug": slug, "debut": time.time()}

    def _executer():
        journal = _Journal(tid)
        # Le drapeau d'arrêt vit À CÔTÉ de la tâche, jamais dedans : la tâche
        # part en JSON vers l'interface, et un objet Event n'est pas
        # sérialisable — le journal devenait illisible.
        with _verrou:
            _arrets[tid] = taches.inscrire()
        try:
            # stderr aussi : `avertir` y écrit, et sans ça l'interface perdait
            # tous les avertissements du pipeline — musique manquante, plan
            # douteux, durée qui dérive. Ils n'apparaissaient qu'au terminal.
            with redirect_stdout(journal), redirect_stderr(journal):
                resultat = fonction()
            with _verrou:
                _taches[tid]["etat"] = "fini"
                _taches[tid]["resultat"] = resultat
            bip("succes")
        except taches.Arret:
            # Un arrêt demandé n'est pas une panne : on le dit comme tel.
            with _verrou:
                _taches[tid]["etat"] = "arrêté"
                _taches[tid]["lignes"].append("■ arrêté à ta demande")
        except Echec as e:
            with _verrou:
                _taches[tid]["etat"] = "échec"
                _taches[tid]["lignes"].append(f"✖ {e}")
            bip("erreur")
        except Exception:
            with _verrou:
                _taches[tid]["etat"] = "échec"
                _taches[tid]["lignes"] += traceback.format_exc().splitlines()[-4:]
            bip("erreur")

        finally:
            taches.retirer()
            with _verrou:
                _arrets.pop(tid, None)

    threading.Thread(target=_executer, daemon=True).start()
    return tid


def taches_en_cours(slug: str | None = None) -> list[dict]:
    """Ce qui tourne en ce moment, pour l'afficher et pouvoir l'arrêter."""
    with _verrou:
        res = []
        for tid, t in _taches.items():
            if t["etat"] == "en cours" and (slug is None or t.get("slug") == slug):
                lignes = t.get("lignes", [])
                bloque = any("🚫 BLOQUÉ" in l for l in lignes[-10:])
                derniere = lignes[-1] if lignes else ""
                res.append({
                    "id": tid, "libelle": t["libelle"], "slug": t.get("slug"),
                    "depuis": round(time.time() - t["debut"]),
                    "bloque": bloque,
                    "derniere_ligne": derniere,
                    "arret_demande": bool(tid in _arrets and _arrets[tid].is_set())
                })
        return res


def demander_arret(tid: str) -> bool:
    """Lève le drapeau : la tâche s'arrêtera à la prochaine étape."""
    with _verrou:
        tache = _taches.get(tid)
        if not tache or tache["etat"] != "en cours":
            return False
        evenement = _arrets.get(tid)
    if evenement:
        evenement.set()
        with _verrou:
            _taches[tid]["lignes"].append("■ arrêt demandé — fin de l'étape en cours…")
        return True
    return False


# ── Vues ─────────────────────────────────────────────────────────────────────

def _occupe(slug: str) -> bool:
    with _verrou:
        return any(t["etat"] == "en cours" and t.get("slug") == slug for t in _taches.values())


def _publication(script: dict, format_: dict, exports: list) -> dict:
    """Ce qu'il faut coller au moment de publier, plateforme par plateforme.

    TikTok n'a qu'un champ de légende où les hashtags vivent avec le texte ;
    YouTube sépare titre, description et hashtags, et ses trois premiers
    hashtags s'affichent au-dessus du titre. Préparer les deux évite de
    recomposer à la main dans l'interface de chaque site.
    """
    seo = script.get("seo") or {}
    hashtags = script.get("hashtags") or []
    legende = (script.get("legende") or "").strip()
    etiquette = format_.get("etiquette_ia", "")

    tiktok = legende
    if hashtags:
        tiktok = (tiktok + "\n\n" + " ".join(hashtags)).strip()

    return {
        "tiktok": {
            "legende": tiktok,
            "rappels": [
                "Active l'étiquette « contenu généré par IA » dans l'application.",
                "Un son tendance ajouté DANS TikTok au moment de publier pèse plus "
                "sur la distribution que la musique incrustée.",
                "Publie entre 12h-14h ou 19h-21h.",
            ],
        },
        "youtube": {
            "titre": (seo.get("titre_publication") or script.get("titre", ""))[:100],
            "description": (seo.get("description") or legende).strip(),
            "hashtags": hashtags[:3],
            "couverture": seo.get("texte_couverture", ""),
            "rappels": [
                "Les trois premiers hashtags s'affichent au-dessus du titre.",
                "Coche « contenu synthétique » dans les paramètres de la vidéo.",
            ],
        },
        "mot_cle": seo.get("mot_cle_principal", ""),
        "requetes": seo.get("requetes") or [],
        "etiquette_ia": etiquette,
        "fichiers": [{"nom": f.name,
                      "url": f"/media/{script.get('slug', '')}/out/{f.name}",
                      "mo": round(f.stat().st_size / 1e6, 1)}
                     for f in exports],
    }


def _etat_projet(slug: str) -> dict:
    projet = PROJETS / slug
    script = charger_script(slug)
    synthetiques = voice.beats_synthetiques(projet)
    variantes: dict[str, list[str]] = {}
    for f in sorted(x for x in (projet / "variantes").glob("*")
                    if x.suffix.lower() in (".mp4", ".jpg", ".png", ".webp")):
        variantes.setdefault(f.stem.rsplit("_", 1)[0], []).append(f.name)
    try:
        prompts_dict = dict(generation._prompts(projet, script))
    except Exception:
        prompts_dict = {}
    beats = []
    for beat in script["beats"]:
        audio = voice.chemin(projet, beat["id"])
        src = visuals.source(projet, beat["id"])
        d_audio = duree_ou_none(audio)
        beats.append({
            **beat,
            "prompt_ia": prompts_dict.get(beat["id"], ""),
            "audio": f"{d_audio:.1f}s" if d_audio else None,
            "audio_synthetique": beat["id"] in synthetiques,
            "variante_retenue": beat.get("variante"),
            "variantes": [{"nom": n, "url": f"/media/{slug}/variantes/{n}"}
                          for n in variantes.get(beat["id"], [])],
            "visuel_fichier": src.name if src else None,
            "visuel_url": f"/media/{slug}/visuels/{src.name}" if src else None,
        })
    # Les exports ne portent plus forcément le slug : une chaîne à catégories
    # les nomme d'après sa rotation, et un même projet peut sortir en 9:16 et
    # en 16:9. On prend donc ce qui est réellement dans out/, le plus récent
    # d'abord, au lieu de deviner un nom.
    exports = sorted((f for f in (projet / "out").glob("*.mp4")),
                     key=lambda f: f.stat().st_mtime, reverse=True)
    sortie = exports[0] if exports else projet / "out" / f"{slug}.mp4"
    # Pendant un montage le MP4 est en cours d'écriture : illisible, donc masqué.
    d_video = None if _occupe(slug) else duree_ou_none(sortie)
    fiche = projet / "tournage.md"
    etapes = {
        "script": True,
        "tournage": fiche.exists(),
        "plans": any(b["visuel_fichier"] for b in beats),
        "voix": all(b["audio"] for b in beats),
        "montage": bool(d_video),
    }
    format_projet = formats.charger(script.get("format"))
    chantable = bool(format_projet.get("chantable"))
    return {
        "etapes": etapes,
        "chantable": chantable,
        "chant": (PROJETS / slug / "chant" / "brut.mp3").exists(),
        "format_nom": format_projet.get("nom"),
        "langue": script.get("langue", "fr-FR"),
        "traduit_de": script.get("traduit_de"),
        "traductions": sorted(
            d.name for d in PROJETS.iterdir()
            if d.is_dir() and (d / "script.json").exists() and d.name != slug
            and json.loads((d / "script.json").read_text(encoding="utf-8"))
            .get("traduit_de") == slug),
        "tournage": f"/media/{slug}/tournage.md" if fiche.exists() else None,
        "slug": slug,
        "titre": script.get("titre", slug),
        "angle": script.get("angle"),
        "accroche_ecran": script.get("accroche_ecran", ""),
        "legende": script.get("legende", ""),
        "hashtags": script.get("hashtags", []),
        "a_verifier": script.get("a_verifier", []),
        "beats": beats,
        "studios": script.get("studios", {}),
        "apercu_synthetique": bool(synthetiques),
        "occupe": _occupe(slug),
        "video": f"/media/{slug}/out/{sortie.name}" if d_video else None,
        "publication": _publication({**script, "slug": slug}, format_projet,
                                    exports) if d_video else None,
        "duree_video": f"{d_video:.1f}" if d_video else None,
    }


def _liste() -> list[dict]:
    if not PROJETS.exists():
        return []
    out = []
    for d in sorted((p for p in PROJETS.iterdir() if p.is_dir()),
                    key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            script = charger_script(d.name)
        except Echec:
            continue
        out.append({
            "slug": d.name,
            "titre": script.get("titre", d.name),
            "langue": script.get("langue", "fr-FR"),
            "traduit_de": script.get("traduit_de"),
            "monte": (d / "out" / f"{d.name}.mp4").exists(),
            "voix": sum(1 for b in script["beats"] if voice.chemin(d, b["id"]).exists()),
            "beats": len(script["beats"]),
        })
    return out


def _enregistrer_script(slug: str, modifs: dict) -> dict:
    script = charger_script(slug)
    for champ in ("titre", "accroche_ecran", "legende"):
        if champ in modifs:
            script[champ] = modifs[champ]
    if "hashtags" in modifs:
        script["hashtags"] = [h for h in modifs["hashtags"] if h.strip()]
    if "beats" in modifs:
        par_id = {b["id"]: b for b in script["beats"]}
        for maj in modifs["beats"]:
            if maj["id"] in par_id:
                par_id[maj["id"]].update(
                    {k: v for k, v in maj.items() if k in ("texte", "texte_ecran", "visuel")})
    ecrire_script(slug, script)
    return _etat_projet(slug)


def _monter(slug: str):
    projet = PROJETS / slug
    script = charger_script(slug)
    video = assemble.monter(slug, projet, script)
    publish.fiche(slug, projet, script, video)
    # Le journal doit se refermer sur une ligne conclusive : sans elle il
    # s'arrêtait sur la fiche de publication, ce qui se lit comme un plantage.
    etape("Terminé")
    info(video.name)
    if voice.est_apercu(projet):
        avertir("Montage fait avec la voix de synthèse : c'est un brouillon, "
                "pas une publication.")
    return f"/media/{slug}/out/{video.name}"


# ── Serveur HTTP ─────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "tokscript"

    def log_message(self, format: str, *args) -> None:
        pass  # silence : le journal utile est celui des tâches

    # -- helpers ---------------------------------------------------------

    def _json(self, donnees, code: int = 200):
        corps = json.dumps(donnees, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def _erreur(self, message: str, code: int = 400):
        self._json({"erreur": message}, code)

    def _fichier(self, chemin: Path):
        if not chemin.is_file():
            return self._erreur("introuvable", 404)
        type_mime = mimetypes.guess_type(chemin.name)[0] or "application/octet-stream"
        # Sans charset, le navigateur lit nos fichiers texte en latin-1 et les
        # accents deviennent illisibles. Tout ce qu'on écrit est en UTF-8.
        if type_mime.startswith("text/") or type_mime in ("application/json",):
            type_mime += "; charset=utf-8"
        donnees = chemin.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", type_mime)
        self.send_header("Content-Length", str(len(donnees)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(donnees)

    def _corps(self) -> bytes:
        taille = int(self.headers.get("Content-Length") or 0)
        if taille > TAILLE_MAX:
            raise Echec("Fichier trop volumineux (512 Mo maximum).")
        return self.rfile.read(taille) if taille else b""

    def _corps_json(self) -> dict:
        brut = self._corps()
        return json.loads(brut.decode("utf-8")) if brut else {}

    @staticmethod
    def _sous_projet(slug: str, *segments: str) -> Path:
        """Résout un chemin en refusant toute sortie du dossier du projet."""
        base = (PROJETS / slug).resolve()
        cible = base.joinpath(*segments).resolve()
        if base != cible and base not in cible.parents:
            raise Echec("Chemin hors du projet.")
        return cible

    # -- routes ----------------------------------------------------------

    def do_GET(self):
        chemin = unquote(urlparse(self.path).path)
        try:
            if chemin in ("/", "/index.html"):
                return self._fichier(WEB / "index.html")
            if chemin == "/api/projets":
                return self._json(_liste())
            if m := re.fullmatch(r"/api/projets/([\w.-]+)", chemin):
                return self._json(_etat_projet(m.group(1)))
            if chemin == "/api/taches":
                return self._json(taches_en_cours())
            if m := re.fullmatch(r"/api/taches/(\w+)", chemin):
                with _verrou:
                    tache = _taches.get(m.group(1))
                    if tache:
                        tache = dict(tache)
                        lignes = tache.get("lignes", [])
                        tache["bloque"] = any("🚫 BLOQUÉ" in l for l in lignes[-10:])
                        tache["derniere_ligne"] = lignes[-1] if lignes else ""
                return self._json(tache) if tache else self._erreur("tâche inconnue", 404)
            if m := re.fullmatch(r"/media/([\w.-]+)/(.+)", chemin):
                return self._fichier(self._sous_projet(m.group(1), *m.group(2).split("/")))
            if m := re.fullmatch(r"/api/sites/(\w+)/statut", chemin):
                nom_site = m.group(1)
                q = parse_qs(urlparse(self.path).query)
                url_projet = q.get("url", [""])[0]
                etat = generation.diagnostic_studio(nom_site, url_projet)
                etat["bloque"] = (etat.get("motif") == "quota")
                return self._json(etat)
            if chemin == "/api/sites":
                liste = [
                    {"cle": "comfyui", "nom": "ComfyUI (Local Apple Silicon — 0 quota)", "port": 8188, "pret": True},
                ]
                liste.extend([
                    {"cle": c, "nom": v.get("nom", c), "port": v.get("port"),
                     "pret": bool(v.get("invite") and v.get("envoyer"))}
                    for c, v in generation.sites().items() if not c.startswith("_")])
                return self._json(liste)
            if chemin == "/api/comfyui/statut":
                return self._json({
                    "en_ligne": comfyui.est_en_ligne(),
                    "checkpoints": comfyui.lister_checkpoints(),
                })
            if chemin == "/api/moteur":
                return self._json({
                    "moteur": reglages.moteur(),
                    "moteurs": [{"cle": c, "nom": n}
                                for c, n in sorted(script_gen.MOTEURS.items())]})
            if chemin == "/api/formats":
                fiches = [formats.charger(c) for c in formats.tous()]
                return self._json([
                    {"cle": f["cle"], "nom": f["nom"],
                     "duree_conseillee": f.get("duree_conseillee", DUREE_CIBLE_S),
                     "theme_idees": f.get("theme_idees", ""),
                     "bilingue": bool(f.get("bilingue"))}
                    for f in fiches])
            if chemin == "/api/idees":
                return self._json(idees.charger())
            if chemin == "/api/prompt-idees":
                q = parse_qs(urlparse(self.path).query)
                return self._json({"prompt": idees.prompt_complet(
                    q.get("theme", [""])[0], int(q.get("nombre", ["8"])[0]),
                    q.get("format", [""])[0] or None)})
            if m := re.fullmatch(r"/api/prompt-tournage/([\w.-]+)", chemin):
                slug = m.group(1)
                return self._json({"prompt": tournage.prompt_complet(
                    PROJETS / slug, charger_script(slug))})
            if chemin == "/api/prompt":
                q = parse_qs(urlparse(self.path).query)
                sujet = (q.get("sujet", [""])[0]).strip()
                if not sujet:
                    raise Echec("Indique un sujet.")
                return self._json({"prompt": script_gen.prompt_complet(
                    sujet, q.get("angle", [""])[0] or None, q.get("notes", [""])[0],
                    int(q.get("duree", [str(DUREE_CIBLE_S)])[0]))})
            if chemin == "/api/sujets":
                f = RACINE / "data" / "sujets.md"
                return self._json({"markdown": f.read_text(encoding="utf-8") if f.exists() else ""})
            self._erreur("route inconnue", 404)
        except Echec as e:
            self._erreur(str(e))
        except Exception as e:
            self._erreur(f"{type(e).__name__}: {e}", 500)

    def do_POST(self):
        chemin = unquote(urlparse(self.path).path)
        try:
            if chemin == "/api/projets":
                d = self._corps_json()
                sujet = (d.get("sujet") or "").strip()
                if not sujet:
                    raise Echec("Indique un sujet.")
                vide = bool(d.get("vide"))
                cadre = d.get("cadre") or CADRE_DEFAUT

                def ecrire_avec_cadre():
                    # Le cadre s'écrit dans le projet dès sa naissance : les
                    # prompts visuels le réclameront, le montage s'y tiendra.
                    slug_cree, script_cree = script_gen.creer_projet(
                        sujet, d.get("angle") or None, d.get("notes", ""), vide,
                        d.get("modele") or "", d.get("effort") or EFFORT_CLI,
                        int(d.get("duree") or DUREE_CIBLE_S), d.get("format") or None,
                        d.get("cta") or None)
                    if cadre != CADRE_DEFAUT:
                        script_cree["cadre"] = cadre
                        ecrire_script(slug_cree, script_cree)
                        info(f"cadre : {cadre}")
                    return slug_cree

                tid = lancer(f"script · {sujet}", ecrire_avec_cadre)
                return self._json({"tache": tid})

            if chemin == "/api/transcript-texte":
                d = self._corps_json()
                texte = d.get("texte") or ""
                duree = int(d.get("duree") or DUREE_CIBLE_S)
                format_ = d.get("format") or None
                if len(texte.strip()) < 80:
                    raise Echec("Transcript trop court.")
                return self._json({"tache": lancer(
                    "transcript collé",
                    lambda: transcript.creer_projet(texte, duree, format_)[0])})

            if chemin == "/api/transcript":
                nom = self.headers.get("X-Nom-Fichier", "transcript.txt")
                duree = int(self.headers.get("X-Duree") or DUREE_CIBLE_S)
                format_ = self.headers.get("X-Format") or None
                donnees = self._corps()
                if not donnees:
                    raise Echec("Transcript vide.")
                suffixe = Path(nom).suffix.lower() or ".txt"
                if suffixe not in transcript.EXTENSIONS:
                    raise Echec(f"Format non géré : {suffixe}")
                fichier = RACINE / "data" / f"_transcript{suffixe}"
                fichier.write_bytes(donnees)
                return self._json({"tache": lancer(
                    f"transcript · {nom}",
                    lambda: transcript.creer_projet(fichier, duree, format_)[0])})

            if chemin == "/api/bip":
                genre = self._corps_json().get("genre", "succes")
                bip(genre)
                return self._json({"ok": True, "genre": genre})

            if chemin == "/api/comfyui/demarrer":
                comfyui.lancer_serveur()
                return self._json({
                    "en_ligne": comfyui.est_en_ligne(),
                    "checkpoints": comfyui.lister_checkpoints(),
                })

            if chemin == "/api/moteur":
                d = self._corps_json()
                return self._json({"moteur": reglages.definir_moteur(d.get("moteur", ""))})

            if chemin == "/api/idees":
                d = self._corps_json()
                return self._json({"tache": lancer(
                    "idées",
                    lambda: idees.proposer(d.get("theme", ""), int(d.get("nombre") or 8),
                                           d.get("modele") or "", EFFORT_CLI,
                                           d.get("format") or None))})

            if chemin == "/api/idees/depuis-reponse":
                return self._json(idees.depuis_reponse(self._corps_json().get("reponse", "")))

            if chemin == "/api/idees/prendre":
                d = self._corps_json()
                liste = idees.charger()
                rang = int(d.get("index") or 0)
                if not 1 <= rang <= len(liste):
                    raise Echec("Idée introuvable.")
                idee = liste[rang - 1]
                return self._json({"tache": lancer(
                    f"script · {idee['sujet']}",
                    lambda: script_gen.creer_projet(
                        idee["sujet"], idee.get("angle"),
                        f"Hook suggéré : {idee.get('hook', '')}", False,
                        d.get("modele") or "", EFFORT_CLI,
                        int(d.get("duree") or DUREE_CIBLE_S),
                        d.get("format") or None)[0])})

            if chemin == "/api/navigateur":
                d = self._corps_json()
                site = d.get("site") or "vibes"
                slug = d.get("slug")
                site_cfg = generation._site(site)
                script = None
                url_projet = None
                if slug:
                    try:
                        script = charger_script(slug)
                        url_projet = script.get("studios", {}).get(site)
                    except Exception:
                        pass

                generation.ouvrir_navigateur(site, url_initiale=url_projet)

                # Si aucun projet n'est associé à cette vidéo, le créer 100% automatiquement
                if slug and script and not url_projet:
                    try:
                        time.sleep(1.5)
                        driver = navigateur.attacher(site_cfg.get("port", navigateur.PORT_DEBOGAGE))
                        url_projet = generation.creer_projet_studio(driver, site_cfg, site, slug, script)
                    except Exception as err:
                        info(f"Création automatique du studio : {err}")
                elif url_projet:
                    try:
                        driver = navigateur.attacher(site_cfg.get("port", navigateur.PORT_DEBOGAGE))
                        if url_projet not in driver.current_url:
                            driver.get(url_projet)
                    except Exception:
                        pass

                studios = script.get("studios", {}) if script else {}
                return self._json({"ouvert": True, "site": site, "url": url_projet, "studios": studios})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/variantes", chemin):
                slug = m.group(1)
                d = self._corps_json()
                site = d.get("site") or "vibes"
                beats = d.get("beats") or None
                if site == "comfyui":
                    mode = d.get("mode") or ("video" if d.get("video") else "image")
                    ecraser = bool(d.get("ecraser")) or (beats is not None)
                    def generer_comfy():
                        return comfyui.generer_projet(
                            slug,
                            mode=mode,
                            checkpoint=d.get("checkpoint") or None,
                            ecraser=ecraser,
                            beats_cibles=beats,
                        )
                    return self._json({"tache": lancer(
                        f"génération ComfyUI ({mode}) · {slug}", generer_comfy, slug)})

                def generer_puis_attribuer():
                    # D'abord placer ce qui existe déjà : une génération
                    # interrompue laisse des variantes exploitables.
                    if not beats:
                        try:
                            attribution.attribuer(PROJETS / slug, charger_script(slug))
                        except Echec as e:
                            info(str(e))
                    recolte = generation.recolter_projet(
                        PROJETS / slug, charger_script(slug), site, beats)
                    # Les variantes portent le nom du beat demandé, pas celui
                    # qu'elles servent : on vérifie avant de ranger. Quand on
                    # régénère des beats précis, l'attribution se limite à
                    # eux — sinon les nouvelles variantes finissaient sur le
                    # premier beat qui manquait d'image, pas sur celui demandé.
                    attribution.attribuer(PROJETS / slug, charger_script(slug),
                                          beats=beats)
                    return recolte

                return self._json({"tache": lancer(
                    f"génération · {slug}", generer_puis_attribuer, slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/attribuer", chemin):
                slug = m.group(1)
                # Le corps se lit ici, pas dans la tâche : elle s'exécute après
                # la fin de la requête, la socket n'est plus lisible.
                tout = bool(self._corps_json().get("tout"))
                return self._json({"tache": lancer(
                    f"attribution · {slug}",
                    lambda: attribution.attribuer(PROJETS / slug, charger_script(slug),
                                                  tout=tout),
                    slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/beats/([\w.-]+)/choisir", chemin):
                slug, beat = m.groups()
                generation.installer(PROJETS / slug, beat,
                                     self._corps_json().get("variante", ""))
                return self._json(_etat_projet(slug))

            if m := re.fullmatch(r"/api/taches/(\w+)/arreter", chemin):
                tid = m.group(1)
                try:
                    comfyui.interrompre()
                except Exception:
                    pass
                if not demander_arret(tid):
                    raise Echec("Cette tâche n'est plus en cours.")
                return self._json({"arret": tid})

            if chemin == "/api/comfyui/interrompre":
                comfyui.interrompre()
                return self._json({"ok": True})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/reveler", chemin):
                slug = m.group(1)
                nom = (self._corps_json().get("fichier") or "").strip()
                # `_sous_projet` refuse toute sortie du dossier : un nom de
                # fichier venu de la page ne doit pas pouvoir désigner /etc.
                cible = (self._sous_projet(slug, "out", nom) if nom
                         else self._sous_projet(slug, "out"))
                if not cible.exists():
                    raise Echec(f"Introuvable : {cible.name}")
                subprocess.run(["open", "-R", str(cible)], check=False)
                return self._json({"revele": cible.name})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/studio", chemin):
                slug = m.group(1)
                d = self._corps_json()
                site = d.get("site") or "vibes"
                url = (d.get("url") or "").strip()
                script = charger_script(slug)
                studios = script.setdefault("studios", {})
                if url:
                    studios[site] = url
                elif d.get("action") == "supprimer" and site in studios:
                    del studios[site]
                ecrire_script(slug, script)
                return self._json({"slug": slug, "studios": studios})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/studio/lier-onglet", chemin):
                slug = m.group(1)
                d = self._corps_json()
                site_nom = d.get("site") or "vibes"
                site_cfg = generation._site(site_nom)
                driver = navigateur.attacher(site_cfg.get("port", navigateur.PORT_DEBOGAGE))
                cur = driver.current_url.split("?")[0]
                domaine = site_cfg["url"].split("//")[-1].split("/")[0]
                if domaine not in cur:
                    raise Echec(f"L'onglet Chrome actif ({cur}) n'est pas sur {site_cfg['nom']} ({domaine}).")
                script = charger_script(slug)
                studios = script.setdefault("studios", {})
                studios[site_nom] = cur
                ecrire_script(slug, script)
                return self._json({"slug": slug, "studios": studios, "url": cur})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/studio/nouveau", chemin):
                slug = m.group(1)
                d = self._corps_json()
                site_nom = d.get("site") or "vibes"
                def _creer():
                    site_cfg = generation._site(site_nom)
                    generation.ouvrir_navigateur(site_nom)
                    time.sleep(2)
                    driver = navigateur.attacher(site_cfg.get("port", navigateur.PORT_DEBOGAGE))
                    script = charger_script(slug)
                    url = generation.creer_projet_studio(driver, site_cfg, site_nom, slug, script)
                    if not url:
                        raise Echec(f"La création automatique sur {site_cfg['nom']} n'a pas pu être confirmée.")
                    return url
                return self._json({"tache": lancer(
                    f"nouveau projet {site_nom} · {slug}", _creer, slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/traduire", chemin):
                slug = m.group(1)
                langue = self._corps_json().get("langue") or "en-GB"
                return self._json({"tache": lancer(
                    f"traduction {langue} · {slug}",
                    lambda: traduction.traduire(slug, langue)[0], slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/preciser", chemin):
                slug = m.group(1)
                tout = bool(self._corps_json().get("tout"))
                return self._json({"tache": lancer(
                    f"précision · {slug}",
                    lambda: precision.preciser(slug, PROJETS / slug,
                                               charger_script(slug), tout),
                    slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/chanter", chemin):
                slug = m.group(1)
                d = self._corps_json()
                duree = int(d["duree"]) if d.get("duree") else None
                return self._json({"tache": lancer(
                    f"chant · {slug}",
                    lambda: str(chant.chanter(PROJETS / slug, charger_script(slug), duree)),
                    slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/tournage", chemin):
                slug = m.group(1)
                return self._json({"tache": lancer(
                    f"tournage · {slug}",
                    lambda: str(tournage.preparer(PROJETS / slug, charger_script(slug))),
                    slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/tournage/depuis-reponse", chemin):
                slug = m.group(1)
                tournage.depuis_reponse(PROJETS / slug, charger_script(slug),
                                        self._corps_json().get("reponse", ""))
                return self._json(_etat_projet(slug))

            if chemin == "/api/projets/depuis-reponse":
                d = self._corps_json()
                sujet = (d.get("sujet") or "").strip()
                if not sujet:
                    raise Echec("Indique le sujet d'origine.")
                slug, _ = script_gen.depuis_reponse(d.get("reponse", ""), sujet,
                                                    int(d.get("duree") or DUREE_CIBLE_S))
                return self._json({"slug": slug})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/script", chemin):
                return self._json(_enregistrer_script(m.group(1), self._corps_json()))

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/apercu", chemin):
                slug = m.group(1)
                d = self._corps_json()
                moteur = d.get("moteur") or MOTEUR_VOIX
                # Une voix vide signifie « laisse parler les personnages » :
                # imposer une voix unique écrase le dialogue.
                vx = (d.get("voix") or "").strip() or None
                vitesse = d.get("vitesse") or VITESSE_EDGE
                tid = lancer(f"voix de synthèse · {slug}",
                             lambda: voice.apercu(PROJETS / slug, charger_script(slug),
                                                  moteur, vx, 185, vitesse) and None,
                             slug)
                return self._json({"tache": tid})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/monter", chemin):
                slug = m.group(1)
                return self._json(
                    {"tache": lancer(f"montage · {slug}", lambda: _monter(slug), slug)})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/variantes/importer", chemin):
                slug = m.group(1)
                projet = PROJETS / slug
                nom = self.headers.get("X-Nom-Fichier", "clip.mp4")
                donnees = self._corps()
                if not donnees:
                    raise Echec("Fichier vide.")
                dossier_var = generation.dossier_variantes(projet)
                cible = dossier_var / nom
                cible.write_bytes(donnees)
                return self._json({"ok": True, "fichier": nom})

            if m := re.fullmatch(r"/api/projets/([\w.-]+)/beats/([\w.-]+)/(audio|visuel)", chemin):
                return self._deposer(*m.groups())

            self._erreur("route inconnue", 404)
        except Echec as e:
            self._erreur(str(e))
        except Exception as e:
            self._erreur(f"{type(e).__name__}: {e}", 500)

    def do_DELETE(self):
        chemin = unquote(urlparse(self.path).path)
        try:
            if m := re.fullmatch(r"/api/projets/([\w.-]+)/beats/([\w.-]+)/(audio|visuel)", chemin):
                slug, beat, quoi = m.groups()
                if quoi == "audio":
                    voice.chemin(PROJETS / slug, beat).unlink(missing_ok=True)
                else:
                    src = visuals.source(PROJETS / slug, beat)
                    if src:
                        src.unlink()
                return self._json(_etat_projet(slug))
            self._erreur("route inconnue", 404)
        except Echec as e:
            self._erreur(str(e))

    def _deposer(self, slug: str, beat: str, quoi: str):
        if _occupe(slug):
            raise Echec("Montage en cours sur ce projet — réessaie dans un instant.")
        nom = self.headers.get("X-Nom-Fichier", "depot.bin")
        donnees = self._corps()
        if not donnees:
            raise Echec("Fichier vide.")
        suffixe = Path(nom).suffix.lower() or ".bin"
        projet = PROJETS / slug
        if quoi == "audio":
            brut = self._sous_projet(slug, "audio", f"_depot_{beat}{suffixe}")
            brut.parent.mkdir(parents=True, exist_ok=True)
            brut.write_bytes(donnees)
            try:
                voice.importer(projet, beat, brut)   # démarque ce beat au passage
            finally:
                brut.unlink(missing_ok=True)
        else:
            if suffixe not in visuals.EXTENSIONS:
                raise Echec(f"Format non géré : {suffixe}")
            for ancien in (projet / "visuels").glob(f"{beat}.*"):
                ancien.unlink()
            cible = self._sous_projet(slug, "visuels", f"{beat}{suffixe}")
            cible.parent.mkdir(parents=True, exist_ok=True)
            cible.write_bytes(donnees)
        self._json(_etat_projet(slug))


def _sources() -> dict[str, float]:
    """Empreinte des fichiers qui définissent le comportement du serveur."""
    fichiers = list((RACINE / "ts").glob("*.py"))
    fichiers += [RACINE / "tok.py", RACINE / "web" / "index.html"]
    fichiers += list((RACINE / "data").glob("*.json"))
    return {str(f): f.stat().st_mtime for f in fichiers if f.exists()}


def _surveiller_le_code(intervalle: float = 2.0) -> None:
    """Redémarre le serveur quand le code change.

    Sans ça, une correction apportée au code ne prend effet qu'au prochain
    lancement manuel — et l'interface continue d'exécuter l'ancienne version
    sans que rien ne le signale. C'est une confusion coûteuse à diagnostiquer.
    """
    import os
    import sys as _sys

    depart = _sources()
    while True:
        time.sleep(intervalle)
        try:
            courant = _sources()
        except OSError:
            continue
        if courant == depart:
            continue
        changes = [Path(f).name for f in courant
                   if depart.get(f) != courant[f]]
        with _verrou:
            occupe = any(t["etat"] == "en cours"
                         and time.time() - t.get("debut", 0) < 1800
                         for t in _taches.values())
        if occupe:
            continue     # jamais au milieu d'un travail ; une tâche vieille
                         # d'une demi-heure est considérée comme perdue
        print(f"\n  code modifié ({', '.join(sorted(changes)[:4])}) — redémarrage\n")
        os.execv(_sys.executable, [_sys.executable, *_sys.argv])


def demarrer(port: int = 8765, hote: str = "127.0.0.1", recharger: bool = True) -> None:
    serveur = ThreadingHTTPServer((hote, port), Handler)
    if recharger:
        threading.Thread(target=_surveiller_le_code, daemon=True).start()
    print(f"\n  tokscript — http://{hote}:{port}\n  Ctrl-C pour arrêter."
          + ("  Le serveur se relance seul quand le code change.\n" if recharger else "\n"))
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        print("  arrêt")
    finally:
        serveur.server_close()
