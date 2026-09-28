# shortGenerator (tokscript)

Chaîne complète et autonome de production de vidéos verticales (9:16) ou horizontales (16:9) en français pour TikTok, YouTube Shorts, Instagram Reels et web.

Le pipeline automatise l'ensemble des tâches mécaniques — recherche de sujets, écriture de scripts structurés par « beats », génération/récupération des plans visuels, synthèse vocale neuronale ou enregistrement micro, minutage précis, incrustation de sous-titres dynamiques mot-clé par mot-clé, recadrage intelligent et mixage audio avec ducking — tout en garantissant un contrôle humain complet.

---

## ⚡ Points forts

- **0 clé API payante requise** : L'écriture et la structuration s'appuient directement sur vos CLI locaux (**Antigravity CLI** `agy` ou **Claude CLI** `claude`).
- **Génération locale ComfyUI (0 quota, 100 % local)** : Support natif de ComfyUI sur Apple Silicon (Metal/MPS). Génère des visuels 9:16 en 4 à 8 secondes par image sans ouvrir Chrome et sans aucune limite de requêtes.
- **Génération vidéo assistée ou autonome (Chrome piloté)** : Alternative via automatisation web pour Vibes.ai, Google Flow, Veo, etc., via un profil Chrome dédié et persistant.
- **Isolation multi-projets Vibes.ai** : Chaque vidéo générée sur Vibes est créée dans son propre projet isolé (`Projet <slug> - <horodatage>`) afin d'éviter tout mélange de clips.
- **Gestion intelligente des quotas & Rate Limiting** : Détection bilingue proactive des blocages (*"Trop de demandes"*, *"Veuillez patienter"*, HTTP 429) avec temporisation automatique (pause de 4 minutes), compte à rebours toutes les 15 s et alerte visuelle.
- **Retours sonores système (macOS)** : Bips sonores discrets via `afplay` pour vous avertir sans regarder l'écran (`Glass` sur succès, `Pop` sur clip moissonné, `Basso` sur rate limit, `Sosumi` sur erreur).
- **Voix neuronales gratuites haute fidélité** : Intégration directe d'Edge-TTS (`fr-FR-RemyMultilingualNeural`, `Henri`, `Denise`, etc.) sans abonnement ni clé API.
- **Double interface** : Ligne de commande complète (`python tok.py ...`) et interface Web moderne (`python tok.py web` ou application macOS `tokscript.app`).
- **Montage déterministe FFmpeg + Pillow** : Rendu des sous-titres par calques PNG (compatible avec tous les builds FFmpeg), animation Ken Burns sur images fixes et ducking audio automatique sous la voix.

---

## 📦 Installation détaillée

### 1. Prérequis système

