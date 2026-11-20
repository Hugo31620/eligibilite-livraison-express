# ADR-0010 — Comment alimenter en temps réel le poste du logisticien

**Status :** Accepté
**Date :** 20/11/2026

## Contexte

Le logisticien prépare chaque jour les livraisons. Il doit voir **les commandes du jour dès
qu'elles arrivent**, déjà classées par le modèle : express (départ dans la journée) ou
standard. Aujourd'hui, la prédiction n'a lieu que si quelqu'un appelle l'API, et
`POST /v1/orders` promet dans le contrat une « mise en file d'attente pour prédiction », qui
n'existait pas encore (README, séance 4).

Les commandes arrivent par deux chemins :

1. **l'ERP**, répliqué dans la base analytique MongoDB par l'ETL (ADR-0008) ;
2. **l'API**, `POST /v1/orders` (collection `api_orders`).

Contraintes :

- latence de l'ordre de quelques secondes : c'est de la **logistique opérationnelle**, un
  traitement par lot la nuit (chemin froid, ADR-0009) ne convient pas (cours 5) ;
- MongoDB analytique est **en lecture seule** pour l'application, sans jeu de réplicas, et
  maintenu par un alternant sur le départ (ADR-0008) : on ne peut pas y ajouter de
  déclencheur ni compter sur une configuration avancée ;
- aucune commande ne doit être perdue si un composant redémarre ;
- moindre privilège (ADR-0006, ADR-0007) et simplicité (un seul flux, une seule interface).

## Options considérées

### Détecter l'arrivée d'une commande de l'ERP

| Option | Avantage | Inconvénient |
|---|---|---|
| A. **Change Data Capture** (change streams MongoDB, Debezium) | Très réactif, sans scrutation | Change streams impossibles sur un MongoDB **seul** (jeu de réplicas obligatoire) ; Debezium = Kafka Connect à exploiter ; dans les deux cas, modifier une base qu'on ne maîtrise pas |
| B. **Micro-batching** : relire toutes les N secondes les commandes d'identifiant supérieur au dernier lu | Fonctionne sur la base telle qu'elle est, en lecture seule ; identifiants ERP croissants (`ERP-00000001`…) ; quelques lignes de code | Latence = N secondes ; une requête par passage même s'il n'y a rien |
| C. Déclencheur dans l'ERP ou l'ETL | Événement à la source | Hors de notre périmètre : l'ERP n'a plus d'administrateur, l'ETL n'est pas documenté |

### Acheminer les commandes jusqu'au logisticien

| Option | Avantage | Inconvénient |
|---|---|---|
| D. L'interface interroge directement MongoDB et l'API | Rien à installer | Chaque poste multiplie les requêtes sur la base ; la prédiction est refaite à chaque affichage ; deux sources à fusionner côté interface |
| E. **RabbitMQ, Publisher / Consumer** (file de travail AMQP, module Pika) | Découple producteurs et consommateur ; messages **persistants** et **acquittés** ; reprise après panne ; console d'administration ; image Docker officielle ; vu en cours | Un service de plus à exploiter ; livraison « au moins une fois » (doublons possibles) |
| F. RabbitMQ en **Publish / Subscribe** (échange `fanout`, une file par abonné) | Plusieurs consommateurs différents reçoivent tout | Inutile tant qu'il n'y a qu'un consommateur ; duplication des messages (cours 5) |
| G. Kafka / Redis Streams | Historique rejouable, très gros débits | Surdimensionné pour quelques commandes par minute ; plus lourd à exploiter |

## Décision

**B + E : détection par micro-batching, puis acheminement événementiel par RabbitMQ en
Publisher / Consumer.** C'est une architecture Lambda réduite au « chemin chaud » : le chemin
froid (réentraînement, ADR-0009) reste planifié.

```text
ERP ─ETL─► MongoDB analytique ──► express-erp-feed ──┐  (micro-batch, toutes les N s)
                                                     ▼
client ──► API  POST /v1/orders ──────────────► RabbitMQ  orders.incoming (quorum, durable)
                                                     │ message illisible ou en échec
                                                     ├──────► orders.incoming.dead
                                                     ▼
                               logistics : prédiction ─► tableau ─SSE─► navigateurs
```

