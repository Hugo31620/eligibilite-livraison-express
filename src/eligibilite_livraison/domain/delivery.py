"""Tâche de préparation d'une livraison, vue par le logisticien (ADR-0010)."""

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict

from eligibilite_livraison.domain.events import OrderReceived, OrderSource
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.domain.prediction import Prediction


class DeliveryLane(str, Enum):
    """File de préparation : l'express part dans la journée, le standard peut attendre."""

    EXPRESS = "express"
    STANDARD = "standard"


class DeliveryTask(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: str
    source: OrderSource
    delivery_date: date
    received_at: datetime
    lane: DeliveryLane
    probability: float
    model_version: str
    order: OrderFeatures
    prepared: bool = False
    prepared_at: datetime | None = None

    @classmethod
    def plan(cls, event: OrderReceived, prediction: Prediction) -> "DeliveryTask":
        lane = DeliveryLane.EXPRESS if prediction.express_eligible else DeliveryLane.STANDARD
        return cls(
            order_id=event.order_id,
            source=event.source,
            delivery_date=event.delivery_date,
            received_at=event.occurred_at,
            lane=lane,
            probability=prediction.probability,
            model_version=prediction.model_version,
            order=event.order,
        )

    @property
    def out_of_stock(self) -> bool:
        return self.order.stock_available == 0
