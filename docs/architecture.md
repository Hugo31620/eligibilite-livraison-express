# Architecture

Ce document montre **les composants qui tournent** et la façon dont ils communiquent.
L'organisation du code (couches, ports et adaptateurs) est décrite dans le
[README](../README.md#architecture). Les choix eux-mêmes sont justifiés dans les
[ADR](adr/).

Les schémas sont écrits en [Mermaid](https://mermaid.js.org/) : GitHub les affiche
directement.

## 1. Vue d'ensemble des composants (environnement de test et de production)

```mermaid
flowchart LR
    subgraph ext["Extérieur"]
        client["Systèmes clients<br/>(boutique, ERP, scripts)"]
        logisticien["Logisticien<br/>(navigateur)"]
    end

    subgraph erp_zone["Système d'information existant"]
        erp_pg[("PostgreSQL ERP<br/>production — lecture interdite")]
        etl["ETL de l'entreprise<br/>(simulateur erp/ en test)"]
        mongo_erp[("MongoDB analytique<br/>collection orders")]
        erp_pg --> etl --> mongo_erp
    end

    subgraph app["Application eligibilite-livraison-express (réseau interne)"]
        proxy["proxy nginx<br/>:8080 seul port public<br/>filtrage, 10 req/s/IP, 1 Mo"]
        api["api FastAPI<br/>/v1/predictions, /batch,<br/>/v1/orders, /v1/model, /health"]
        api_orders[("MongoDB<br/>collection api_orders")]
        artifacts[("Artefacts du modèle<br/>artifacts/X.Y.Z/<br/>model.joblib + SHA-256")]
        rabbit{{"RabbitMQ<br/>file quorum orders.incoming<br/>+ orders.incoming.dead"}}
        feed["erp-feed<br/>micro-batch ERP → RabbitMQ"]
        logistics["logistics<br/>consommateur + tableau SSE<br/>:8090"]
        trainer["trainer (job)<br/>express-train"]
        retrainer["retrainer (job planifié)<br/>express-retrain --watch"]
        keys[("secrets/<br/>empreintes des clés d'API")]
    end

    client -- "HTTPS + X-API-Key" --> proxy --> api
    api --> keys
    api -- "save / get" --> api_orders
    api -- "lecture seule" --> artifacts
    api -- "publie order.received" --> rabbit
    mongo_erp -- "lecture seule" --> feed -- "publie order.received" --> rabbit
    rabbit -- "consomme (ack manuel)" --> logistics
    logistics -- "lecture seule" --> artifacts
    logisticien -- "HTTP / Server-Sent Events" --> logistics
    mongo_erp -- "jeu d'entraînement" --> trainer -- "écrit X.Y.Z" --> artifacts
    mongo_erp -- "nouvelles commandes" --> retrainer -- "publie X.(Y+1).0<br/>sans la servir" --> artifacts
```

Points à retenir :

- **Un seul point d'entrée public** : le proxy. L'API, MongoDB, RabbitMQ et les jobs ne
  publient aucun port en production (ADR-0006).
- **Séparation lecture / écriture des modèles** : seuls `trainer` et `retrainer` écrivent
  dans les artefacts ; l'API et `logistics` ne font que lire, après vérification de
  l'empreinte SHA-256 (ADR-0002, ADR-0006).
- **L'ERP n'est jamais écrit** : l'application lit la base analytique MongoDB, jamais la
  base PostgreSQL de production (ADR-0008).
- **Deux publieurs, un consommateur** sur RabbitMQ : `POST /v1/orders` et `erp-feed`
  publient le même événement `order.received` ; `logistics` le consomme (ADR-0010).
- **Batch** : `POST /v1/predictions/batch` (prédiction vectorisée jusqu'à 1 000 commandes)
  et le job `retrainer` (réentraînement par lot dès `RETRAIN_MIN_NEW_ORDERS` nouvelles
  commandes, ADR-0009).
- **Temps réel** : une commande entrante apparaît en quelques secondes sur le tableau du
  logisticien, classée express / standard (ADR-0010).

## 2. Observabilité

```mermaid
flowchart LR
    api["api"]
    logistics["logistics"]
    feed["erp-feed"]
    retrainer["retrainer"]

    subgraph obs["Supervision (docker-compose.observability.yml)"]
        prom[("Prometheus<br/>règles SLO + burn rate")]
        graf["Grafana<br/>tableau « Livraison express »"]
        jaeger["Jaeger<br/>traces OTLP"]
        logstash["Logstash"] --> es[("Elasticsearch")] --> kibana["Kibana"]
    end

    api & logistics & feed & retrainer -- "GET /metrics (réseau interne)" --> prom --> graf
    api & logistics & feed -- "OTLP/HTTP (traceparent propagé<br/>en HTTP et dans AMQP)" --> jaeger
    api & logistics & feed & retrainer -- "journaux JSON + trace_id" --> logstash
```

Une commande = **une trace** de l'API jusqu'au tableau du logisticien. L'en-tête
`X-Trace-Id` renvoyé au client permet de retrouver la trace dans Jaeger et les journaux
dans Kibana ([observability.md](observability.md), ADR-0011 à ADR-0014).

## 3. Un même code, trois environnements

```mermaid
flowchart TB
    code["Même code + même image Docker"]
    factory{"infrastructure/factory.py<br/>selon APP_ENV"}
    code --> factory

    factory -- "APP_ENV=dev" --> dev["dev (poste local)<br/>SQLite · dossier artifacts/<br/>jeu synthétique · pas de RabbitMQ"]
    factory -- "APP_ENV=test" --> test["test (docker-compose.test.yml)<br/>MongoDB ouvert en local · simulateur ERP<br/>RabbitMQ · monitoring complet"]
    factory -- "APP_ENV=prod" --> prod["prod (docker-compose.prod.yml / Azure)<br/>MongoDB authentifié, moindre privilège<br/>image épinglée · secrets hors Git"]
```

Les services et l'API ne dépendent que des **ports** (`abstractions/`) ; seul
`factory.py` choisit les adaptateurs. Changer de stockage ne touche pas au métier
(principes O et D de SOLID).

## 4. Cible cloud (Azure, France Central)

| Composant local | Service Azure visé | Référence |
|---|---|---|
| `proxy` (nginx) | Container App, ingress **externe** HTTPS | ADR-0004, ADR-0006 |
| `api` | Container App, ingress **interne**, révisions Blue/Green | ADR-0004, ADR-0005 |
| `logistics`, `erp-feed`, `rabbitmq` | Container Apps (ingress interne) | ADR-0010 |
| `trainer`, `retrainer` | Container Apps **Jobs** (manuel / planifié) | ADR-0009 |
| MongoDB | Azure DocumentDB (ex-Cosmos DB for MongoDB vCore) | ADR-0008 |
| Dossier `artifacts/` | Blob Storage privé, versioning activé | ADR-0002 |
| `secrets/` | Key Vault + identités managées | ADR-0007 |
| Image Docker | `ghcr.io` (publiée par la CI) ou Azure Container Registry | ADR-0003 |
| Prometheus / Grafana / Jaeger / ELK | Azure Monitor (Prometheus managé, Log Analytics, Application Insights via OTLP) | ADR-0011 à 0013 |

Coût estimé : [budget.md](budget.md). Données personnelles : [rgpd.md](rgpd.md).
