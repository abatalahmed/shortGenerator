"""Module d'intégration ComfyUI pour shortGenerator.

Génération locale de plans visuels (images ou vidéos animées) via l'API de ComfyUI.
- Mode Image : SDXL Lightning en 9:16 (720x1280), ultra-rapide (4 à 8s), animé avec Ken Burns dans FFmpeg.
- Mode Vidéo : LTX-Video en 9:16 (480x832), génère de vrais clips MP4 animés de 5 secondes natives.
Zéro quota, zéro rate-limit, 100 % local sur Apple Silicon (Metal/MPS).
"""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .config import (COMFYUI_CFG, COMFYUI_CHECKPOINT_DEFAUT, COMFYUI_DIR,
                     COMFYUI_HAUTEUR, COMFYUI_LARGEUR, COMFYUI_LTX_CFG,
                     COMFYUI_LTX_CHECKPOINT, COMFYUI_LTX_CLIP,
                     COMFYUI_LTX_FPS, COMFYUI_LTX_FRAMES, COMFYUI_LTX_HAUTEUR,
                     COMFYUI_LTX_LARGEUR, COMFYUI_LTX_STEPS, COMFYUI_SORTIES,
                     COMFYUI_STEPS, COMFYUI_URL, PROJETS)
from .utils import Echec, avertir, bip, charger_script, dossier_projet, etape, info

STYLE_DEFAUT = ("high quality, 8k resolution, photorealistic, sharp focus, natural lighting, "
                "cinematic composition, detailed textures, masterwork")
NEGATIF_DEFAUT = ("text, watermark, logo, low quality, blurry, distorted, deformed, "
                  "ugly, bad anatomy, bad hands, cropped, worst quality")
NEGATIF_VIDEO = ("low quality, worst quality, deformed, distorted, disfigured, motion smear, "
                 "motion artifacts, fused fingers, bad anatomy, weird hand, ugly, watermark, text")


def est_en_ligne(url: str = COMFYUI_URL) -> bool:
    """Vérifie si le serveur ComfyUI répond."""
    try:
        req = urllib.request.Request(f"{url}/system_stats", headers={"User-Agent": "tokscript"})
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def interrompre(url: str = COMFYUI_URL) -> bool:
    """Interrompt immédiatement toute génération en cours sur ComfyUI et vide la file d'attente."""
    if not est_en_ligne(url):
        return False
    succes = True
    try:
        req_inter = urllib.request.Request(
            f"{url}/interrupt",
            data=b"{}",
            headers={"Content-Type": "application/json", "User-Agent": "tokscript"},
            method="POST",
        )
        with urllib.request.urlopen(req_inter, timeout=2.0) as resp:
            pass
    except Exception:
        succes = False

    try:
        req_queue = urllib.request.Request(
            f"{url}/queue",
            data=json.dumps({"clear": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "tokscript"},
            method="POST",
        )
        with urllib.request.urlopen(req_queue, timeout=2.0) as resp:
            pass
    except Exception:
        pass

    info("Génération ComfyUI interrompue et file d'attente vidée.")
    return succes


def lancer_serveur(bloquant: bool = False) -> subprocess.Popen | None:
    """Lance ComfyUI en tâche de fond s'il n'est pas déjà démarré."""
    if est_en_ligne():
        info("ComfyUI est déjà en cours d'exécution.")
        return None

    python_bin = COMFYUI_DIR / ".venv" / "bin" / "python"
    main_py = COMFYUI_DIR / "main.py"
    if not python_bin.exists() or not main_py.exists():
        raise Echec(f"ComfyUI n'est pas installé dans {COMFYUI_DIR}")

    info(f"Démarrage de ComfyUI ({python_bin})...")
    cmd = [
        str(python_bin),
        str(main_py),
        "--listen", "127.0.0.1",
        "--port", "8188",
        "--reserve-vram", "2.0",
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(COMFYUI_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )

    # Attendre que le serveur soit prêt (jusqu'à 30 secondes)
    for _ in range(30):
        time.sleep(1)
        if est_en_ligne():
            info("ComfyUI est prêt sur http://127.0.0.1:8188")
            bip("succes")
            return proc

    raise Echec("ComfyUI n'a pas répondu dans le délai imparti (30 s).")


def lister_checkpoints(url: str = COMFYUI_URL) -> list[str]:
    """Retourne la liste des modèles checkpoints disponibles."""
    dossier_ckpts = COMFYUI_DIR / "models" / "checkpoints"
    ckpts_disque = []
    if dossier_ckpts.exists():
        for ext in ("*.safetensors", "*.ckpt"):
            ckpts_disque.extend([f.name for f in dossier_ckpts.glob(ext)])

    if not est_en_ligne(url):
        return sorted(ckpts_disque)

    try:
        req = urllib.request.Request(f"{url}/object_info/CheckpointLoaderSimple")
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode())
            ckpts_api = data.get("CheckpointLoaderSimple", {}).get("input", {}).get("required", {}).get("ckpt_name", [[]])[0]
            if ckpts_api:
                return ckpts_api
    except Exception:
        pass

    return sorted(ckpts_disque)


def lister_clips(url: str = COMFYUI_URL) -> list[str]:
    """Retourne les encodeurs de texte disponibles dans models/clip."""
    dossier_clip = COMFYUI_DIR / "models" / "clip"
    if dossier_clip.exists():
        return sorted([f.name for f in dossier_clip.glob("*.safetensors")])
    return []


def construire_workflow_image(
    prompt_positif: str,
    prompt_negatif: str = NEGATIF_DEFAUT,
    checkpoint: str = COMFYUI_CHECKPOINT_DEFAUT,
    largeur: int = COMFYUI_LARGEUR,
    hauteur: int = COMFYUI_HAUTEUR,
    steps: int = COMFYUI_STEPS,
    cfg: float = COMFYUI_CFG,
    seed: int | None = None,
    prefixe: str = "tokscript",
) -> dict:
    """Graphe standard SDXL Lightning pour images 9:16."""
    if seed is None:
        seed = random.randint(1, 10**14)

    prompt_complet = f"{prompt_positif}, {STYLE_DEFAUT}"

    return {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "cfg": cfg,
                "denoise": 1.0,
                "latent_image": ["5", 0],
                "model": ["4", 0],
                "negative": ["7", 0],
                "positive": ["6", 0],
                "sampler_name": "euler",
                "scheduler": "normal",
                "seed": seed,
                "steps": steps,
            }
        },
        "4": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {
                "ckpt_name": checkpoint,
            }
        },
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {
                "batch_size": 1,
                "height": hauteur,
                "width": largeur,
            }
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["4", 1],
                "text": prompt_complet,
            }
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["4", 1],
                "text": prompt_negatif,
            }
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": ["3", 0],
                "vae": ["4", 2],
            }
        },
        "9": {
            "class_type": "SaveImage",
            "inputs": {
                "filename_prefix": prefixe,
                "images": ["8", 0],
            }
        }
    }


