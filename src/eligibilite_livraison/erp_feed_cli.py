"""Publication des nouvelles commandes de l'ERP dans le flux : ``express-erp-feed`` (ADR-0010).

- ``express-erp-feed`` : un passage, puis sortie ;
- ``express-erp-feed --watch`` : un passage toutes les ``ERP_FEED_INTERVAL_SECONDS``
  (service ``erp-feed`` des fichiers docker compose).
"""

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Sequence

from eligibilite_livraison.config import Settings
from eligibilite_livraison.domain.errors import DomainError
from eligibilite_livraison.infrastructure.factory import (
    build_event_publisher,
    build_new_order_source,
)
from eligibilite_livraison.observability import setup_observability
from eligibilite_livraison.observability.metrics import (
    ERP_FEED_POLLS,
    register_app_info,
    serve_metrics,
)
from eligibilite_livraison.services.erp_feed import ErpOrderFeed

SERVICE_NAME = "express-erp-feed"

logger = logging.getLogger("express-erp-feed")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="express-erp-feed",
        description="Publie les nouvelles commandes de l'ERP dans RabbitMQ (ADR-0010).",
    )
    parser.add_argument("--watch", action="store_true", help="Publier en continu.")
    return parser.parse_args(argv)


def run_once(feed: ErpOrderFeed) -> bool:
    """Un passage. Retourne False en cas d'échec (journalisé, jamais silencieux)."""
    try:
        feed.poll()
    except DomainError as error:
        ERP_FEED_POLLS.labels(outcome="error").inc()
        logger.error("Passage du flux ERP en échec, reprise au prochain tour : %s", error)
        return False
    ERP_FEED_POLLS.labels(outcome="ok").inc()
    return True


def main(argv: Sequence[str] | None = None, *, stop: threading.Event | None = None) -> int:
    args = _parse_args(argv)
    try:
        settings = Settings.from_env()
        setup_observability(settings, SERVICE_NAME)
        settings.require_rabbitmq_url()
        feed = ErpOrderFeed(build_new_order_source(settings), build_event_publisher(settings))
    except DomainError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1

    if not args.watch:
        return 0 if run_once(feed) else 1

    register_app_info(settings.env)
    serve_metrics(settings.metrics_port)
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
    logger.info("Flux ERP démarré : un passage toutes les %d s", settings.erp_feed_interval_seconds)
    while not stop.is_set():
        run_once(feed)
        stop.wait(settings.erp_feed_interval_seconds)
    logger.info("Flux ERP arrêté (dernière commande lue : %s).", feed.position)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
