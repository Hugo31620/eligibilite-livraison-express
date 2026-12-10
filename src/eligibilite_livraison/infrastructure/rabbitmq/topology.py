"""Files RabbitMQ du flux, déclarées à l'identique par le publieur et le consommateur.

    publieurs (API, flux ERP) ──► orders.incoming ──► consommateur (tableau logisticien)
                                        │ message illisible ou en échec
                                        ▼
                                 orders.incoming.dead   (à inspecter, jamais perdu)

- Files **quorum** et **durables** (comme dans le cours) : elles survivent au redémarrage du
  courtier et sont répliquées si RabbitMQ passe en grappe.
- Messages illisibles ou en échec : routés vers une file de messages morts au lieu d'être
  perdus (``auto_ack=False``) ou rejoués en boucle.

Déclarer une file existante avec d'autres arguments est refusé par RabbitMQ : c'est pourquoi la
déclaration n'existe qu'ici (DRY).
"""

from typing import Any

DEFAULT_QUEUE = "orders.incoming"


def dead_letter_queue(queue: str) -> str:
    return f"{queue}.dead"


def declare_topology(channel: Any, queue: str) -> None:
    dead = dead_letter_queue(queue)
    channel.queue_declare(queue=dead, durable=True, arguments={"x-queue-type": "quorum"})
    channel.queue_declare(
        queue=queue,
        durable=True,
        arguments={
            "x-queue-type": "quorum",
            "x-dead-letter-exchange": "",  # échange par défaut : routage direct par nom de file
            "x-dead-letter-routing-key": dead,
        },
    )
