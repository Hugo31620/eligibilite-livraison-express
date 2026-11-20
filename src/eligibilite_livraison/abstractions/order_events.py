"""Ports du flux temps réel (ADR-0010) : publier et consommer des commandes reçues."""

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable

from eligibilite_livraison.domain.events import OrderReceived

OrderEventHandler = Callable[[OrderReceived], object]


class OrderEventPublisher(ABC):
    """Confie un événement au flux. Ne sait pas qui le consommera (Publisher / Consumer)."""

    @abstractmethod
    def publish(self, event: OrderReceived) -> None:
        """Publie l'événement de façon durable.

        Raises:
            EventPublicationError: le courtier n'a pas confirmé la réception du message.
        """

    def close(self) -> None:  # noqa: B027 - facultatif : seuls certains adaptateurs ont une connexion
        """Libère la connexion éventuelle."""


class OrderEventConsumer(ABC):
    """Livre chaque événement au ``handler``, jusqu'à ce que ``stop`` soit levé.

    Contrat de livraison « au moins une fois » : un message n'est retiré du flux qu'après
    le succès du ``handler``, qui doit donc être idempotent. Si le ``handler`` lève
    ``ModelUnavailableError``, le message est remis plus tard ; toute autre erreur, ou un
    message illisible, l'écarte dans une file de messages morts (jamais perdu, jamais rejoué
    en boucle).
    """

    @abstractmethod
    def run(self, handler: OrderEventHandler, stop: threading.Event) -> None:
        """Consomme le flux (appel bloquant), en se reconnectant si le courtier tombe."""