def construire_workflow_video(
    prompt_positif: str,
    prompt_negatif: str = NEGATIF_VIDEO,
    checkpoint: str = COMFYUI_LTX_CHECKPOINT,
    clip_name: str = COMFYUI_LTX_CLIP,
    largeur: int = COMFYUI_LTX_LARGEUR,
    hauteur: int = COMFYUI_LTX_HAUTEUR,
    nb_frames: int = COMFYUI_LTX_FRAMES,
    fps: int = COMFYUI_LTX_FPS,
    steps: int = COMFYUI_LTX_STEPS,
    cfg: float = COMFYUI_LTX_CFG,
    seed: int | None = None,
    prefixe: str = "tokscript_video",
) -> dict:
    """Graphe LTX-Video pour clips vidéo natifs 5 secondes en vertical 9:16."""
    if seed is None:
        seed = random.randint(1, 10**14)

    prompt_complet = f"{prompt_positif}, cinematic footage, highly detailed, realistic motion, 4k"

    return {
        "38": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": clip_name,
                "type": "ltxv",
                "device": "default",
            }
        },
        "44": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {
                "ckpt_name": checkpoint,
            }
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["38", 0],
                "text": prompt_complet,
            }
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["38", 0],
                "text": prompt_negatif,
            }
        },
        "69": {
            "class_type": "LTXVConditioning",
            "inputs": {
                "frame_rate": fps,
                "positive": ["6", 0],
                "negative": ["7", 0],
            }
        },
        "70": {
            "class_type": "EmptyLTXVLatentVideo",
            "inputs": {
                "batch_size": 1,
                "height": hauteur,
                "length": nb_frames,
                "width": largeur,
            }
        },
        "71": {
            "class_type": "LTXVScheduler",
            "inputs": {
                "base_shift": 0.95,
                "latent": ["70", 0],
                "max_shift": 2.05,
                "steps": steps,
                "stretch": True,
                "terminal": 0.1,
            }
        },
        "73": {
            "class_type": "KSamplerSelect",
            "inputs": {
                "sampler_name": "euler",
            }
        },
        "72": {
            "class_type": "SamplerCustom",
            "inputs": {
                "add_noise": True,
                "cfg": cfg,
                "latent_image": ["70", 0],
                "model": ["44", 0],
                "negative": ["69", 1],
                "noise_seed": seed,
                "positive": ["69", 0],
                "sampler": ["73", 0],
                "sigmas": ["71", 0],
            }
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": ["72", 0],
                "vae": ["44", 2],
            }
        },
        "78": {
            "class_type": "CreateVideo",
            "inputs": {
                "fps": float(fps),
                "images": ["8", 0],
            }
        },
        "79": {
            "class_type": "SaveVideo",
            "inputs": {
                "filename_prefix": prefixe,
                "format": "mp4",
                "video": ["78", 0],
            }
        }
    }


