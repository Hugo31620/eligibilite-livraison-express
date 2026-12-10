# ADR-0011 — Solution de monitoring : métriques

**Status :** Accepté
**Date :** 08/12/2026

> Numérotation du cours 7 : **ADR-0008**. Les numéros 0008 à 0010 du dépôt étant déjà pris
> (ERP MongoDB, réentraînement, streaming), les ADR de monitoring y sont 0011 à 0014.

## Contexte

L'application est en production sur plusieurs services (API, tableau du logisticien, flux
ERP, orchestrateur de réentraînement, RabbitMQ, MongoDB). Aujourd'hui, la seule information
disponible est la sonde `/health/ready` : on sait si un service est **debout**, pas s'il
**rend le service attendu** (lenteurs, erreurs, file qui s'accumule).

Il faut une mesure **continue, peu coûteuse et agrégeable**, capable de **déclencher une
alerte** : c'est le rôle des métriques (cours 7 : précision faible, alerte). Contraintes :

- mesurer ce qui compte pour l'utilisateur (logisticien, client de l'API), pas tout ;
- `/metrics` ne doit pas être exposé à Internet (ADR-0006) ;
- même outil en local, en test et en cloud (ADR-0003, ADR-0004) ;
- coût maîtrisé : pas de licence, pas de facturation au volume pour un projet de cette taille.

### Indicateurs retenus (SLI) et objectifs (SLO)

Peu de SLO, tous liés à l'utilisateur et mesurables (« ne tombez pas dans le piège ») :

| SLI | Calcul | SLO | Pourquoi |
|---|---|---|---|
| **Disponibilité** de l'API | réponses non 5xx / réponses (hors `/metrics`) | ≥ **99,5 %** sur 30 jours | Un client qui reçoit une 5xx ne peut pas décider de l'expédition |
| **Latence** des prédictions | p95 de `POST /v1/predictions*` | < **200 ms** | Exigence non fonctionnelle du cours ; décision en caisse / back-office |
| **Fraîcheur** du flux logisticien | p95 du délai arrivée commande → tableau | < **30 s** | Le logisticien prépare au fil de l'eau (ADR-0010) |

Pas de SLA : aucun engagement contractuel avec pénalités n'existe pour ce service interne.
Les SLO servent d'objectif interne et de base à un futur SLA.

## Options considérées

| Option | Avantage | Inconvénient |
|---|---|---|
| A. **Prometheus + Grafana** (pull, `prometheus_client`) | Standard de fait, vu en cours ; libre ; une bibliothèque Python officielle ; langage PromQL (percentiles, ratios, *burn rate*) ; règles d'alerte versionnées dans Git ; Grafana pour les tableaux de bord | Deux services de plus à exploiter ; stockage local limité (rétention courte) ; pas de haute disponibilité native |
| B. **Azure Monitor / Application Insights** (cloud retenu, ADR-0004) | Géré, rien à exploiter, alertes et tableaux intégrés | Facturation à l'ingestion ; dépendance forte au fournisseur ; impossible à reproduire en local et en CI |
| C. **Zabbix / Nagios** | Mûrs pour la supervision d'infrastructure | Orientés machines (agents, sondes), peu adaptés à l'instrumentation applicative et aux percentiles |
| D. **Métriques OpenTelemetry** (OTLP → collecteur) | Un seul SDK pour traces et métriques | SDK métriques plus jeune en Python ; un collecteur de plus ; finit de toute façon souvent dans Prometheus |
| E. Calculer les indicateurs **à partir des journaux** (Kibana) | Rien de plus à installer | Coûteux et lent (recherche sur des Go de texte) ; mauvais pour les alertes en continu |

## Décision

**Option A : Prometheus + Grafana**, instrumentation avec `prometheus_client`.

- **Exposition** : `GET /metrics` sur l'API et le tableau du logisticien ; port dédié
  `METRICS_PORT` pour les processus sans serveur HTTP (`erp-feed`, `retrainer`). Le proxy ne
  route pas `/metrics` (404) : seul Prometheus, sur le réseau interne, peut le lire.
- **Méthode RED** sur toutes les requêtes HTTP, par un middleware ASGI :
  `http_requests_total{method, route, status}`, `http_request_duration_seconds`
  (bornes alignées sur le SLO : 200 ms est une borne exacte), `http_requests_in_progress`.
- **Métriques métier** : flux (`express_events_published_total`,
  `express_events_consumed_total{outcome}`, `express_event_delivery_delay_seconds`,
  `express_erp_feed_polls_total`), RabbitMQ (plugin `rabbitmq_prometheus`) ; métriques du
  modèle : voir ADR-0014.
- **Cardinalité maîtrisée** : la route est le *modèle* (`/v1/orders/{order_id}`), jamais le
  chemin brut ; aucune IP, aucun identifiant de commande en étiquette ; les chemins inconnus
  (scans de vulnérabilités) partagent une seule série `<non_routée>`.
- **Alertes** dans `deploy/observability/prometheus/rules/slo.yml`, versionnées et vérifiées
  en CI (`promtool`) : service injoignable, **consommation du budget d'erreur** (taux de 5xx
  14 fois supérieur au budget de 0,5 %, sur 1 h et 5 min), latence p95, retard du flux,
  messages morts, file qui s'accumule, échecs du flux ERP.
- **Grafana** provisionné par fichiers (sources + tableau « Livraison express ») : rien à
  cliquer, identique pour toute l'équipe.
- Rétention de 7 jours en test (coût de stockage).

```text
api /metrics ─┐
logistics ────┤   pull toutes les 15 s           règles SLO ──► alertes (UI Prometheus/Grafana)
erp-feed:9100 ┼──────────────────────► Prometheus ───────────► Grafana (tableau de bord)
retrainer:9100┤
rabbitmq:15692┘
```

## Conséquences

- On sait enfin **si le service rend le service** : un tableau de bord SLO et des alertes
  objectives, au lieu d'un simple « le conteneur tourne ».
- Le middleware coûte quelques microsecondes par requête ; il est « ASGI pur » pour ne pas
  bloquer le flux Server-Sent Events, dont la durée est exclue des percentiles.
- Les métriques des processus (`process_cpu_seconds_total`, mémoire) viennent gratuitement
  de `prometheus_client`. Les métriques **machine** (disque, réseau, température…) ne sont
  pas couvertes : en cloud, elles sont fournies par la plateforme (Azure Monitor, gratuit
  pour les métriques de base) ; sur un serveur, ajouter `node_exporter`.
- Une seule instance par service (uvicorn sans `--workers`) : si l'on passe à plusieurs
  processus, activer le mode multiprocessus de `prometheus_client`.
- Pas d'**Alertmanager** pour l'instant : les alertes sont visibles dans Prometheus et
  Grafana mais personne n'est notifié. Avant une vraie mise en production, ajouter
  Alertmanager (courriel / Teams) ou les alertes Grafana.
- En production Azure, le même code fonctionne avec **Azure Monitor managed service for
  Prometheus** + **Azure Managed Grafana** : les règles PromQL et le tableau sont réutilisés
  tels quels.
