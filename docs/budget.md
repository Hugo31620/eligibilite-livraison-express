# Estimation budgétaire

Coût mensuel de l'application hébergée sur Azure, région **France Central**, avec les
services retenus dans l'[ADR-0004](adr/ADR-0004-cloud-et-services.md) (révisée par
l'ADR-0008 pour la base de données) et l'[ADR-0011](adr/ADR-0011-monitoring-metriques.md)
pour la supervision.

> **Prix de référence relevés le 10/12/2026**, en dollars US (Azure facture en USD ; ordre
> de grandeur : 1 $ ≈ 0,90 €). Ce sont des tarifs publics **hors remises** et pour la
> région *East US* quand le tarif France Central n'était pas publié : l'écart entre régions
> est en général de quelques pourcents. **Toute création de ressource est précédée d'une
> simulation dans la [calculatrice de prix Azure](https://azure.microsoft.com/pricing/calculator/)**
> et d'un **budget avec alerte** sur l'abonnement (50 %, 80 %, 100 %).

## 1. Hypothèses de charge

| Hypothèse | Valeur retenue | D'où elle vient |
|---|---|---|
| Commandes par jour | ≈ 10 000 (prédiction unitaire ou batch) | ordre de grandeur d'un e-commerçant régional |
| Requêtes HTTP par mois | ≈ 0,5 million | commandes + sondes + consultations du tableau |
| Heures d'activité du tableau logisticien | 6 h → 20 h | journée d'entrepôt |
| Réentraînements | 4 par jour, 5 min chacun | `retrainer`, ADR-0009 |
| Journaux ingérés | ≈ 2 Go / mois | JSON d'une ligne, accès sans corps de requête (ADR-0013) |
| Disponibilité visée | 99,5 % (SLO, ADR-0011) | l'API ne peut pas descendre à zéro réplique |

## 2. Tarifs unitaires utilisés

| Service | Tarif | Source |
|---|---|---|
| Container Apps (Consumption) | vCPU **actif** 0,000024 $/s, vCPU **inactif** 0,000003 $/s, mémoire 0,000003 $/GiB·s ; **gratuits chaque mois** : 180 000 vCPU·s, 360 000 GiB·s, 2 M requêtes | [Tarifs Container Apps](https://azure.microsoft.com/pricing/details/container-apps/) |
| Azure DocumentDB (ex-Cosmos DB for MongoDB vCore) | **Free Tier** 32 Go (un seul par abonnement) ; M10 (1 vCore, 2 Go) 0,0191 $/h | [Annonce M10/M20](https://devblogs.microsoft.com/cosmosdb/making-mongodb-workloads-affordable/), [Free Tier](https://learn.microsoft.com/azure/cosmos-db/mongodb/vcore/free-tier) |
| Container Registry Basic | 0,167 $/jour, 10 Go inclus | [Paliers ACR](https://learn.microsoft.com/azure/container-registry/container-registry-skus) |
| Log Analytics | ≈ 2,5 € / Go ingéré | ADR-0013 |

## 3. Production

### Dimensionnement des conteneurs

| Service | vCPU / mémoire | Répliques | Part du temps « active » |
|---|---|---|---|
| `proxy` (nginx) | 0,25 / 0,5 Gio | 1 (min) | 30 % |
| `api` | 0,5 / 1 Gio | 1 (min), 2 pendant une bascule Blue/Green | 30 % |
| `logistics` | 0,25 / 0,5 Gio | 1 | 30 % |
| `erp-feed` | 0,25 / 0,5 Gio | 1 | 10 % |
| `rabbitmq` | 0,5 / 1 Gio | 1 | 100 % (Erlang reste actif) |
| `trainer`, `retrainer` (jobs) | 1 / 2 Gio | à la demande | facturés seulement quand ils tournent |

Une réplique est facturée au tarif *actif* quand elle consomme plus de 0,01 cœur ou reçoit
plus de 1 000 octets/s ; sinon au tarif *inactif*, 8 fois moins cher pour le vCPU.

### Coût mensuel

Calcul : 730 h × 3 600 s, franchise gratuite déduite d'abord des secondes actives
(hypothèse prudente).

| Poste | Scénario réaliste | Scénario pessimiste (tout actif 24 h/24) |
|---|---:|---:|
| Container Apps : vCPU actif (≈ 2,2 M vCPU·s − 0,18 M offerts) | 48,6 $ | 106,9 $ |
| Container Apps : vCPU inactif (≈ 2,4 M vCPU·s) | 7,3 $ | 0 $ |
| Container Apps : mémoire (≈ 9,3 M GiB·s − 0,36 M offerts) | 26,7 $ | 26,7 $ |
| Container Apps : requêtes (< 2 M) | 0 $ | 0 $ |
| DocumentDB M10 (sauvegardes incluses) + disque 32 Go | ≈ 17 $ | ≈ 17 $ |
| Blob Storage (artefacts, quelques Mo, versioning) | < 1 $ | < 1 $ |
| Key Vault (empreintes des clés, quelques milliers d'opérations) | < 1 $ | < 1 $ |
| Log Analytics (≈ 2 Go) + Prometheus managé | ≈ 6 $ | ≈ 10 $ |
| Registre d'images : `ghcr.io` (gratuit pour un dépôt public) | 0 $ | 0 $ |
| Bande passante sortante (< 100 Go, incluse) | 0 $ | 0 $ |
| **Total production** | **≈ 108 $ / mois (≈ 97 €)** | **≈ 162 $ / mois (≈ 146 €)** |

Avec un registre privé **Azure Container Registry Basic** à la place de `ghcr.io` :
+ 5 $ / mois.

### Leviers d'optimisation, chiffrés

| Levier | Effet | Coût obtenu |
|---|---|---|
| Arrêt hors horaires (20 h → 6 h) de `proxy`, `api`, `logistics`, `erp-feed` par règle de mise à l'échelle planifiée ; `api` et `proxy` réduits à 0,25 vCPU / 0,5 Gio | – 26 $ sur le calcul | **≈ 57 $** au lieu de 83 $ de calcul, soit **≈ 82 $ / mois** au total |
| *Savings plan* Azure 1 an sur le calcul | ≈ – 15 % sur le calcul | ≈ – 8 à – 12 $ |
| RabbitMQ remplacé par Azure Service Bus Basic | supprime le conteneur toujours actif | demande un second adaptateur (AMQP 1.0, voir ADR-0010) : **non retenu** pour l'instant |

> L'arrêt nocturne est incompatible avec le SLO de 99,5 % **sur 24 h**. Il n'est
> acceptable que si le SLO est redéfini sur les horaires d'ouverture : c'est une décision
> métier à prendre avec le responsable logistique.

## 4. Environnement de test

| Poste | Coût |
|---|---:|
| DocumentDB **Free Tier** (32 Go) | 0 $ |
| Container Apps à **0 réplique hors campagnes de test** : quelques heures par semaine, couvertes par la franchise mensuelle | ≈ 0 à 5 $ |
| Journaux (rétention 7 jours) | < 2 $ |
| **Total test** | **≈ 0 à 7 $ / mois** |

La franchise gratuite de Container Apps est **par abonnement** : test et production la
partagent. Le scénario de production ci-dessus la compte déjà entièrement.

## 5. Synthèse

| | Mensuel | Annuel |
|---|---:|---:|
| Production (réaliste) | ≈ 108 $ | ≈ 1 300 $ |
| Production (optimisée, horaires d'ouverture) | ≈ 82 $ | ≈ 980 $ |
| Test | ≈ 5 $ | ≈ 60 $ |
| **Total réaliste** | **≈ 113 $ (≈ 100 €)** | **≈ 1 360 $ (≈ 1 220 €)** |

Comparé au coût d'un développeur (≈ 400 € / jour), l'hébergement d'une année représente
**environ trois jours de travail**. Le poste dominant est le **calcul toujours allumé**
(≈ 75 %), d'où l'intérêt de la mise à l'échelle planifiée si le métier l'accepte.

### Ce qui ferait monter la facture

- **Volume** : au-delà de ≈ 50 req/s soutenues, `api` passe à plusieurs répliques
  (mise à l'échelle automatique, coût linéaire).
- **Journaux** : passer en niveau `DEBUG` en production multiplierait l'ingestion par
  10 ou plus. Le niveau est piloté par `LOG_LEVEL` et reste `INFO` en production.
- **Haute disponibilité de la base** : DocumentDB en mode haute disponibilité double le
  coût du nœud.
- **Elasticsearch / Kibana** en production (au lieu de Log Analytics) : au moins un nœud
  de 4 Go de RAM, soit + 30 à 60 $ / mois (ADR-0013).

### Suivi

- Budget Azure avec alertes à 50 %, 80 % et 100 % de 120 $ / mois.
- Étiquettes `env=test|prod`, `app=eligibilite-livraison-express` sur toutes les
  ressources, pour lire la facture par environnement (*Cost Management*).
- Revue mensuelle : comparer ces hypothèses aux métriques réelles de Prometheus
  (requêtes, latence, répliques) et ajuster le dimensionnement.
