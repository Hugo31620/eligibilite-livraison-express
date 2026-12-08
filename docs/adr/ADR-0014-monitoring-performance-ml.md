# ADR-0014 — Solution de monitoring : performance du machine learning

**Status :** Accepté
**Date :** 08/12/2026

> Numérotation du cours 7 : **ADR-0011**.

## Contexte

Un modèle peut se dégrader **sans aucune erreur technique** : l'API répond en 20 ms, sans
5xx, mais ses décisions sont fausses parce que les commandes ont changé (nouvelles zones,
saison, nouveau transporteur). Les ADR-0011 à 0013 ne le voient pas.

Difficulté propre au sujet : la **vérité terrain arrive en retard**. On ne sait qu'après coup
si une commande est réellement partie dans la journée ; l'ERP renseigne alors
`express_eligible`, et l'orchestrateur relit déjà ces données (ADR-0009).

Il faut donc deux niveaux :

1. **en continu, sans étiquette** : détecter que les entrées ou les sorties du modèle
   changent (signal précoce) ;
2. **a posteriori, avec étiquette** : mesurer la vraie performance et la comparer à celle de
   l'entraînement (preuve de dégradation).

## Options considérées

| Option | Avantage | Inconvénient |
|---|---|---|
| A. **Métriques Prometheus maison** : décisions, probabilités, dérive **PSI** par variable contre un profil d'entraînement ; évaluation a posteriori par l'orchestrateur | Réutilise la stack déjà retenue (ADR-0011) : mêmes tableaux, mêmes alertes ; aucune donnée de commande stockée en plus ; peu de code, testé | PSI univarié (ne voit pas une dérive des corrélations) ; tests statistiques à maintenir soi-même |
| B. **Evidently AI** / NannyML (rapports de dérive) | Nombreux tests statistiques, rapports HTML, estimation de performance sans étiquette (NannyML) | Bibliothèques lourdes (dans l'image de prod) ; il faut stocker les entrées des prédictions ; outil et tableaux de plus |
| C. **Azure ML model monitoring** | Géré, intégré au registre de modèles | Impose Azure ML (non retenu, ADR-0004) ; non reproductible en local |
| D. Évaluation périodique seule (rejouer le modèle sur les commandes étiquetées) | Mesure exacte | Arrive trop tard : plusieurs jours de mauvaises décisions avant de le voir |

## Décision

**Option A**, en deux niveaux.

### 1. En continu, dans l'API et le tableau du logisticien

Le prédicteur notifie un **observateur** (port `PredictionObserver`, adaptateur
`PrometheusPredictionObserver`) ; le service métier ne connaît pas Prometheus et une panne
du suivi ne fait jamais échouer une prédiction.

| Métrique | Ce qu'elle révèle |
|---|---|
| `express_predictions_total{model_version, decision}` | Volume et **part de « oui »** : alerte si elle s'écarte de plus de 15 points de sa moyenne sur 7 jours |
| `express_prediction_probability` (histogramme) | Distribution des scores : un modèle qui ne répond plus que ~0,5 est suspect |
| `express_model_inference_seconds` | Coût du modèle lui-même |
| `express_feature_drift_psi{feature}` | **Dérive** de chacune des 12 variables sur une **fenêtre glissante** des 500 dernières commandes (`DRIFT_WINDOW_SIZE`) |
| `express_model_info`, `express_model_training_metric{metric}` | Version servie et performances mesurées à l'entraînement |

- **Profil de référence** : à l'entraînement, la distribution de chaque variable du jeu
  d'entraînement (déciles pour les numériques, fréquences pour les catégorielles) est
  enregistrée **avec le modèle**, dans `metadata.json` (ADR-0002). Le suivi compare donc
  toujours la production au jeu qui a réellement servi à entraîner la version servie.
- **PSI** : < 0,1 stable, 0,1 à 0,2 modéré, **> 0,2 fort** → alerte `ExpressFeatureDrift`
  (au-delà de 30 min) et une ligne `event_type=ml.drift` au passage du seuil. Une modalité
  jamais vue à l'entraînement compte comme de la dérive.
- Calcul à partir de 100 commandes dans la fenêtre (sinon non significatif).

### 2. A posteriori, dans l'orchestrateur de réentraînement (ADR-0009)

À chaque passage, `express-retrain` évalue le **dernier modèle publié** sur les commandes
étiquetées **arrivées depuis son entraînement** (au moins 50, deux classes présentes) :

- métriques exportées : `express_model_evaluation_metric{metric}` (ROC AUC, précision,
  rappel, F1, exactitude) ;
- événement `event_type=ml.model_evaluation` dans les journaux (historique dans Kibana) ;
- **alerte `ExpressModelDegraded`** si la ROC AUC réelle est inférieure de plus de
  **5 points** à celle de l'entraînement.

La décision de servir un nouveau modèle reste **humaine** (ADR-0009, ADR-0005) : le suivi
fournit les preuves, la bascule `MODEL_VERSION` reste manuelle.

## Conséquences

- On détecte un changement de population **avant** d'avoir les étiquettes, et on confirme
  (ou infirme) la dégradation dès qu'elles arrivent.
- Le tableau Grafana met côte à côte ROC AUC d'entraînement et ROC AUC réelle par version :
  c'est l'argument chiffré pour valider (ou refuser) un réentraînement.
- Aucune donnée de commande n'est conservée par le suivi : la fenêtre de dérive est en
  mémoire et seuls des agrégats sortent du processus (favorable au RGPD, séance du 10/12).
  Contrepartie : la fenêtre repart de zéro au redémarrage d'un service.
- Les modèles publiés **avant la v1.3.0** n'ont pas de profil de référence : ils sont servis
  normalement, sans calcul de dérive (avertissement au chargement). Le prochain
  réentraînement l'active.
- Hypothèse documentée : la source ERP renvoie les commandes dans leur ordre d'arrivée
  (identifiants croissants) ; les plus récentes sont en fin de jeu.
- Limites assumées : PSI **univarié** (une dérive de la relation entre variables, à
  distributions marginales constantes, n'est vue que par l'évaluation a posteriori) ; pas
  d'estimation de performance sans étiquette. Si ces limites gênent, passer à Evidently ou
  NannyML (option B) dans un job séparé, sans toucher à l'API.
- Le « monitoring de l'apprentissage » du cours (dérive de modèle, over-engineering) est
  couvert par l'évaluation a posteriori ; le coût du modèle (temps d'inférence) l'est par
  `express_model_inference_seconds`.
