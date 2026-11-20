"""Nouvelles commandes de l'ERP lues dans la base analytique MongoDB (ADR-0008, ADR-0010).

Lecture seule, comme ``MongoErpDatasetSource`` : uniquement des ``find``. Les documents sont
traduits par la couche anti-corruption avant de quitter l'adaptateur : le flux ne transporte
jamais le format de l'ERP.
"""

from datetime import date, datetime, time
from typing import Any

import pandas as pd
from pymongo.errors import PyMongoError

from eligibilite_livraison.abstractions.new_order_source import (
    DatedOrder,
    NewOrderSource,
    OrderLogPage,
)
from eligibilite_livraison.domain.errors import StorageError
from eligibilite_livraison.domain.features import FEATURE_COLUMNS
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.infrastructure.erp.translation import (
    DATE_COLUMN,
    ID_COLUMN,
    translate_erp_orders,
)


class MongoErpNewOrderSource(NewOrderSource):
    def __init__(self, collection: Any) -> None:
        self._collection = collection

    def latest_order_date(self) -> date | None:
        try:
            document = self._collection.find_one(
                {DATE_COLUMN: {"$ne": None}},
                {"_id": 0, DATE_COLUMN: 1},
                sort=[(DATE_COLUMN, -1)],
            )
        except PyMongoError as error:
            raise StorageError(f"Lecture de la source ERP impossible : {error}") from error
        return None if document is None else document[DATE_COLUMN].date()

    def read_after(self, position: str | None, limit: int, since: date | None) -> OrderLogPage:
        query: dict[str, Any] = {}
        if position is not None:
            query[ID_COLUMN] = {"$gt": str(position)}  # str() : jamais un opérateur injecté
        if since is not None:
            query[DATE_COLUMN] = {"$gte": datetime.combine(since, time.min)}
        try:
            documents = list(
                self._collection.find(query, {"_id": 0}).sort(ID_COLUMN, 1).limit(limit)
            )
        except PyMongoError as error:
            raise StorageError(f"Lecture de la source ERP impossible : {error}") from error
        if not documents:
            return OrderLogPage(last_position=position)

        translated, report = translate_erp_orders(pd.DataFrame(documents))
        orders = [
            DatedOrder(
                order=OrderFeatures(
                    order_id=row[ID_COLUMN], **{column: row[column] for column in FEATURE_COLUMNS}
                ),
                order_date=pd.Timestamp(row[DATE_COLUMN]).date(),
            )
            for row in translated.to_dict("records")
        ]
        return OrderLogPage(
            orders=orders, last_position=documents[-1][ID_COLUMN], rejected=report.rejected
        )
