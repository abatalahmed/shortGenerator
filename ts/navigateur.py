"""Session Chrome pilotée, pour les sites de génération vidéo sans API.

Deux règles de conception :

1. **Aucun mot de passe ne transite ici.** Le navigateur s'ouvre sur un profil
   Chrome dédié, persistant : tu t'y connectes une fois à la main, la session
   reste valable pour les lancements suivants. Le script ne saisit jamais
   d'identifiants et ne touche pas à ton profil Chrome habituel.
2. **Aucun contournement.** Si une vérification anti-robot ou un écran de
   connexion apparaît, le script s'arrête et te rend la main — il n'essaie ni de
   la résoudre ni de la contourner.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from .utils import Echec, avertir, info

PROFILS = Path.home() / ".tokscript"
PROFIL = PROFILS / "chrome"          # profil historique, conservé


def profil(nom: str | None = None) -> Path:
    """Dossier d'un profil nommé. Chaque site a le sien, pour rester connecté
    aux deux en même temps sans qu'ils se marchent dessus."""
    return PROFILS / (nom or "chrome")
CHROME_SYSTEME = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
ATTENTE_DEFAUT = 30

# Caches inutiles à la session : les sauter divise le temps de copie par dix.
SANS_INTERET = shutil.ignore_patterns(
    "Cache", "Code Cache", "GPUCache", "CacheStorage", "ShaderCache",
    "GrShaderCache", "DawnCache", "DawnWebGPUCache", "component_crx_cache",
    "blob_storage", "Crashpad", "optimization_guide*",
)


def profils_disponibles() -> list[tuple[str, str, str]]:
    """(dossier, nom affiché, compte) des profils du Chrome de la machine."""
    etat = CHROME_SYSTEME / "Local State"
    if not etat.exists():
        return []
    try:
        cache = json.loads(etat.read_text(encoding="utf-8"))["profile"]["info_cache"]
    except (json.JSONDecodeError, KeyError):
        return []
    return sorted((dossier, val.get("name", "?"), val.get("user_name", ""))
                  for dossier, val in cache.items()
                  if (CHROME_SYSTEME / dossier).is_dir())


def chrome_en_cours() -> bool:
    return subprocess.run(["pgrep", "-x", "Google Chrome"],
                          capture_output=True).returncode == 0


def copier_profil(dossier: str, cible: Path = PROFIL) -> str:
    """Recopie un profil Chrome dans le profil dédié.

    Attention : **la session Google ne suit pas.** Les cookies sont chiffrés par
    une clé du trousseau liée au dossier d'origine ; la copie s'ouvre déconnectée.
    Utile pour repartir des extensions ou des préférences, pas pour éviter de
    fermer Chrome — pour ça, voir `ouvrir_profil_systeme`.
    """
    source = CHROME_SYSTEME / dossier
    if not source.is_dir():
        raise Echec(f"Profil introuvable : {source}")
    destination = cible / dossier
    if destination.exists():
        info(f"profil déjà copié : {destination}")
        return dossier
    if chrome_en_cours():
        avertir("Chrome tourne : la copie peut attraper une session incomplète. "
                "En cas d'échec de connexion, ferme Chrome et supprime "
                f"{destination} pour recommencer.")
    cible.mkdir(parents=True, exist_ok=True)
    etat = CHROME_SYSTEME / "Local State"
    if etat.exists():
        shutil.copy2(etat, cible / "Local State")
    info(f"copie du profil « {dossier} »…")
    shutil.copytree(source, destination, ignore=SANS_INTERET,
                    dirs_exist_ok=True, symlinks=True)
    taille = sum(f.stat().st_size for f in destination.rglob("*") if f.is_file())
    info(f"copié ({taille / 1e6:.0f} Mo) dans {destination}")
    return dossier


# Cookies d'authentification Google. On ne lit que leurs NOMS : les valeurs
# restent chiffrées et ne sont jamais déchiffrées ici.
COOKIES_SESSION = ("SID", "HSID", "SSID", "APISID", "SAPISID",
                   "__Secure-1PSID", "__Secure-3PSID")