def soumettre_prompt(workflow: dict, url: str = COMFYUI_URL) -> str:
    """Envoie un workflow à l'API ComfyUI et retourne le prompt_id."""
    data = json.dumps({"prompt": workflow}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/prompt",
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "tokscript"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        res = json.loads(resp.read().decode())
        prompt_id = res.get("prompt_id")
        if not prompt_id:
            raise Echec(f"Erreur ComfyUI lors de la soumission : {res}")
        return prompt_id


def attendre_rendu(prompt_id: str, url: str = COMFYUI_URL, timeout: int = 600) -> list[str]:
    """Attend la complétion du prompt dans l'historique ComfyUI et retourne les noms des fichiers produits."""
    from . import taches

    t0 = time.time()
    while time.time() - t0 < timeout:
        if taches.arret_demande():
            interrompre(url)
            raise taches.Arret("Génération ComfyUI arrêtée.")
        time.sleep(0.8)
        try:
            req = urllib.request.Request(f"{url}/history/{prompt_id}", headers={"User-Agent": "tokscript"})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode())
                if prompt_id in data:
                    item = data[prompt_id]
                    outputs = item.get("outputs", {})
                    fichiers = []
                    for node_id, node_out in outputs.items():
                        for cle in ("images", "videos", "gifs"):
                            for obj in node_out.get(cle, []):
                                if isinstance(obj, dict) and "filename" in obj:
                                    fichiers.append(obj["filename"])
                    if fichiers:
                        return fichiers
        except Exception:
            pass

    raise Echec(f"Délai d'attente dépassé ({timeout}s) pour le rendu ComfyUI {prompt_id}")


def trouver_fichier_sortie(nom_fichier: str) -> Path | None:
    """Localise le fichier généré dans le dossier output de ComfyUI."""
    # Recherche directe
    direct = COMFYUI_SORTIES / nom_fichier
    if direct.exists():
        return direct

    # Recherche dans les sous-dossiers (video/, etc.)
    candidats = list(COMFYUI_SORTIES.rglob(nom_fichier))
    if candidats:
        return candidats[0]

    # Recherche par préfixe si le nom complet diffère
    racine_nom = Path(nom_fichier).stem
    candidats_proches = list(COMFYUI_SORTIES.rglob(f"{racine_nom}*"))
    if candidats_proches:
        return candidats_proches[0]

    return None


def generer_beat(
    slug: str,
    beat_id: str,
    prompt_visuel: str,
    mode: str = "image",
    checkpoint: str | None = None,
    largeur: int | None = None,
    hauteur: int | None = None,
    steps: int | None = None,
    cfg: float | None = None,
    url: str = COMFYUI_URL,
) -> Path:
    """Génère un visuel (image PNG ou clip vidéo MP4) pour un beat donné."""
    if not est_en_ligne(url):
        lancer_serveur()

    projet = dossier_projet(slug)
    visuels = projet / "visuels"
    visuels.mkdir(parents=True, exist_ok=True)

    est_video = (mode == "video") or (checkpoint and "ltx" in checkpoint.lower())

    if est_video:
        ext = ".mp4"
        checkpoint = checkpoint or COMFYUI_LTX_CHECKPOINT
        largeur = largeur or COMFYUI_LTX_LARGEUR
        hauteur = hauteur or COMFYUI_LTX_HAUTEUR
        steps = steps or COMFYUI_LTX_STEPS
        cfg = cfg or COMFYUI_LTX_CFG
        prefixe = f"{slug}_{beat_id}"

        info(f"[{beat_id}] 🎥 Génération du clip vidéo 5s LTX-Video ({steps} pas, {largeur}x{hauteur})...")
        workflow = construire_workflow_video(
            prompt_positif=prompt_visuel,
            checkpoint=checkpoint,
            largeur=largeur,
            hauteur=hauteur,
            steps=steps,
            cfg=cfg,
            prefixe=prefixe,
        )
    else:
        ext = ".png"
        checkpoint = checkpoint or COMFYUI_CHECKPOINT_DEFAUT
        largeur = largeur or COMFYUI_LARGEUR
        hauteur = hauteur or COMFYUI_HAUTEUR
        steps = steps or COMFYUI_STEPS
        cfg = cfg or COMFYUI_CFG
        prefixe = f"{slug}_{beat_id}"

        info(f"[{beat_id}] 🖼️ Génération de l'image SDXL Lightning ({steps} pas, {largeur}x{hauteur})...")
        workflow = construire_workflow_image(
            prompt_positif=prompt_visuel,
            checkpoint=checkpoint,
            largeur=largeur,
            hauteur=hauteur,
            steps=steps,
            cfg=cfg,
            prefixe=prefixe,
        )

    cible = visuels / f"{beat_id}{ext}"
    prompt_id = soumettre_prompt(workflow, url=url)
    timeout = 3600 if est_video else 300
    fichiers = attendre_rendu(prompt_id, url=url, timeout=timeout)

    if not fichiers:
        raise Echec(f"Aucun fichier généré par ComfyUI pour le beat {beat_id}")

    nom_fichier = fichiers[0]
    source = trouver_fichier_sortie(nom_fichier)

    if source and source.exists():
        shutil.copy2(source, cible)
    else:
        # Téléchargement via l'API view si besoin
        url_view = f"{url}/view?filename={urllib.parse.quote(nom_fichier)}"
        with urllib.request.urlopen(url_view) as resp, open(cible, "wb") as f_out:
            shutil.copyfileobj(resp, f_out)

    bip("moisson")  # Bip Pop : plan moissonné !
    genre = "Clip vidéo MP4" if est_video else "Image PNG"
    info(f"[{beat_id}] {genre} enregistré -> {cible.name}")
    return cible


