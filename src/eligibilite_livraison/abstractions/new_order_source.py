"""Port : commandes de l'ERP lues dans leur ordre d'arrivée, pour alimenter le flux (ADR-0010)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date

from eligibilite_livraison.domain.order import OrderFeatures


@dataclass(frozen=True)
class DatedOrder:
    """Commande déjà traduite dans le vocabulaire du domaine, avec son jour de livraison."""

    order: OrderFeatures
    order_date: date


@dataclass(frozen=True)
class OrderLogPage:
    """Une page du journal des commandes.

    ``last_position`` est l'identifiant de la dernière ligne LUE, même rejetée : la lecture
    suivante repart après elle, une ligne invalide n'est jamais relue en boucle.
    """

    orders: list[DatedOrder] = field(default_factory=list)
    last_position: str | None = None
    rejected: int = 0


class NewOrderSource(ABC):
    @abstractmethod
    def latest_order_date(self) -> date | None:
        """Jour le plus récent présent dans la source, ``None`` si elle est vide."""

    @abstractmethod
    def read_after(self, position: str | None, limit: int, since: date | None) -> OrderLogPage:
        """Commandes d'identifiant strictement supérieur à ``position``, datées de ``since``
        ou après, dans l'ordre croissant des identifiants (``limit`` lignes au plus).

        Raises:
            StorageError: la source ne répond pas.
        """