def session_active(profil: Path = PROFIL, sous_profil: str = "Default") -> tuple[bool, str]:
    """Le profil contient-il une session Google utilisable ?

    Répond sans ouvrir de navigateur, en regardant si les cookies
    d'authentification sont présents dans la base du profil.
    """
    import shutil as _shutil
    import sqlite3
    import tempfile

    base = profil / sous_profil / "Cookies"
    if not base.exists():
        base = profil / sous_profil / "Network" / "Cookies"
    if not base.exists():
        return False, "aucune base de cookies — le profil n'a jamais servi"
    copie = Path(tempfile.mkdtemp()) / "cookies"
    try:
        _shutil.copy2(base, copie)
        with sqlite3.connect(copie) as con:
            noms = {n for (n,) in con.execute(
                "select name from cookies where host_key like '%google.com'")}
    except (OSError, sqlite3.Error) as e:
        return False, f"base de cookies illisible ({e})"
    finally:
        _shutil.rmtree(copie.parent, ignore_errors=True)

    trouves = sorted(noms & set(COOKIES_SESSION))
    if trouves:
        return True, f"session présente ({', '.join(trouves[:3])}…)"
    if noms:
        return False, (f"{len(noms)} cookies Google mais aucun d'authentification — "
                       "la connexion a été commencée puis abandonnée")
    return False, "aucun cookie Google"


def connexion_manuelle(url: str, profil: Path = PROFIL) -> None:
    """Ouvre le profil dédié dans un Chrome ORDINAIRE, pour s'y connecter.

    C'est la pièce qui manquait. Google refuse la connexion dans une fenêtre
    pilotée par Selenium, et les cookies d'un profil copié sont illisibles
    ailleurs que dans leur dossier d'origine. En lançant Chrome normalement sur
    le dossier dédié, la connexion se fait sans automatisation, et les cookies
    naissent au bon endroit : Selenium les retrouve ensuite intacts.

    Ton Chrome habituel n'est ni fermé ni touché — c'est une seconde instance,
    sur son propre dossier.
    """
    profil.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["open", "-na", "Google Chrome", "--args",
         f"--user-data-dir={profil}", "--no-first-run",
         "--no-default-browser-check", url],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise Echec(f"Chrome n'a pas pu s'ouvrir : {r.stderr.strip()}")
    info("Une fenêtre Chrome ordinaire vient de s'ouvrir sur le profil dédié.")
    info("Connecte-toi normalement, vérifie que le site te reconnaît, puis FERME")
    info("cette fenêtre — Selenium réutilisera la session ensuite.")


PORT_DEBOGAGE = 9222


def lancer_pour_attache(url: str, profil_dossier: Path | None = None,
                        port: int = PORT_DEBOGAGE) -> None:
    """Lance un Chrome ORDINAIRE, avec le débogage ouvert, et le laisse ouvert.

    Différence essentielle avec un Chrome lancé par chromedriver : celui-ci ne
    porte aucun drapeau d'automatisation, `navigator.webdriver` y vaut false, et
    c'est toi qui t'y connectes. Le débogage distant est une fonction
    documentée de Chrome, autorisée hors dossier de profil par défaut — ce que
    nous respectons en travaillant sur le profil dédié.

    Rien n'est masqué ni falsifié : si Google refuse malgré tout, c'est la fin
    de la route côté automatisation.
    """
    dossier = profil_dossier or PROFIL
    dossier.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["open", "-na", "Google Chrome", "--args",
         f"--user-data-dir={dossier}", f"--remote-debugging-port={port}",
         "--no-first-run", "--no-default-browser-check", url],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise Echec(f"Chrome n'a pas pu s'ouvrir : {r.stderr.strip()}")
    info(f"Chrome ouvert sur {dossier.name}, débogage sur le port {port}.")
    info("Connecte-toi si besoin, ouvre le studio, et LAISSE la fenêtre ouverte.")


def attacher(port: int = PORT_DEBOGAGE):
    """Reprend la main sur le Chrome déjà lancé, sans en démarrer un autre."""
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as e:
        raise Echec("Selenium n'est pas installé.") from e
    options = Options()
    options.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
    try:
        return webdriver.Chrome(options=options)
    except Exception as e:
        raise Echec(
            f"Aucun Chrome à rejoindre sur le port {port} : {e}\n"
            f"    Lance-le d'abord :  python tok.py navigateur --site <nom>"
        ) from None


