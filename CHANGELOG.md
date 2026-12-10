# Changelog

Toutes les modifications notables de ce projet sont consignées ici.

Le format suit [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) et le projet
respecte le [Semantic Versioning](https://semver.org/lang/fr/). La version de
l'application est indépendante de celle du modèle (`MODEL_VERSION`, ADR-0002).

## [Unreleased]

## [1.4.0] - 2026-12-10

Première version publiée sur `ghcr.io` depuis la 1.1.2 : elle contient aussi les
nouveautés des sections 1.2.0 et 1.3.0, qui n'avaient pas été taguées.

### Added

- `docs/architecture.md` : schémas des composants, de la supervision, des environnements et
  de la cible Azure.
- `docs/ci-cd.md` : chemin du commit à la production, jobs de CI, tests de la pipeline de
  données, secrets, Blue/Green.
- `docs/budget.md` : estimation du coût mensuel (test et production) et leviers chiffrés.
- `docs/rgpd.md` : inventaire des données, principes de l'article 5, durées de
  conservation, article 22, registre des traitements, plan d'action, AI Act.
- `docs/grille-evaluation.md` : correspondance entre le barème et le dépôt.
- CI : validation de la configuration nginx (`nginx -t`).

### Fixed

- `.env.prod.example` épinglait l'image `1.2.0`, jamais publiée : il pointe désormais
  sur `1.4.0`, comme les valeurs par défaut des fichiers compose et le README.

### Security

- Journal d'accès nginx : adresse IP **tronquée** (IPv4 /24, IPv6 /48), sans User-Agent ni
  paramètres de requête. Les refus de limitation de débit ne sont plus écrits avec l'IP
  complète dans le journal d'erreurs.

## [1.3.0] - 2026-12-08

### Added

- **Séance 7 — observabilité** (ADR-0011 à ADR-0014 ; ADR-0008 à 0011 du cours)
  - Métriques Prometheus : méthode RED par middleware ASGI (`http_requests_total`,
    `http_request_duration_seconds`), flux RabbitMQ (publication, consommation par issue,
    délai arrivée → tableau), flux ERP, réentraînement ; `GET /metrics` sur l'API et le
    tableau du logisticien, `METRICS_PORT` pour `erp-feed` et `retrainer`.
  - SLI / SLO (disponibilité 99,5 %, latence p95 < 200 ms, fraîcheur du flux < 30 s) et
    règles d'alerte versionnées, dont le *burn rate* du budget d'erreur.
  - Traces OpenTelemetry : span par requête (nommé par modèle de route), `model.predict`,
    publication et consommation RabbitMQ ; contexte W3C `traceparent` propagé en HTTP et dans
    les en-têtes AMQP ; export OTLP vers Jaeger ; en-tête de réponse `X-Trace-Id`.
  - Journaux JSON sur une ligne avec `trace_id` / `span_id`, journal d'accès unique, événements
    `event_type` (`http.request`, `ml.model_loaded`, `ml.drift`, `ml.model_evaluation`),
    copie fichier tournante (`LOG_FILE`).
  - Suivi du modèle : décisions, distribution des probabilités, durée d'inférence, **dérive
    PSI** par variable sur une fenêtre glissante, contre un profil de référence enregistré
    avec le modèle (`reference_profile` dans `metadata.json`) ; évaluation **a posteriori**
    du dernier modèle sur les commandes récentes étiquetées par `express-retrain`, alerte à
    −5 points de ROC AUC.
  - `docker-compose.observability.yml` : Prometheus, Grafana (tableau provisionné), Jaeger,
    et ELK + vue Kibana automatique (profil `logs`).
  - CI : validation du compose de monitoring et `promtool check` des règles.
  - `docs/observability.md` : SLO, diagnostic alerte → trace → journaux, démonstration.

### Changed

- Journaux de tous les processus configurés par un seul module ; format JSON par défaut
  dans l'image Docker (`LOG_FORMAT=json`), journal d'accès d'uvicorn remplacé par celui du
  middleware.
- Nouvelles dépendances : `prometheus-client`, `opentelemetry-api`, `opentelemetry-sdk`,
  `opentelemetry-exporter-otlp-proto-http`.
- Les modèles entraînés à partir de cette version enregistrent un profil de référence ; les
  plus anciens restent servis, sans calcul de dérive.

### Security

- `/metrics` n'est pas routé par le proxy (404) : réseau interne uniquement.
- Journaux sans IP, corps de requête ni clé d'API ; interfaces de monitoring liées à
  `127.0.0.1`.

## [1.2.0] - 2026-11-20

### Added

- **Séances 5 et 6 — flux temps réel et poste du logisticien** (ADR-0010)
  - RabbitMQ en Publisher / Consumer (module Pika) : file quorum durable `orders.incoming`,
    messages persistants, publication confirmée, file de messages morts
    `orders.incoming.dead`.
  - `express-erp-feed [--watch]` (service `erp-feed`) : détection des nouvelles commandes de
    l'ERP par micro-batching sur la base analytique, publiées une à une ; reprise exacte après
    une panne.
  - Tableau de préparation des livraisons du jour (service `logistics`, port 8090) :
    classement express / standard par le modèle, ruptures de stock, bouton « Préparée »,
    mise à jour en direct par Server-Sent Events.
  - Événement `order.received` versionné, ports `OrderEventPublisher`, `OrderEventConsumer`
    et `NewOrderSource`.
  - Fichiers compose de test et de prod : services `rabbitmq`, `erp-feed`, `logistics`.
  - CI : tests du flux sur un vrai RabbitMQ (`RABBITMQ_TEST_URL`).

### Changed

- `POST /v1/orders` met la commande en file d'attente après l'avoir persistée, comme le
  prévoit le contrat. Si le courtier est indisponible, la commande reste acceptée et
  l'incident est journalisé.
- Nouvelle dépendance d'exécution : `pika`.

### Security

- `RABBITMQ_URL` n'apparaît jamais dans la représentation des réglages ; RabbitMQ sans port
  publié en prod ; le tableau du logisticien n'a aucun accès à MongoDB et n'est publié que sur
  `127.0.0.1`.

## [1.1.2] - 2026-10-29

### Fixed

- CI : MongoDB joint par `127.0.0.1` au lieu de `localhost` (résolu en IPv6 sur le runner),
  et affichage des logs du service MongoDB en cas d'échec.

## [1.1.1] - 2026-10-29

### Fixed

- CI : le service MongoDB des tests ne démarrait pas (commande de santé mal interprétée par
  le runner GitHub Actions). Le contrôle de santé du service est remplacé par une étape qui
  attend explicitement que MongoDB réponde avant de lancer pytest.

## [1.1.0] - 2026-10-29

### Added

- **Séance 4 — données réelles et orchestration**
  - Intégration des commandes de l'ERP depuis la base analytique **MongoDB** (ADR-0008).
  - `MongoOrderStore` (`save`, `get`, `get_all`) pour les commandes reçues par l'API
    (collection `api_orders`) et `MongoErpDatasetSource` en lecture seule (collection `orders`).
  - Couche anti-corruption `infrastructure/erp/translation.py` : traduction du vocabulaire et
    des unités de l'ERP, rejet et comptage des valeurs inconnues.
  - Environnements `test` et `prod` (`APP_ENV`) et fichiers `docker-compose.test.yml`
    (simulateur ERP fourni dans `erp/`) et `docker-compose.prod.yml` (authentification MongoDB,
    compte applicatif à droits minimaux, secrets dans `.env.prod`).
  - Orchestrateur de réentraînement `express-retrain [--watch]` et service `retrainer`
    (ADR-0009) : nouvelle version mineure publiée, jamais servie automatiquement.
  - `OrderStore.get_all` et `ModelReader.list_versions`.
  - CI : tests de contrat et d'entraînement sur un vrai MongoDB, validation des fichiers compose.

### Changed

- La règle métier d'étiquetage est extraite dans `data/labeling.py`, partagée par le jeu
  synthétique (résultat identique) et la source ERP.
- `express-train` entraîne sur la source de l'environnement : synthétique en dev, ERP en
  test et en prod. `--rows` ne concerne plus que le dev.
- ADR-0001 et ADR-0004 : stockage des commandes en test et en prod remplacé par l'ADR-0008.

### Security

- L'URI MongoDB (mot de passe) n'apparaît jamais dans la représentation des réglages.
- L'application refuse de démarrer si sa collection d'écriture est celle de l'ERP.

## [1.0.3] - 2026-10-29

### Fixed

- Étape `test` de l'image Docker : ruff classait `eligibilite_livraison` en dépendance tierce
  (pas de `src/` dans l'image) et rejetait l'ordre des imports. Paquets internes déclarés via
  `known-first-party`.
- CI : l'action `aquasecurity/trivy-action@0.28.0` n'existe plus ; le scan utilise directement
  l'image officielle `aquasec/trivy`.

## [1.0.2] - 2026-10-29

### Fixed

- Compatibilité pandas 3 : `DatetimeIndex.dayofweek` (déprécié, `Pandas4Warning`) remplacé par
  `day_of_week` dans la génération des données synthétiques. Les tests échouaient sur
  Python 3.11+ où la CI installe pandas 3.

## [1.0.1] - 2026-10-29

### Fixed

- Le package `src/eligibilite_livraison/data/` (`quality.py`, `synthetic.py`) était exclu de Git
  par la règle `data/` du `.gitignore`, qui visait seulement le dossier de données à la racine :
  la CI et l'image Docker échouaient à l'import. Règles ancrées à la racine (`/data/`,
  `/artifacts/`) et package ajouté au dépôt.
- Tri des imports (ruff I001) et `zip(..., strict=True)` dans `predict_many` (ruff B905).

## [1.0.0] - 2026-10-26

Première version publiée : l'application est prête à être livrée sous forme d'image Docker.

### Added

- **Séance 3 — CI/CD et collaboration**
  - Organisation GitFlow (`main`, `develop`, `feature/*`, `release/*`, `hotfix/*`).
  - `CONTRIBUTING.md`, `LICENSE` (MIT), `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`,
    modèles d'issues et de Pull Request.
  - Dockerfile multi-stage : étape `test` (pytest + ruff dans l'image) et étape `prod` minimale.
  - Workflow `ci.yml` : lint, tests sur Python 3.10 à 3.13, audit des dépendances, construction
    et test de l'image, scan de vulnérabilités de l'image.
  - Workflow `release.yml` : construction et publication de l'image sur `ghcr.io` à chaque tag
    `vX.Y.Z`.
- **Séance 2 — sécurité et déploiement**
  - Clés d'API nominatives, hachées et expirantes, rôles `guest` / `user` / `admin`,
    outil `express-apikey`.
  - `GET /v1/model` (model card) et `POST /v1/predictions/batch`.
  - Image Docker non-root, reverse proxy nginx (seul port exposé, limitation de débit).
  - ADR 0003 à 0007 : plateforme, cloud, stratégie Blue/Green, sécurité des entrées/sorties
    et de l'accès aux données.
- **Séance 1 — du notebook à l'application**
  - API FastAPI conforme à `openapi.yml` : `/health`, `/health/ready`, `/v1/predictions`,
    `/v1/orders`.
  - Commande `express-train`, artefacts de modèle versionnés et immuables.
  - Architecture en ports et adaptateurs, ADR 0001 et 0002.

### Security

- Empreinte SHA-256 du modèle vérifiée avant `joblib.load`.
- Aucun secret ni fichier `.env` dans l'image Docker ; conteneur en lecture seule sans
  capacités Linux.

[Unreleased]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.4.0...HEAD
[1.4.0]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.1.2...v1.4.0
[1.3.0]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.1.2...v1.2.0
[1.1.2]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.0.3...v1.1.0
[1.0.3]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/Hugo31620/eligibilite-livraison-express/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Hugo31620/eligibilite-livraison-express/releases/tag/v1.0.0
