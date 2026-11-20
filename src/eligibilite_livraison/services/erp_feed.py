"""Alimente le flux avec les nouvelles commandes de l'ERP (ADR-0010).

Détection par **micro-batching** : la base analytique MongoDB est un serveur seul, sans jeu
de réplicas, donc sans Change Data Capture (change streams) possible ; elle est en lecture
seule pour l'application (ADR-0008), on ne peut donc pas y ajouter de déclencheur. On lit
toutes les quelques secondes les commandes d'identifiant supérieur au dernier publié
(``ERP-00000001`` < ``ERP-00000002``...), puis on les **publie une à une** dans RabbitMQ : la
suite de la chaîne est événementielle.

Au démarrage, le flux se cale sur le jour le plus récent de la source : l'historique
n'intéresse pas le logisticien. Ensuite, toute commande d'identifiant plus grand est nouvelle,
quelle que soit sa date (le simulateur ERP, relancé, repart par exemple à aujourd'hui).
"""

import logging
from collections.abc import Callable
from datetime import date, datetime

from eligibilite_livraison.abstractions.new_order_source import NewOrderSource
from eligibilite_livraison.abstractions.order_events import OrderEventPublisher
from eligibilite_livraison.domain.events import OrderReceived, OrderSource
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.domain.security import utc_now

logger = logging.getLogger(__name__)


class ErpOrderFeed:
    def __init__(
        self,
        source: NewOrderSource,
        publisher: OrderEventPublisher,
        *,
        page_size: int = 500,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if page_size < 1:
            raise ValueError("page_size doit être strictement positif.")
        self._source = source
        self._publisher = publisher
        self._page_size = page_size
        self._clock = clock
        self._position: str | None = None
        self._current_day: date | None = None

    @property
    def position(self) -> str | None:
        """Dernière commande lue (et publiée si elle était valide)."""
        return self._position

    @property
    def current_day(self) -> date | None:
        """Jour de la dernière commande publiée."""
        return self._current_day

    def poll(self) -> int:
        """Publie tout ce qui est arrivé depuis le dernier passage ; retourne le nombre publié.

        Raises:
            StorageError, EventPublicationError : la position n'avance que jusqu'à la dernière
            commande publiée, le passage suivant reprend exactement là (au moins une fois).
        """
        if self._current_day is None:
            self._current_day = self._source.latest_order_date()
            if self._current_day is None:
                logger.info("Source ERP vide : rien à publier pour l'instant.")
                return 0
            logger.info("Flux calé sur la journée du %s", self._current_day)

        published = 0
        while True:
            # Le filtre de date ne sert qu'au rattrapage initial (pas encore de position).
            since = self._current_day if self._position is None else None
            page = self._source.read_after(self._position, self._page_size, since)
            if page.rejected:
                logger.warning("%d commande(s) ERP invalide(s) écartée(s) du flux", page.rejected)
            for dated in page.orders:
                self._publish(dated.order, dated.order_date)
                self._position = dated.order.order_id
                published += 1
            self._position = page.last_position or self._position
            if len(page.orders) + page.rejected < self._page_size:
                break
        if published:
            logger.info("%d commande(s) publiée(s), dernière : %s", published, self._position)
        return published

    def _publish(self, order: OrderFeatures, order_date: date) -> None:
        if order_date != self._current_day:
            logger.info("Nouvelle journée de livraison : %s", order_date)
            self._current_day = order_date
        self._publisher.publish(
            OrderReceived(
                source=OrderSource.ERP,
                delivery_date=order_date,
                occurred_at=self._clock(),
                order=order,
            )
        )
