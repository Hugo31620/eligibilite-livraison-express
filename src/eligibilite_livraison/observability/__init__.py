"""Observabilité : journaux (ADR-0013), traces (ADR-0012) et métriques (ADR-0011, ADR-0014).

Préoccupation transverse : les services métier n'en dépendent pas. Seuls les points d'entrée
(applications FastAPI, CLI) et les adaptateurs d'infrastructure y font appel.
"""

from eligibilite_livraison.config import Settings
from eligibilite_livraison.observability.logs import configure_logging
from eligibilite_livraison.observability.tracing import configure_tracing


def setup_observability(settings: Settings, service: str) -> None:
    """À appeler une fois au démarrage de chaque processus."""
    configure_logging(settings, service)
    configure_tracing(settings, service)