- **Système d'exploitation** : macOS (recommandé pour les bips système et l'application .app), Linux ou Windows (avec WSL2 recommandé).
- **Python** : Version 3.10 ou supérieure (testé et validé sur Python 3.10, 3.11, 3.12 et 3.14).
- **FFmpeg** : Moteur de manipulation audio/vidéo indispensable.
- **Google Chrome** : Pour le pilotage de la génération vidéo sur les studios en ligne.
- **CLI IA** (au moins un des deux installé et connecté) :
  - `agy` ([Google Antigravity CLI](https://github.com))
  - `claude` ([Anthropic Claude Code CLI](https://claude.ai/code))

### 2. Cloner le projet

```bash
git clone https://github.com/abatalahmed/shortGenerator.git
cd shortGenerator
```

### 3. Créer et activer l'environnement virtuel Python

```bash
# Créer le venv
python3 -m venv .venv

# Activer le venv :
# Sur macOS / Linux :
source .venv/bin/activate

# Sur Windows (cmd / PowerShell) :
# .venv\Scripts\activate
```

### 4. Installer les dépendances Python

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

Les dépendances clés installées sont :
- `pillow` (rendu graphique des sous-titres, cadrages, couvertures)
- `edge-tts` (voix neuronales françaises gratuites haute qualité)
- `selenium` (pilotage de Google Chrome en mode distant)

### 5. Installer FFmpeg

- **macOS** (via [Homebrew](https://brew.sh/)) :
  ```bash
  brew install ffmpeg
  ```
- **Ubuntu / Debian** :
  ```bash
  sudo apt update && sudo apt install -y ffmpeg
  ```
- **Windows** (via [Chocolatey](https://chocolatey.org/) ou [Winget](https://learn.microsoft.com/windows/package-manager/)) :
  ```powershell
  winget install Gyan.FFmpeg
  ```

---

## 🚀 Démarrage rapide

### 1. Lancer l'interface Web

Dans votre terminal (environnement virtuel activé) :

```bash
python tok.py web
```

Ouvrez ensuite votre navigateur sur **`http://127.0.0.1:8765`**.

> **Astuce macOS** : Vous pouvez également double-cliquer directement sur l'application `tokscript.app` située à la racine du projet.

### 2. Configurer le navigateur Chrome pour la génération IA

Pour générer automatiquement les visuels sur **Vibes.ai** ou **Flow** :

```bash
python tok.py navigateur --site vibes
```

Cette commande ouvre une fenêtre Google Chrome dédiée connectée au port de débogage `9222`, avec un profil isolé stocké dans `~/.tokscript/chrome`.
- **Connectez-vous une seule fois à votre compte Vibes.ai** dans cette fenêtre.
- Vos cookies et votre session restent sauvegardés pour toutes les générations futures.
- L'application se connectera ensuite automatiquement à cette session sans jamais vous redemander vos identifiants.

---

## 🎬 Le processus complet, de l'idée à la publication

Le pipeline fonctionne de façon identique en ligne de commande ou dans le studio web :

```bash
python tok.py idees --theme "optique"     # 1. Propose des sujets notés par difficulté
python tok.py idees --prendre 1           # 2. Rédige le script complet du sujet 1
python tok.py tournage <slug>             # 3. Prépare le découpage et les prompts visuels
python tok.py generer <slug> --site vibes # 3bis. Génère les plans dans Chrome piloté
python tok.py verifier <slug>             # 3ter. Contrôle technique + planche contact
python tok.py voix <slug>                 # 4. Voix au micro (ou: python tok.py apercu <slug>)
python tok.py monter <slug>               # 5. Montage, recadrage 9:16, sous-titres et mixage
# Fiche finale disponible dans : projets/<slug>/out/publication.md # 6. Publication
```

### Table des étapes et livrables

| Étape | Rôle | Livrable généré |
|---|---|---|
| **1. Idées** | Sujets evergreen notés par difficulté de tournage et d'illustration | `data/idees.json` |
| **2. Script** | Découpage en beats (hook, corps, chute, CTA), accroche, légende, hashtags | `projets/<slug>/script.json` |
| **3. Tournage & Plans** | Fiche de cadrage, astuces de prise de vue, prompts visuels par beat | `projets/<slug>/tournage.md`<br>`projets/<slug>/plans_a_generer.md` |
| **3bis. Visuels** | Clips vidéo (.mp4) ou images (.jpg/.png) pour chaque beat | `projets/<slug>/visuels/` |
| **3ter. Vérification** | Détection de plans noirs, figés, trop courts + planche contact | `projets/<slug>/verification.png` |
| **4. Voix** | Prises de voix réelles au micro ou synthèse neuronale Edge-TTS | `projets/<slug>/audio/` |
| **5. Montage** | Vidéo finale 1080x1920 (9:16), sous-titres, musique mixée, couverture | `projets/<slug>/out/<slug>.mp4`<br>`projets/<slug>/out/couverture.png` |
| **6. Publication** | Texte de légende optimisé, hashtags, checklist anti-erreur et faits à vérifier | `projets/<slug>/out/publication.md` |

---

## 🛠️ Répertoire complet des commandes CLI

| Commande | Syntaxe et options | Description |
|---|---|---|
| `nouveau` | `python tok.py nouveau "<sujet>" [--format standard] [--cli agy\|claude]` | Crée un projet et écrit le script complet via le CLI d'IA configuré. |
| `idees` | `python tok.py idees [--theme "..."] [--prendre N]` | Propose des sujets de vidéos ou sélectionne le sujet numéro N pour l'écrire immédiatement. |
| `preciser` | `python tok.py preciser <slug>` | Réécrit les prompts de chaque plan pour coller mot pour mot au texte de la réplique. |
| `tournage` | `python tok.py tournage <slug>` | Génère la fiche détaillée de tournage avec cadrages et replis matériels. |
| `plans` | `python tok.py plans <slug>` | Exporte la liste des prompts prêts à coller dans `plans_a_generer.md`. |
| `navigateur`| `python tok.py navigateur [--site vibes\|flow]` | Lance Google Chrome avec le port de débogage et le profil persistant `~/.tokscript/chrome`. |
| `generer` | `python tok.py generer <slug> [--site vibes\|comfyui] [--auto]` | Pilote Chrome pour soumettre les prompts, attendre le rendu et moissonner les vidéos dans `visuels/`. |
| `comfyui` | `python tok.py comfyui <slug> [--checkpoint ...] [--ecraser]` | Génère tous les plans manquants en local avec ComfyUI sur Apple Silicon (0 quota). |
| `connexion` | `python tok.py connexion [--site vibes]` | Vérifie si la session Chrome est active et si l'utilisateur est bien connecté au studio. |
| `attribuer` | `python tok.py attribuer <slug>` | Analyse par vision IA la planche des variantes générées et attribue le meilleur plan à chaque beat. |
| `traduire` | `python tok.py traduire <slug> [--langue en]` | Traduit le script et génère les sous-titres bilingues ou la voix anglaise. |
| `verifier` | `python tok.py verifier <slug>` | Contrôle technique automatique des fichiers médias (résolution, freeze, noir, durée). |
| `transcript`| `python tok.py transcript <slug>` | Extrait le minutage audio réel pour caler parfaitement les sous-titres. |
| `prompt` | `python tok.py prompt "<sujet>"` | Affiche et copie le prompt complet dans le presse-papiers pour exécution manuelle hors ligne. |
| `coller` | `python tok.py coller "<sujet>"` | Crée un projet à partir d'un script JSON copié dans le presse-papiers. |
| `voix` | `python tok.py voix <slug> [--micros] [--beat hook]` | Enregistre votre vraie voix au micro beat par beat, avec normalisation et suppression des silences. |
| `apercu` | `python tok.py apercu <slug> [--voix fr-FR-RemyMultilingualNeural]` | Génère les voix de synthèse pour chaque beat via Edge-TTS (ou `say` sur macOS). |
| `monter` | `python tok.py monter <slug> [--cadre 9:16\|16:9\|1:1]` | Compile la vidéo complète avec animations, sous-titres incrustés et mixage musical. |
| `etat` | `python tok.py etat <slug>` | Affiche un résumé visuel de l'avancement de chaque étape du projet. |
| `liste` | `python tok.py liste` | Liste tous les projets existants avec leur statut et date. |
| `formats` | `python tok.py formats` | Liste les formats éditoriaux disponibles (standard, tech, enfants, etc.). |
| `chanter` | `python tok.py chanter <slug>` | Génère une voix chantée via l'instance locale ACE-Step 1.5. |
| `studio` | `python tok.py studio` | Affiche l'état du studio Chrome et teste la connexion. |
| `musique` | `python tok.py musique` | Liste les musiques d'ambiance disponibles dans `assets/musique/`. |
| `web` | `python tok.py web [--port 8765]` | Démarre le serveur local et ouvre l'interface web dans le navigateur. |

---

## 🧠 Fonctionnalités avancées

### 1. Moteur CLI Universel (`agy` ou `claude`)

L'écriture de scripts n'utilise aucune clé API payante ni token direct. Le pipeline invoque directement votre CLI local :
- **Antigravity CLI** (`agy`) : Moteur par défaut, rapide et puissant (`gemini-3.8-flash-medium`, `gemini-3.8-flash-high`, `claude-opus-4-6-thinking`).
- **Claude CLI** (`claude`) : Moteur Claude officiel d'Anthropic (`sonnet`, `opus`).

Vous pouvez changer de moteur à tout moment :
```bash
python tok.py nouveau "Pourquoi le ciel est bleu" --cli agy
python tok.py nouveau "L'histoire de Linux" --cli claude
```
Dans l'interface web, le sélecteur « CLI d'écriture » en haut de page mémorise votre préférence dans `data/reglages.json`.

### 2. Isolation des projets sur Vibes.ai

Lorsque vous générez des plans avec `python tok.py generer <slug> --site vibes` ou depuis l'interface web :
1. Le script inspecte la page Vibes.ai.
2. S'il se trouve sur la page d'accueil ou un projet existant, il clique automatiquement sur **« New Project »** / **« Nouveau projet »**.
3. Il nomme immédiatement le projet `Projet <slug> - <horodatage>`.
4. Tous les plans de votre vidéo sont générés dans cet espace étanche, évitant tout mélange avec d'anciens médias.

### 3. Gestion du Rate Limiting (Quotas)

Les studios d'IA limitent la fréquence de génération des vidéos. Le robot intègre une détection intelligente :
- **Analyse continue** : Détection des messages d'erreur et alertes (français et anglais : *"Trop de demandes"*, *"Veuillez patienter avant de générer à nouveau"*, *"Too many requests"*, code HTTP 429, icônes d'erreur SVG).
- **Mise en veille sécurisée** : En cas de blocage, le robot marque une pause automatique de **4 minutes** pour permettre à votre quota de se reconstituer.
- **Compte à rebours temps réel** : Un message est émis toutes les 15 secondes dans les logs et la console web.
- **Indicateurs visuels & sonores** :
  - L'onglet du navigateur passe en `🚫 [Bloqué] tokscript`.
  - Un bandeau rouge d'avertissement clignote dans l'interface web.
  - Un son d'alerte grave (`Basso`) retentit sur macOS.
  - Dès la reprise, le système reprend la génération exactement là où elle s'était arrêtée.

### 4. Bips sonores de notification (macOS)

Pour vous permettre de travailler sur autre chose pendant qu'une tâche longue s'exécute, tokscript utilise les sons système natifs de macOS (`afplay`) :
- 🔔 **Glass** : Succès d'une étape importante (script terminé, plan de tournage prêt, montage vidéo achevé).
- 🎵 **Pop** : Moisson réussie d'un nouveau clip vidéo téléchargé.
- ⚠️ **Basso** : Blocage rate limit détecté, temporisation en cours.
- 🚨 **Sosumi** : Erreur bloquante ou incident nécessitant une intervention.

Un bouton dans l'interface web permet de tester et activer/désactiver les bips d'un clic.

### 5. Génération locale avec ComfyUI (Images SDXL Lightning & Clips Vidéo LTX-Video)

Pour vous affranchir totalement des limitations et blocages de requêtes en ligne :
- **100 % Local & Gratuit** : Tourne directement sur votre Mac (Apple Silicon M1/M2/M3/M4) via l'accélération matérielle Metal (MPS).
- **Zéro Rate Limit** : Aucune pause forcée, aucune clé API payante, nombre illimité de générations.
- **Deux modes au choix** :
  - 🖼️ **Mode Image (SDXL Lightning)** : Génère des images ultra-haute qualité 9:16 (720x1280) en **4 à 8 secondes seulement**, animées avec effet cinématographique dynamique (Ken Burns) lors du montage FFmpeg.
  - 🎬 **Mode Vidéo (LTX-Video)** : Génère de **vrais clips vidéo animés natifs de 5 secondes** (121 images à 24 fps, résolution 480x832 adaptée au format vertical 9:16) en format MP4.
- **Intégration transparente** :
  - **En ligne de commande** :
    ```bash
    # Mode Image par défaut (ultra-rapide) :
    python tok.py comfyui <slug>
    
    # Mode Clips Vidéo animés LTX-Video (5 secondes) :
    python tok.py comfyui <slug> --video
    ```
  - **Dans l'interface Web** :
    1. Sélectionnez `ComfyUI (Local Apple Silicon)` dans la liste déroulante des studios.
    2. Choisissez votre mode dans le menu apparu : `🖼️ Images 9:16 (SDXL Lightning)` ou `🎬 Clips vidéo 5s (LTX-Video)`.
    3. Cliquez sur **« Générer les plans manquants »** ou sur le bouton **« ⚡ »** d'un beat spécifique.
  - Si ComfyUI n'est pas encore lancé, `tokscript` démarre automatiquement le serveur local en arrière-plan.

---

## 📐 Formats et Lignes éditoriales

Les formats sont configurés dans `data/formats.json` et peuvent être étendus :

| Format | Thématique & Style | Durée cible |
|---|---|---|
| `standard` | Culture générale, vulgarisation scientifique, narrateur unique | ~35 s |
| `tech-duo` | Informatique / Programmation, dialogue Maître et Apprenti | ~60 s |
| `kids-histoire` | Enfants — Histoire du soir calme et immersive | ~55 s |
| `kids-conte` | Enfants — Grand conte revisité avec morale | ~75 s |
| `kids-vocabulaire` | Enfants — Découverte de mots et concepts du quotidien | ~40 s |
| `kids-comptine` | Enfants — Comptine éducative rythmée | ~25 s |
| `kids-blague` | Enfants — Devinette ou blague amusante | ~20 s |
| `kids-chanson` | Enfants — Chanson originale en rimes rythmées | ~50 s |

---

## 📁 Arborescence d'un projet

Chaque projet vidéo vit dans son propre sous-dossier dans `projets/<slug>/` :

```
projets/<slug>/
├── script.json              # La source de vérité (beats, répliques, métadonnées)
├── tournage.md              # Fiche pratique de tournage / cadrages
├── plans_a_generer.md       # Prompts prêts pour la génération visuelle
├── visuels/                 # Plans médias : hook.mp4, b1.mp4, b2.jpg, chute.mp4...
├── audio/                   # Prises vocales (hook.wav, b1.wav...)
├── build/                   # Fichiers intermédiaires générés par FFmpeg
└── out/
    ├── <slug>.mp4           # Vidéo finale prête pour publication
    ├── couverture.png       # Miniature / Image de couverture extraite
    └── publication.md       # Texte de légende, hashtags et checklist de vérification
```

---

## 🎨 Personnalisation et Réglages

Tous les réglages par défaut sont centralisés et commentés dans `ts/config.py` :
- **Formats d'image** : 9:16 (1080x1920), 16:9 (1920x1080) ou 1:1 (1080x1080).
- **Typographie des sous-titres** : Déposez vos fichiers `.ttf` (ex: `Outfit-Bold.ttf`, `Inter-Bold.ttf`) dans `assets/fonts/`.
- **Couleurs & Style** : Taille de police, position verticale, couleur du texte, contour noir épais et couleur d'accentuation des mots-clés (`#FFD60A`).
- **Audio & Musique** : Niveau sonore par défaut (`-20 dB`), ratio de ducking automatique (baisse la musique quand la voix parle). Déposez vos musiques dans `assets/musique/`.

---

## 🔒 Confidentialité & Éthique

- Aucun mot de passe ni identifiant personnel n'est stocké dans le code.
- Le profil Chrome est conservé localement sur votre machine dans `~/.tokscript/chrome`.
- Le pipeline marque clairement les pistes audio synthétiques dans la fiche de publication `publication.md` afin de toujours vous rappeler de valider le contenu avant diffusion sur les réseaux.

---

## 📄 Licence

Ce projet est sous licence MIT. Libre à vous de l'adapter, l'étendre et l'utiliser pour vos propres chaînes de contenu.