# Observabilité — mode d'emploi

Décisions : [ADR-0011](adr/ADR-0011-monitoring-metriques.md) (métriques),
[ADR-0012](adr/ADR-0012-monitoring-traces.md) (traces),
[ADR-0013](adr/ADR-0013-monitoring-journaux.md) (journaux),
[ADR-0014](adr/ADR-0014-monitoring-performance-ml.md) (modèle).

## Vue d'ensemble

```text
                 traceparent                     traceparent (en-têtes AMQP)
client ──► proxy ─────────► api ──► RabbitMQ ─────────────────────► logistics ──► tableau
                            │  ▲                    ▲                    │
ERP ─► MongoDB ─► erp-feed ─┼──┼────────────────────┘                    │
                            │  │                                         │
          /metrics ◄────────┴──┴── Prometheus ──► Grafana  (alerte : QUE se passe-t-il ?)
          spans OTLP ─────────────► Jaeger                 (trace  : OÙ est le problème ?)
          logs JSON (trace_id) ───► Logstash ─► Elasticsearch ─► Kibana (log : POURQUOI ?)
```

| Outil | Précision | Volume / coût | Sert à |
|---|---|---|---|
| Métriques (Prometheus) | faible | faible | alerter, suivre les SLO et les tendances |
| Traces (Jaeger) | élevée (ms par étape) | moyen (échantillonné) | situer le goulot entre services |
| Journaux (ELK) | très élevée | élevé | comprendre la cause (message, pile d'appels) |

## SLI / SLO

| SLI | Mesure | SLO | Alerte |
|---|---|---|---|
| Disponibilité de l'API | réponses non 5xx / réponses | ≥ 99,5 % (30 j) | `ExpressApiErrorBudgetBurn` |
| Latence des prédictions | p95 de `POST /v1/predictions*` | < 200 ms | `ExpressPredictionLatency` |
| Fraîcheur du flux | p95 arrivée commande → tableau | < 30 s | `ExpressStreamDelay` |

Autres alertes : `ExpressServiceDown`, `ExpressStreamDeadLetters`, `ExpressQueueBacklog`,
`ExpressErpFeedFailing`, `ExpressFeatureDrift`, `ExpressModelDegraded`,
`ExpressDecisionRateShift` (`deploy/observability/prometheus/rules/slo.yml`).

## Diagnostiquer un incident (alerte → trace → journaux)

1. **Grafana** (tableau « Livraison express ») : quelle route, depuis quand, quel statut ?
2. **Jaeger** : service `express-api`, opération de la route, filtre `error=true` ou
   `minDuration=200ms`. Le diagramme de Gantt montre l'étape lente : `model.predict`,
   publication RabbitMQ, ou le reste du span HTTP (base de données, réseau).
3. **Kibana** : `trace_id : "<id copié depuis Jaeger>"` → toutes les lignes de la requête,
   tous services confondus, avec la pile d'appels éventuelle.

Un utilisateur qui signale une erreur peut aussi donner l'en-tête `X-Trace-Id` de la réponse.

## Démonstration (soutenance)

```powershell
$f = "-f", "docker-compose.test.yml", "-f", "docker-compose.observability.yml"
docker compose @f --profile logs up -d --build
docker compose @f run --rm trainer

# 1. Trafic normal et une erreur provoquée
$h = @{ "X-API-Key" = "<clé admin>" }
$body = '{"hour":14,"day_of_week":2,"weekend":0,"distance_km":3.5,"order_value_eur":89.9,
  "weight_kg":2.4,"stock_available":1,"preparation_time_min":18,"carrier_capacity":0.85,
  "weather":"normal","delivery_zone":"centre","customer_type":"premium"}'
1..50 | % { Invoke-RestMethod -Method Post http://localhost:8081/v1/predictions `
  -Headers $h -ContentType application/json -Body $body | Out-Null }
curl.exe -s -D - -o NUL -H "X-API-Key: <clé admin>" `
  http://localhost:8081/v1/orders/CMD-INCONNUE | Select-String X-Trace-Id
# → identifiant à chercher dans Jaeger (Trace ID) et dans Kibana (trace_id)

# 2. Dérive : 150 commandes identiques font monter le PSI (alerte après 30 min)
# 3. Panne : docker compose @f stop logistics → ExpressServiceDown, puis file qui s'accumule
```

À montrer : panneau SLO de Grafana ; trace `POST /v1/orders` → `orders.incoming publish` →
`orders.incoming process` dans Jaeger ; mêmes lignes dans Kibana par `trace_id` ; panneau
« Dérive par variable » ; page *Alerts* de Prometheus.

## Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `LOG_FORMAT` | `text` (image Docker : `json`) | Format de la sortie standard |
| `LOG_LEVEL` | `INFO` | Niveau minimal journalisé |
| `LOG_FILE` | — | Copie JSON tournante (10 Mo × 5), collectée par Logstash |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | — | Jaeger / collecteur OTLP-HTTP (sans : traces non exportées) |
| `TRACE_SAMPLE_RATIO` | `1.0` | Part des traces conservées (prod : `0.1`) |
| `METRICS_PORT` | — | Port `/metrics` des CLI `--watch` (`erp-feed`, `retrainer`) |
| `DRIFT_WINDOW_SIZE` | `500` | Commandes de la fenêtre glissante de dérive |

## Métriques exposées

| Métrique | Type | Étiquettes |
|---|---|---|
| `http_requests_total` | compteur | `method`, `route`, `status` |
| `http_request_duration_seconds` | histogramme | `method`, `route` |
| `http_requests_in_progress` | jauge | — |
| `express_app_info` | jauge | `version`, `env` |
| `express_predictions_total` | compteur | `model_version`, `decision` |
| `express_prediction_probability` | histogramme | `model_version` |
| `express_model_inference_seconds` | histogramme | `model_version` |
| `express_feature_drift_psi` | jauge | `model_version`, `feature` |
| `express_drift_window_orders` | jauge | `model_version` |
| `express_model_info` / `express_model_training_metric` | jauges | `model_version` (`metric`) |
| `express_model_evaluation_metric` / `express_model_evaluation_orders` | jauges | `model_version` (`metric`) |
| `express_retraining_runs_total` | compteur | `outcome` |
| `express_events_published_total` / `express_events_consumed_total` | compteurs | `outcome` |
| `express_event_delivery_delay_seconds` | histogramme | — |
| `express_erp_feed_polls_total` | compteur | `outcome` |
| `process_*`, `python_*` | — | fournies par `prometheus_client` |