def generer_projet(
    slug: str,
    mode: str = "image",
    checkpoint: str | None = None,
    ecraser: bool = False,
    largeur: int | None = None,
    hauteur: int | None = None,
    steps: int | None = None,
    cfg: float | None = None,
    url: str = COMFYUI_URL,
    beats_cibles: list[str] | None = None,
) -> list[Path]:
    """Génère tous les visuels manquants d'un projet via ComfyUI (mode image ou vidéo)."""
    if not est_en_ligne(url):
        lancer_serveur()

    ckpts = lister_checkpoints(url)
    if not ckpts:
        raise Echec("Aucun modèle checkpoint trouvé dans ComfyUI/models/checkpoints")

    est_video = (mode == "video") or (checkpoint and "ltx" in checkpoint.lower())

    if est_video:
        if not checkpoint:
            # Chercher un checkpoint LTX
            ltx_dispos = [c for c in ckpts if "ltx" in c.lower()]
            checkpoint = ltx_dispos[0] if ltx_dispos else COMFYUI_LTX_CHECKPOINT
    else:
        if not checkpoint:
            if COMFYUI_CHECKPOINT_DEFAUT in ckpts:
                checkpoint = COMFYUI_CHECKPOINT_DEFAUT
            else:
                checkpoint = ckpts[0]

    script = charger_script(slug)
    projet = dossier_projet(slug)
    visuels = projet / "visuels"
    visuels.mkdir(parents=True, exist_ok=True)

    from . import generation
    try:
        prompts_map = dict(generation._prompts(projet, script))
    except Exception:
        prompts_map = {}

    type_str = "Clips vidéo 5s (LTX-Video)" if est_video else "Images 9:16 (SDXL Lightning)"
    etape(f"Génération ComfyUI [{type_str}] — {slug}")
    info(f"Modèle : {checkpoint}")

    resultats = []
    beats = script.get("beats", [])
    if beats_cibles:
        cibles_set = set(beats_cibles)
        beats = [b for b in beats if b.get("id") in cibles_set]
        ecraser = True

    for i, beat in enumerate(beats, 1):
        from . import taches
        taches.verifier()

        beat_id = beat.get("id")
        fichiers_existants = list(visuels.glob(f"{beat_id}.*"))
        if fichiers_existants and not ecraser:
            info(f"[{i}/{len(beats)}] Beat {beat_id} déjà présent ({fichiers_existants[0].name}), ignoré.")
            resultats.append(fichiers_existants[0])
            continue

        prompt_visuel = (prompts_map.get(beat_id)
                         or beat.get("visuel")
                         or beat.get("description")
                         or beat.get("texte", ""))
        info(f"[{i}/{len(beats)}] Beat {beat_id}...")
        chemin = generer_beat(
            slug=slug,
            beat_id=beat_id,
            prompt_visuel=prompt_visuel,
            mode="video" if est_video else "image",
            checkpoint=checkpoint,
            largeur=largeur,
            hauteur=hauteur,
            steps=steps,
            cfg=cfg,
            url=url,
        )
        resultats.append(chemin)

    bip("succes")  # Bip Glass : tous les plans sont prêts !
    info(f"Tous les plans de {slug} sont prêts ({len(resultats)} plans).")
    return resultats
