"""Constantes et chemins du pipeline."""
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
PROJETS = RACINE / "projets"
ASSETS = RACINE / "assets"
POLICES = ASSETS / "fonts"
MUSIQUE = ASSETS / "musique"

# Cadres disponibles. Le vertical reste le défaut — c'est celui de TikTok, de
# Reels et des Shorts. Le 16:9 sert la même vidéo sur YouTube ou un site, sans
# la refaire : seuls le montage et le cadrage des plans changent.
CADRES = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1":  (1080, 1080),
}
CADRE_DEFAUT = "9:16"
LARGEUR, HAUTEUR = CADRES[CADRE_DEFAUT]
FPS = 30


def dimensions(cadre: str | None = None) -> tuple[int, int]:
    """Largeur et hauteur d'un cadre, en pixels."""
    return CADRES.get(cadre or CADRE_DEFAUT, CADRES[CADRE_DEFAUT])

# Écriture des scripts : le prompt passe par un CLI, jamais par l'API.
#
# Deux moteurs, au choix :
#   agy    : CLI Antigravity. Modèles via `agy models` — gemini-3.8-flash-medium,
#            gemini-3.8-flash-high, claude-sonnet-4-6, claude-opus-4-6-thinking…
#   claude : CLI Claude d'Anthropic (`claude -p`), sur ton abonnement.
#
# Le moteur se lit dans le nom du modèle : un nom préfixé « claude: » part dans
# le CLI Claude, « agy: » dans Antigravity. Sans préfixe, c'est MOTEUR_CLI qui
# tranche — sauf pour un modèle gemini, qu'Antigravity seul sait servir.
MOTEUR_CLI = "agy"
MODELE_CLI = "gemini-3.8-flash-medium"
MODELE_CLI_CLAUDE = "sonnet"     # modèle par défaut quand le moteur est claude
DELAI_CLI = 300      # secondes avant abandon de l'appel
# Lire une planche de contact et rattacher chaque variante au bon beat prend
# bien plus longtemps que rédiger : même limite, et l'attribution échouait
# systématiquement sur les gros projets.
DELAI_CLI_VISION = 900
# Profondeur de raisonnement pour le CLI agy (low, medium, high, max)
EFFORT_CLI = "medium"