def ouvrir_profil_systeme(telechargements: Path, sous_profil: str, visible: bool = True):
    """Impossible depuis Chrome 136 : le dossier de profil par défaut est protégé.

    Chrome refuse le débogage distant — donc tout pilotage — quand
    `--user-data-dir` désigne son dossier de données habituel :

        DevTools remote debugging requires a non-default data directory.

    C'est une protection contre le vol de cookies par CDP, et elle ne se
    contourne pas. Un profil déjà connecté du Chrome système est donc
    inutilisable ici, même Chrome fermé : il faut un dossier dédié, connecté via
    `connexion_manuelle`.
    """
    raise Echec(
        "Chrome interdit le pilotage de son dossier de profil habituel "
        "(protection contre le vol de cookies, depuis Chrome 136).\n"
        "    Connecte-toi une fois sur le profil dédié :\n"
        "        python tok.py connexion --site flow\n"
        "    puis vérifie :\n"
        "        python tok.py session"
    )


def ouvrir(telechargements: Path, profil: Path = PROFIL, visible: bool = True,
           sous_profil: str | None = None):
    """Ouvre Chrome sur le profil dédié, téléchargements dirigés vers le projet."""
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as e:
        raise Echec("Selenium n'est pas installé : pip install -r requirements.txt") from e

    profil.mkdir(parents=True, exist_ok=True)
    telechargements.mkdir(parents=True, exist_ok=True)

    options = Options()
    options.add_argument(f"--user-data-dir={profil}")
    if sous_profil:
        options.add_argument(f"--profile-directory={sous_profil}")
    options.add_argument("--window-size=1400,1000")
    if not visible:
        # Les sites de génération refusent souvent les sessions sans interface :
        # le mode invisible est là pour les relances, pas pour la connexion.
        options.add_argument("--headless=new")
    options.add_experimental_option("prefs", {
        "download.default_directory": str(telechargements),
        "download.prompt_for_download": False,
        "profile.default_content_setting_values.automatic_downloads": 1,
    })
    try:
        return webdriver.Chrome(options=options)
    except Exception as e:
        raise Echec(f"Chrome n'a pas démarré : {e}") from None


def attendre_fichier(dossier: Path, avant: set[Path], delai: int = 600,
                     extensions=(".mp4", ".webm", ".mov")) -> Path:
    """Attend qu'un nouveau fichier fini apparaisse dans le dossier de téléchargement."""
    limite = time.time() + delai
    while time.time() < limite:
        nouveaux = {f for f in dossier.iterdir()
                    if f.suffix.lower() in extensions and f not in avant}
        for f in nouveaux:
            # Chrome écrit d'abord un .crdownload : taille stable = fichier complet.
            t = f.stat().st_size
            time.sleep(1.2)
            if f.exists() and f.stat().st_size == t > 0:
                return f
        time.sleep(1.5)
    raise Echec(f"Aucun fichier téléchargé en {delai}s.")


def inspecter(driver) -> str:
    """Liste les champs et boutons de la page — pour écrire ou réparer un sélecteur."""
    script = """
    const vus = [];
    for (const e of document.querySelectorAll(
        'textarea, input, button, [role=button], [contenteditable=true]')) {
      const r = e.getBoundingClientRect();
      if (r.width < 8 || r.height < 8) continue;
      vus.push([e.tagName.toLowerCase(),
                e.id ? '#' + e.id : '',
                (e.getAttribute('aria-label') || '').slice(0, 60),
                (e.getAttribute('placeholder') || '').slice(0, 60),
                (e.innerText || '').trim().slice(0, 40).replace(/\\s+/g, ' '),
                (e.className || '').toString().slice(0, 50)].join(' | '));
    }
    return vus.slice(0, 80).join('\\n');
    """
    return driver.execute_script(script) or "(aucun élément interactif trouvé)"


def page_bloquee(driver) -> str | None:
    """Détecte un écran de connexion ou une vérification anti-robot."""
    url = (driver.current_url or "").lower()
    if any(m in url for m in ("accounts.google.com", "/signin", "/login", "sorry/index")):
        return "écran de connexion"
    try:
        corps = (driver.find_element("tag name", "body").text or "").lower()
    except Exception:
        return None
    for marque in ("captcha", "vérifiez que vous n'êtes pas un robot",
                   "verify you are human", "unusual traffic"):
        if marque in corps:
            return "vérification anti-robot"
    return None


def garde(driver) -> None:
    """S'arrête proprement si la page demande une intervention humaine."""
    if raison := page_bloquee(driver):
        raise Echec(
            f"La page affiche un {raison}. Règle-le toi-même dans la fenêtre Chrome "
            "ouverte, puis relance la commande — le script ne franchit pas ces écrans."
        )
    info("page accessible")
