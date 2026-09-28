"""Arrêt propre d'une tâche de fond.

Le pipeline ne connaît pas le serveur : il ne peut pas demander « suis-je
annulé ? » à une couche qu'il ignore. On passe donc par un drapeau attaché au
THREAD qui exécute la tâche — chaque étape longue le consulte entre deux
morceaux de travail, et s'arrête là où l'arrêt ne casse rien.

On n'interrompt jamais un travail en cours : tuer une génération au milieu
d'un téléchargement laisserait un fichier tronqué. On s'arrête entre deux plans.
"""
from __future__ import annotations

import threading

_drapeaux: dict[int, threading.Event] = {}
_verrou = threading.Lock()


def inscrire() -> threading.Event:
    """Crée le drapeau d'arrêt du thread courant, et le rend."""
    evenement = threading.Event()
    with _verrou:
        _drapeaux[threading.get_ident()] = evenement
    return evenement


def retirer() -> None:
    with _verrou:
        _drapeaux.pop(threading.get_ident(), None)


def arret_demande() -> bool:
    """Le travail en cours doit-il s'arrêter à la prochaine occasion ?"""
    with _verrou:
        evenement = _drapeaux.get(threading.get_ident())
    return bool(evenement and evenement.is_set())


class Arret(Exception):
    """Levée quand l'utilisateur a demandé l'arrêt. Ce n'est pas une erreur."""


def verifier() -> None:
    """Lève `Arret` si l'arrêt a été demandé. À appeler entre deux étapes."""
    if arret_demande():
        raise Arret("arrêt demandé")
