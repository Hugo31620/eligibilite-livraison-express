# ADR-0012 — Solution de monitoring : traces

**Status :** Accepté
**Date :** 08/12/2026

> Numérotation du cours 7 : **ADR-0009**.

## Contexte

Une commande traverse plusieurs services : `client → proxy → API → MongoDB / RabbitMQ →
logistics → tableau`, ou `ERP → erp-feed → RabbitMQ → logistics`. Quand une alerte de
latence ou d'erreur se déclenche (ADR-0011), la métrique dit **que** cela va mal, pas **où** :
le modèle ? la base ? le courtier ? un consommateur arrêté ?

Une **trace** suit une transaction de bout en bout et mesure chaque étape (*span*) à la
milliseconde : c'est l'outil qui identifie le **goulot d'étranglement** (cours 7 : bouchons).

Contraintes : instrumenter sans lier le code à un fournisseur ; propager le contexte à travers
HTTP **et** RabbitMQ ; ne pas ralentir les requêtes ni dépendre de la disponibilité de l'outil ;
coût d'ingestion maîtrisé.

## Options considérées

### Instrumentation

| Option | Avantage | Inconvénient |
|---|---|---|
| A. **OpenTelemetry** (API + SDK, export OTLP) | Standard ouvert (CNCF), indépendant de l'outil ; propagation W3C `traceparent` ; exportable vers Jaeger, Tempo, Azure Monitor, Datadog… sans toucher au code | Trois dépendances (API, SDK, exportateur OTLP) |
| B. SDK propriétaire (Application Insights, Datadog) | Intégration clé en main | Code lié au fournisseur ; non reproductible en local |
| C. Identifiant de corrélation maison (`X-Request-ID` dans les logs) | Trivial | Pas de durée par étape, pas de vue arborescente ; à recoder pour RabbitMQ |

### Stockage et analyse

| Option | Avantage | Inconvénient |
|---|---|---|
| D. **Jaeger** (v2, OTLP natif) | Présenté en cours ; UI avec diagramme de Gantt et comparaison de traces ; une seule image pour le test | Stockage mémoire en « tout-en-un » (perdu au redémarrage) ; en prod, il faut un stockage (Elasticsearch, Cassandra…) |
| E. Grafana Tempo | S'intègre à Grafana (déjà retenu) ; stockage objet peu cher | Moins de fonctions d'analyse dans l'UI ; un composant de plus à apprendre |
| F. Zipkin | Simple, historique | Écosystème moins actif, OTLP moins natif |

## Décision

**A + D : instrumentation OpenTelemetry, analyse dans Jaeger.**

- Le code applicatif n'utilise que l'**API** OpenTelemetry. Le SDK est configuré au
  démarrage de chaque processus (`observability/tracing.py`) : ressource `service.name`
  (`express-api`, `express-logistics`, `express-erp-feed`, `express-retrainer`),
  `service.version`, `deployment.environment`.
- **Spans** produits :
  - `GET /v1/...` (*server*) pour chaque requête HTTP, nommé par **modèle de route**, avec
    statut ; erreur si 5xx ;
  - `model.predict` : temps passé dans le modèle, version et taille du lot ;
  - `orders.incoming publish` (*producer*) et `orders.incoming process` (*consumer*) ;
    le contexte voyage dans les **en-têtes AMQP** : la préparation chez le logisticien
    apparaît **dans la même trace** que le `POST /v1/orders` qui l'a déclenchée.
- **Propagation W3C** : un appelant qui envoie `traceparent` voit sa trace continuée ; toute
  réponse renvoie `X-Trace-Id` (à joindre à un signalement d'incident).
- **Export** OTLP/HTTP par lots, en tâche de fond (`BatchSpanProcessor`) : une panne de
  Jaeger ne ralentit ni ne casse aucune requête. Sans `OTEL_EXPORTER_OTLP_ENDPOINT` (dev,
  tests), les identifiants sont générés (pour les logs) mais rien n'est exporté.
- **Échantillonnage en tête** `ParentBased(TraceIdRatioBased(TRACE_SAMPLE_RATIO))` : 100 %
  en test, **10 %** visé en production, en respectant toujours la décision de l'appelant
  (une trace n'est jamais coupée en deux).
- Jaeger v2 « tout-en-un » dans `docker-compose.observability.yml`, UI sur `127.0.0.1:16686`.

## Conséquences

- Diagnostic en trois clics (cours 7, corrélation) : alerte Grafana → trace lente ou en
  erreur dans Jaeger → journaux de la même requête dans Kibana grâce au `trace_id`
  (ADR-0013).
- Le temps du modèle (`model.predict`) est séparé du temps HTTP : on distingue un modèle
  trop lent d'un problème de base, de réseau ou de proxy.
- Le délai de la file RabbitMQ devient visible (écart entre *publish* et *process*).
- MongoDB et pymongo ne sont **pas** instrumentés automatiquement (pas de
  `opentelemetry-instrumentation-*` pour garder peu de dépendances) : leur temps est inclus
  dans le span HTTP. À ajouter (`opentelemetry-instrumentation-pymongo`) si un goulot y est
  suspecté.
- Le stockage mémoire de Jaeger convient au test. En production : Jaeger avec stockage
  Elasticsearch (déjà présent pour les journaux, ADR-0013), ou export OTLP vers Azure
  Monitor — **seule la variable `OTEL_EXPORTER_OTLP_ENDPOINT` change**.
- Coût : à 10 % d'échantillonnage et quelques spans par commande, le volume reste faible ;
  rétention courte (7 jours) suffisante pour le diagnostic.
- Image Docker un peu plus lourde (SDK + exportateur OTLP et protobuf) : compromis accepté
  pour la portabilité.
