"""Événements du flux temps réel (ADR-0010).

Un message ne contient que le vocabulaire du domaine : un consommateur ne connaît jamais le
format de l'ERP (couche anti-corruption, ADR-0008) et ne sait pas non plus quel transport
(RabbitMQ aujourd'hui) l'a acheminé.
"""

from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from eligibilite_livraison.domain.order import OrderFeatures


class OrderSource(str, Enum):
    """Origine d'une commande : reçue par l'API ou remontée par l'ERP."""

    API = "api"
    ERP = "erp"


class OrderReceived(BaseModel):
    """Une commande vient d'arriver : elle est à préparer le jour ``delivery_date``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Versionné dès le départ : un consommateur refuse un format qu'il ne connaît pas.
    schema_version: Literal[1] = 1
    event_type: Literal["order.received"] = "order.received"
    source: OrderSource
    delivery_date: date
    occurred_at: datetime
    order: OrderFeatures = Field(description="Commande dont l'identifiant est renseigné")

    @model_validator(mode="after")
    def _order_id_is_required(self) -> "OrderReceived":
        if self.order.order_id is None:
            raise ValueError("Un événement porte toujours une commande identifiée.")
        return self

    @property
    def order_id(self) -> str:
        return str(self.order.order_id)