- **Publieurs** : `express-erp-feed --watch` (service `erp-feed`) et l'API. Le message
  `order.received` ne contient que le vocabulaire du domaine (version de schéma `1`) : la
  traduction de l'ERP reste dans la couche anti-corruption (ADR-0008).
- **Consommateur** : le service `logistics` prédit (même modèle, même `MODEL_VERSION` que
  l'API), classe la commande express / standard et la pose sur le tableau du jour. Les
  navigateurs sont prévenus par **Server-Sent Events** à chaque changement : pas de
  scrutation côté poste.
- **Fiabilité** :
  - files **quorum et durables**, messages **persistants**, publication **confirmée** par le
    courtier (publisher confirms) ;
  - `auto_ack=False` : un message n'est retiré qu'**après** son traitement (avec
    `auto_ack=True`, comme dans l'exemple du cours, un plantage le perdrait) ;
  - message illisible ou en erreur → **file de messages morts** `orders.incoming.dead`, à
    inspecter dans la console ; modèle pas encore entraîné → message remis en file ;
  - le flux ERP n'avance sa position qu'après une publication réussie : après une panne, il
    reprend exactement là où il s'était arrêté ;
  - livraison « au moins une fois » : le tableau est **idempotent** (une commande reçue deux
    fois n'apparaît qu'une fois, et le travail du logisticien est conservé).
- **Journée du logisticien** : le flux se cale au démarrage sur le jour le plus récent de
  l'ERP et ignore l'historique. Le tableau garde `LOGISTICS_DAYS_KEPT` jours (14).
  Dans le simulateur fourni, chaque lot de commandes porte la date du lendemain : l'interface
  suit donc la journée en cours par défaut, et on peut épingler un jour.
- **Sécurité** : RabbitMQ authentifié, sans port publié en prod ; le tableau n'a accès qu'au
  modèle et au courtier (**aucune URI MongoDB**) ; interface publiée sur `127.0.0.1`
  seulement ; `RABBITMQ_URL` n'apparaît jamais dans les logs (`repr=False`).
- Sans `RABBITMQ_URL` (dev, tests), le flux est simplement désactivé.

## Conséquences

- `POST /v1/orders` tient enfin la promesse du contrat : la commande est persistée **puis**
  mise en file. Si RabbitMQ est indisponible, la commande reste acceptée (202, le stockage
  fait foi) et l'incident est journalisé : **elle n'apparaîtra pas sur le tableau**. Limite
  assumée ; la correction propre est le patron *transactional outbox* (publier depuis
  `api_orders`), à faire si ce cas se produit en pratique.
- Latence de bout en bout pour l'ERP : `ERP_FEED_INTERVAL_SECONDS` (5 s en prod, 2 s en
  test) + quelques millisecondes. Pour l'API : immédiate.
- **Le tableau est en mémoire** : un redémarrage du service `logistics` vide l'écran (les
  messages déjà acquittés ne sont pas rejoués) et perd les coches « préparée ». Acceptable
  pour une démonstration ; en production réelle, persister le tableau (collection dédiée)
  avant la mise en service.
- Un seul consommateur : plusieurs postes ouverts voient le même tableau (ils lisent le
  service, pas la file). Pour un second usage du flux (alertes, tableau de bord BI), passer à
  un échange `fanout` (option F) sans toucher aux publieurs.
- Nouvelle dépendance : `pika`. Tests : adaptateurs testés sans courtier, et un vrai
  RabbitMQ en CI (`RABBITMQ_TEST_URL`).
- Le tableau n'a pas d'authentification propre : il n'est joignable que depuis l'hôte
  (VPN / bastion). Avant une ouverture plus large, le placer derrière le SSO de l'entreprise.
- Cloud (ADR-0004) : Azure Service Bus parle AMQP 1.0 et non 0-9-1 (Pika) ; on garderait
  donc RabbitMQ en conteneur (Azure Container Apps), ou on écrirait un second adaptateur
  `OrderEventPublisher` / `OrderEventConsumer`, sans toucher au reste du code.
