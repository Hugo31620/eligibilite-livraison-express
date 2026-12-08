# ADR-0013 — Solution de monitoring : journaux (logs)

**Status :** Accepté
**Date :** 08/12/2026

> Numérotation du cours 7 : **ADR-0010**.

## Contexte

Les services écrivaient des journaux **texte** sur leur sortie standard, chacun dans son
format (`logging.basicConfig` dupliqué), sans lien avec la requête d'origine, et sans
journal d'accès exploitable. Pour trouver l'origine d'une erreur, il fallait lire
`docker compose logs` conteneur par conteneur.

Le journal est l'outil le plus **précis** (contexte, pile d'appels) mais le plus **coûteux**
(volume, stockage, recherche). Cours 7 : une ligne de 149 octets par milliseconde, c'est
~4,7 To par an, soit ~1 440 $/an rien qu'en stockage S3. Il faut donc :

- un format **analysable par une machine** ;
- relier chaque ligne à sa trace (ADR-0012) et à ses métriques (ADR-0011) ;
- **limiter le volume** dès la source ;
- ne pas journaliser de données personnelles ni de secrets (RGPD, séance suivante).

## Options considérées

### Format

| Option | Avantage | Inconvénient |
|---|---|---|
| A. **Structuré (JSON sur une ligne)** | Lisible par les machines et les humains ; aucun parseur à écrire (pas de `grok`) ; champs libres (`extra`) | Plus d'octets par ligne |
| B. Semi-structuré (`date - service - niveau - message`) | Compact | Standardisation à maintenir ; `grok` fragile au moindre changement de message |
| C. Non structuré | Lisible par un humain | Inexploitable pour l'analyse |

### Collecte et analyse

| Option | Avantage | Inconvénient |
|---|---|---|
| D. **ELK** (Logstash → Elasticsearch → Kibana) | Vu en cours ; moteur de recherche plein texte ; tableaux de bord Kibana ; Elasticsearch réutilisable pour les traces (ADR-0012) | Lourd (JVM, ~1,5 Go de RAM) ; Elasticsearch à exploiter (index, rétention, sécurité) |
| E. Grafana Loki + Promtail | Léger, peu cher (n'indexe que les étiquettes) ; dans Grafana, à côté des métriques | Recherche plein texte moins puissante ; hors du programme du cours |
| F. Azure Log Analytics | Géré | Facturé à l'ingestion (~2,5 €/Go) ; non reproductible en local |
| G. `docker logs` seulement | Rien à installer | Pas de recherche transverse, pas de rétention, pas de tableau de bord |

## Décision

**A + D : journaux JSON, collectés par Logstash dans Elasticsearch, analysés dans Kibana.**

- **Un seul module** (`observability/logs.py`) configure les journaux de tous les processus
  (API, logistique, flux ERP, entraînement, réentraînement), et récupère ceux d'uvicorn.
- **Format JSON** dans les conteneurs (`LOG_FORMAT=json`, défaut de l'image) ; texte en
  développement. Champs : `@timestamp` (UTC, ms), `level`, `service`, `version`, `env`,
  `logger`, `message`, **`trace_id` / `span_id`** de la requête en cours, `exception` sur une
  seule ligne, et les champs métier ajoutés par `extra` (`event_type`, `model_version`,
  `psi`, `metrics`…).
- **Journal d'accès** unique, écrit par le middleware (celui d'uvicorn est coupé) :
  méthode, **modèle** de route, statut, durée, `trace_id`. **Ni IP, ni corps de requête, ni
  clé d'API** (données personnelles et secrets).
- **Événements métier** nommés (`event_type`) : `http.request`, `ml.model_loaded`,
  `ml.drift`, `ml.model_evaluation` : filtres et visualisations Kibana immédiats.
- **Collecte** : chaque service écrit aussi une copie JSON dans un fichier **tournant**
  (`LOG_FILE`, 10 Mo × 5 par service : volume borné quoi qu'il arrive) sur le volume
  `app_logs` ; Logstash le lit (entrée `file`, codec `json`, comme l'exemple du cours) et
  indexe dans `app-logs-AAAA.MM.JJ` (un index par jour : rétention = suppression d'index).
- **Réduction du volume** : sondes `/health`, `/health/ready` et `/metrics` en `DEBUG`
  (non émises en `INFO`, jetées par Logstash si elles arrivaient) ; une alerte de dérive est
  journalisée au **passage** du seuil, pas à chaque prédiction ; champs de collecte inutiles
  supprimés avant indexation.
- Stack ELK dans `docker-compose.observability.yml`, profil **`logs`** (facultatif : c'est la
  partie la plus gourmande) ; la vue de données Kibana `app-logs-*` est créée automatiquement.

## Conséquences

- Recherche transverse : `trace_id : "…"` dans Kibana donne toutes les lignes d'une requête,
  tous services confondus ; `event_type : "ml.model_evaluation"` donne l'historique de la
  performance réelle du modèle (ADR-0014).
- Le format JSON est plus verbeux que le texte (~250 octets par ligne d'accès) : compensé
  par la suppression du bruit des sondes et l'absence de journal par prédiction.
- Les journaux restent aussi sur la sortie standard : sans la stack ELK, `docker compose
  logs` fonctionne toujours (et un collecteur de plateforme, comme Azure Container Apps,
  les récupère sans le fichier).
- **Test uniquement** : sécurité Elasticsearch désactivée (comme en cours) et ports liés à
  `127.0.0.1`. En production : `xpack.security.enabled=true`, TLS, comptes dédiés
  (Logstash en écriture seule, Kibana en lecture), **politique ILM** (ex. 30 jours chauds,
  puis suppression) ; ou bascule vers Azure Log Analytics si l'exploitation d'Elasticsearch
  coûte plus que l'ingestion facturée.
- Les messages des journaux ne contiennent que des identifiants de commande techniques ;
  la conformité RGPD de ce qui reste journalisé sera revue à la séance RGPD (10/12).