# Sous-titres
# Polices testées dans l'ordre : un .ttf déposé dans assets/fonts/ gagne,
# sinon on retombe sur les polices système.
POLICES_CANDIDATES = [
    POLICES / "Outfit-Bold.ttf",
    POLICES / "Inter-Bold.ttf",
    Path("/System/Library/Fonts/Supplemental/Arial Black.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
]
TAILLE_SOUS_TITRE = 68           # px — plus discret, laisse voir le plan
MAX_CAR_PAR_CHUNK = 26           # la police plus petite tient plus de mots
Y_SOUS_TITRE = 0.70              # position verticale (fraction de la hauteur)
COULEUR_TEXTE = (255, 255, 255, 255)
COULEUR_CONTOUR = (0, 0, 0, 255)
EPAISSEUR_CONTOUR = 8
COULEUR_ACCENT = (255, 214, 10, 255)   # mot-clé surligné

# Sous-titre bilingue : la seconde langue se lit sous la première, plus petite et
# moins vive. Elle accompagne, elle ne dispute pas la ligne principale.
TAILLE_SOUS_TITRE_EN = 46
COULEUR_SOUS_TITRE_EN = (189, 205, 224, 255)
ECART_BILINGUE = 1.05                  # multiplie l'interligne sous le bloc français

# Texte d'accroche affiché en haut pendant tout le hook
TAILLE_ACCROCHE = 54
Y_ACCROCHE = 0.17

# Audio
AUDIO_HZ = 48000
MUSIQUE_DB = -20                 # niveau du lit musical avant abaissement automatique
# La musique s'efface sous la voix au lieu de jouer à niveau constant : c'est ce
# qui distingue un lit musical d'un fond sonore qui fatigue.
DUCKING_RATIO = 8                # force de l'abaissement quand la voix parle
DUCKING_SEUIL = 0.05             # niveau de voix à partir duquel la musique baisse
# Effets sonores : "aucun", "reveal" (un coup grave sur la révélation seulement),
# ou "tout" (plus un souffle à chaque changement de plan). Le souffle systématique
# fatigue vite : il signale une coupure que l'image montre déjà.
EFFETS_SONORES = "reveal"
TRANSITION_DB = -24              # niveau de ces effets
PAUSE_ENTRE_BEATS = 0.18         # respiration ajoutée entre deux beats (s)

# Voix de synthèse.
#   edge : voix neuronales Microsoft, sans clé, via le paquet edge-tts. C'est le
#          seul moteur gratuit dont le rendu tient à l'écoute sur TikTok.
#   say  : voix système macOS, hors ligne, nettement plus robotique — repli.
# Voix chantée : ACE-Step tourne en local, son API partage le port de son
# interface (lancer avec ENABLE_API=--enable-api). Rien ne sort de la machine.
CHANT_URL = "http://127.0.0.1:7860"
# Les studios limitent le débit. Réessayer aussitôt ne fait qu'aggraver le
# blocage : on souffle, et on laisse le quota se reconstituer.
PAUSE_ENTRE_PLANS = 20      # pause entre deux beats, tirée au hasard…
PAUSE_ENTRE_PLANS_MAX = 45  # …dans cette fourchette
ATTENTE_QUOTA = 240         # après un « trop de requêtes »

DELAI_CHANT = 900      # un morceau long peut demander plusieurs minutes sur Mac
# `/release_task` ne rend la main qu'une fois le morceau produit, et le chemin
# du fichier n'est pas dans sa réponse. Le serveur étant local, on va le
# chercher sur le disque : ces dossiers sont ceux qu'ACE-Step utilise.
CHANT_SORTIES = [
    Path.home() / "outils" / "ACE-Step-1.5" / "acestep" / "ui" / "gradio_outputs",
    Path.home() / "outils" / "ACE-Step-1.5" / "gradio_outputs",
]

MOTEUR_VOIX = "edge"
VOIX_EDGE = "fr-FR-RemyMultilingualNeural"
VITESSE_EDGE = "-4%"           # un cran sous le débit neutre : on explique, on ne récite pas
VOIX_APERCU = "Thomas"         # voix `say` du repli hors ligne

# Débit de lecture français, pour estimer une durée avant enregistrement
CAR_PAR_SECONDE = 14.5
# Calibré sur la voix neuronale à +5 % : 261 mots lus en 70 s à +12 %, soit ~3,5
# mots/s ici, pauses entre beats comprises. À réajuster si tu changes de débit ou
# si ta propre voix est plus posée.
MOTS_PAR_SECONDE = 3.4

# Durée visée par défaut. Au-delà d'une minute, le script doit être construit
# autrement : une relance toutes les 12 à 15 secondes, sinon la rétention s'écroule
# au milieu — c'est géré dans le prompt d'écriture.
DUREE_CIBLE_S = 35
SEUIL_RELANCES_S = 60      # au-delà, l'écriture passe en format long
DUREE_MAX_BEAT_S = 8       # un beat plus long que ça, c'est un plan qui traîne

# ComfyUI (génération locale d'images et vidéos sur Apple Silicon)
COMFYUI_URL = "http://127.0.0.1:8188"
COMFYUI_DIR = Path.home() / "outils" / "ComfyUI"
COMFYUI_SORTIES = COMFYUI_DIR / "output"
COMFYUI_CHECKPOINT_DEFAUT = "DreamShaperXL_Lightning-SFW.safetensors"
COMFYUI_LARGEUR = 720
COMFYUI_HAUTEUR = 1280
COMFYUI_STEPS = 6
COMFYUI_CFG = 2.0

# LTX-Video (clips vidéo animés natifs 5 secondes en 9:16)
COMFYUI_LTX_CHECKPOINT = "ltx-video-2b-v0.9.1.safetensors"
COMFYUI_LTX_CLIP = "t5xxl_fp8_e4m3fn.safetensors"
COMFYUI_LTX_LARGEUR = 480
COMFYUI_LTX_HAUTEUR = 832
COMFYUI_LTX_FRAMES = 121    # ~5.04 secondes à 24 fps ((15 * 8) + 1)
COMFYUI_LTX_FPS = 24
COMFYUI_LTX_STEPS = 20
COMFYUI_LTX_CFG = 3.0

