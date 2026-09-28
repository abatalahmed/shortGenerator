"""Module d'intégration ComfyUI pour shortGenerator.

Génération locale de plans visuels (images ou vidéos) via l'API de ComfyUI.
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
                     COMFYUI_HAUTEUR, COMFYUI_LARGEUR, COMFYUI_SORTIES,
                     COMFYUI_STEPS, COMFYUI_URL, PROJETS)
from .utils import Echec, avertir, bip, charger_script, dossier_projet, etape, info

STYLE_DEFAUT = ("high quality, 8k resolution, photorealistic, sharp focus, natural lighting, "
                "cinematic composition, detailed textures, masterwork")
NEGATIF_DEFAUT = ("text, watermark, logo, low quality, blurry, distorted, deformed, "
                  "ugly, bad anatomy, bad hands, cropped, worst quality")


def est_en_ligne(url: str = COMFYUI_URL) -> bool:
    """Vérifie si le serveur ComfyUI répond."""
    try:
        req = urllib.request.Request(f"{url}/system_stats", headers={"User-Agent": "tokscript"})
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False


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


def construire_workflow(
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
    """Construit le graphe de nodes standard ComfyUI (Checkpoint -> KSampler -> VAE Decode -> SaveImage)."""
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


def attendre_rendu(prompt_id: str, url: str = COMFYUI_URL, timeout: int = 300) -> list[str]:
    """Attend la complétion du prompt dans l'historique ComfyUI et retourne les noms des images."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(1.0)
        try:
            req = urllib.request.Request(f"{url}/history/{prompt_id}", headers={"User-Agent": "tokscript"})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode())
                if prompt_id in data:
                    item = data[prompt_id]
                    outputs = item.get("outputs", {})
                    fichiers = []
                    for node_id, node_out in outputs.items():
                        for img in node_out.get("images", []):
                            fichiers.append(img.get("filename"))
                    if fichiers:
                        return fichiers
        except Exception:
            pass

    raise Echec(f"Délai d'attente dépassé ({timeout}s) pour le rendu ComfyUI {prompt_id}")


def generer_beat(
    slug: str,
    beat_id: str,
    prompt_visuel: str,
    checkpoint: str = COMFYUI_CHECKPOINT_DEFAUT,
    largeur: int = COMFYUI_LARGEUR,
    hauteur: int = COMFYUI_HAUTEUR,
    steps: int = COMFYUI_STEPS,
    cfg: float = COMFYUI_CFG,
    url: str = COMFYUI_URL,
) -> Path:
    """Génère l'image d'un beat avec ComfyUI et l'enregistre dans projets/<slug>/visuels/<beat_id>.png."""
    if not est_en_ligne(url):
        lancer_serveur()

    projet = dossier_projet(slug)
    visuels = projet / "visuels"
    visuels.mkdir(parents=True, exist_ok=True)
    cible = visuels / f"{beat_id}.png"

    info(f"[{beat_id}] Génération ComfyUI ({steps} steps, {largeur}x{hauteur})...")
    prefixe = f"{slug}_{beat_id}"
    workflow = construire_workflow(
        prompt_positif=prompt_visuel,
        checkpoint=checkpoint,
        largeur=largeur,
        hauteur=hauteur,
        steps=steps,
        cfg=cfg,
        prefixe=prefixe,
    )

    prompt_id = soumettre_prompt(workflow, url=url)
    fichiers = attendre_rendu(prompt_id, url=url)

    if not fichiers:
        raise Echec(f"Aucun fichier généré par ComfyUI pour le beat {beat_id}")

    nom_fichier = fichiers[0]
    source = COMFYUI_SORTIES / nom_fichier
    if source.exists():
        shutil.copy2(source, cible)
    else:
        # Téléchargement via l'API view si besoin
        url_view = f"{url}/view?filename={urllib.parse.quote(nom_fichier)}"
        with urllib.request.urlopen(url_view) as resp, open(cible, "wb") as f_out:
            shutil.copyfileobj(resp, f_out)

    bip("moisson")  # Bip Pop : plan moissonné !
    info(f"[{beat_id}] Plan enregistré -> {cible.name}")
    return cible


def generer_projet(
    slug: str,
    checkpoint: str | None = None,
    ecraser: bool = False,
    largeur: int = COMFYUI_LARGEUR,
    hauteur: int = COMFYUI_HAUTEUR,
    steps: int = COMFYUI_STEPS,
    cfg: float = COMFYUI_CFG,
    url: str = COMFYUI_URL,
) -> list[Path]:
    """Génère tous les visuels manquants d'un projet via ComfyUI."""
    if not est_en_ligne(url):
        lancer_serveur()

    ckpts = lister_checkpoints(url)
    if not ckpts:
        raise Echec("Aucun modèle checkpoint trouvé dans ComfyUI/models/checkpoints")

    if not checkpoint:
        # Prendre le checkpoint par défaut si présent, sinon le premier trouvé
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

    etape(f"Génération ComfyUI — {slug}")
    info(f"Modèle : {checkpoint} | Cadre : {largeur}x{hauteur} | Pas : {steps}")

    resultats = []
    beats = script.get("beats", [])

    for i, beat in enumerate(beats, 1):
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
        info(f"[{i}/{len(beats)}] Génération du beat {beat_id}...")
        chemin = generer_beat(
            slug=slug,
            beat_id=beat_id,
            prompt_visuel=prompt_visuel,
            checkpoint=checkpoint,
            largeur=largeur,
            hauteur=hauteur,
            steps=steps,
            cfg=cfg,
            url=url,
        )
        resultats.append(chemin)

    bip("succes")  # Bip Glass : tous les plans sont prêts !
    info(f"Tous les plans de {slug} sont générés avec succès ({len(resultats)} plans).")
    return resultats
