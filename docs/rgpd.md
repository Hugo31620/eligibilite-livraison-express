# Conformité RGPD et normes

Ce document recense les données traitées par l'application, les mesures prises pour
respecter le **RGPD** (règlement (UE) 2016/679) et les points encore ouverts. Il complète
les ADR [0001](adr/ADR-0001-stockage-commandes-clients.md) (minimisation du schéma),
[0004](adr/ADR-0004-cloud-et-services.md) (hébergement dans l'UE),
[0007](adr/ADR-0007-securiser-acces-aux-donnees.md) (accès) et
[0013](adr/ADR-0013-monitoring-journaux.md) (journaux).

> Ce document est une analyse technique de projet, pas un avis juridique. Avant une mise
> en production avec de vraies données, il est relu avec le **DPO** de l'entreprise.

## 1. Inventaire des données

| Donnée | Où | Personnelle ? | Justification |
|---|---|---|---|
| Caractéristiques de commande (heure, jour, distance, valeur, poids, stock, préparation, capacité transporteur, météo, zone, type de client) | `api_orders`, ERP analytique, messages RabbitMQ, tableau du logisticien | **Non directement identifiante.** Pas de nom, d'adresse, d'e-mail ni de téléphone (ADR-0001). | Le schéma `OrderFeatures` du contrat refuse tout champ en trop (`additionalProperties: false`, erreur 422) : impossible d'y glisser une donnée identifiante par erreur. |
| `order_id` (ex. `CMD-000123`) | mêmes endroits + journaux applicatifs | **Pseudonyme** : l'ERP, lui, peut relier ce numéro à un client. | Nécessaire pour relire une commande et pour l'idempotence du tableau. Il reste une donnée personnelle au sens du RGPD (considérant 26). |
| `customer_type` (`standard` / `premium`) | idem | Pseudonyme, faible sensibilité | Variable du modèle. |
| Adresse IP des appelants | proxy nginx | **Oui** (CJUE, *Breyer*, 2016) | Tronquée **avant écriture** (IPv4 /24, IPv6 /48) ; l'IP complète ne sert qu'à la limitation de débit, **en mémoire**. |
| Nom des clés d'API (ex. `hugo`) | `secrets/api_keys.json`, journaux d'accès | Oui pour un nom de personne | Seule l'**empreinte SHA-256** de la clé est stockée ; les journaux citent le nom, jamais la clé. Recommandation : nommer les clés par **système** (`boutique-web`) plutôt que par personne. |
| Artefacts du modèle (`model.joblib`, `metadata.json`) | `artifacts/X.Y.Z/` | Non | Coefficients d'une régression logistique et profil de référence **agrégé** (histogrammes par variable, ADR-0014) : aucune commande individuelle. |
| Métriques Prometheus | Prometheus | Non | Uniquement des agrégats ; route nommée par son **modèle** (`/v1/orders/{order_id}`), jamais par l'identifiant réel (cardinalité et RGPD). |
| Traces | Jaeger | Pseudonyme | Les attributs de span ne contiennent pas le corps des requêtes. |

**Conclusion** : l'application traite des données **pseudonymisées**. Le RGPD s'applique
(une ré-identification est possible via l'ERP), mais le risque pour les personnes est
**faible**, ce qui justifie des mesures proportionnées et l'absence d'analyse d'impact
(AIPD) obligatoire, sous réserve de validation par le DPO.

## 2. Principes de l'article 5 et leur mise en œuvre

| Principe | Mise en œuvre | Où le vérifier |
|---|---|---|
| **Licéité** (art. 6) | Base légale : **exécution du contrat** de vente (choisir le mode de livraison) et **intérêt légitime** de l'entreprise (organiser l'entrepôt). À inscrire au registre des traitements. | § 5 |
| **Limitation des finalités** | Les données servent uniquement à prédire l'éligibilité express et à préparer les livraisons du jour. Pas de profilage marketing. | README, ADR-0010 |
| **Minimisation** | Schéma sans donnée identifiante, champs en trop refusés, journaux sans corps de requête ni clé, IP tronquée, suivi du modèle par agrégats en mémoire. | `api/schemas.py`, `deploy/nginx/nginx.conf`, ADR-0013, ADR-0014 |
| **Exactitude** | Contrôles qualité et couche anti-corruption : une valeur inconnue de l'ERP est **rejetée et comptée**, jamais devinée. | `data/quality.py`, `infrastructure/erp/translation.py` |
| **Limitation de la conservation** | Durées définies au § 3. | § 3 |
| **Intégrité et confidentialité** (art. 32) | Voir § 4. | ADR-0006, ADR-0007 |
| **Responsabilité** (*accountability*) | ADR versionnés, ce document, CHANGELOG, journaux d'accès corrélés par `trace_id`. | `docs/` |

## 3. Durées de conservation

| Donnée | Durée | Mécanisme | État |
|---|---|---|---|
| Journaux d'accès et applicatifs | **7 jours** en test, **30 jours** en production | Fichiers tournants bornés (`LOG_FILE`), rétention Log Analytics / ILM Elasticsearch | ✅ test ; production : réglage de l'espace Log Analytics |
| Métriques | 7 jours en test, 30 jours en production | `--storage.tsdb.retention.time` | ✅ test |
| Traces | 7 jours | stockage de Jaeger / Application Insights | ✅ test |
| Tableau du logisticien | **14 jours** au plus, en mémoire, perdus au redémarrage | `DeliveryBoard(days_kept=14)` | ✅ |
| Commandes reçues par l'API (`api_orders`) | **13 mois** (assez pour réentraîner sur une année complète, saisonnalité comprise) | index **TTL** MongoDB sur la date de réception | ⏳ à implémenter avant la production (voir § 7) |
| Commandes de l'ERP | gérée **par l'ERP** (l'application ne fait que lire) | hors périmètre | — |
| Messages RabbitMQ | jusqu'à consommation ; file de messages morts purgée sous 7 jours | politique de file (`x-message-ttl`) | ⏳ à configurer en production |

## 4. Sécurité (article 32)

- **Chiffrement en transit** : HTTPS à l'entrée (ingress Azure), réseau interne entre
  services ; **au repos** : chiffrement natif des disques Azure (DocumentDB, Blob, Key
  Vault).
- **Contrôle d'accès** : clés d'API nominatives, **expirant en 90 jours au plus**,
  révocables sans redémarrage ; rôles `guest` / `user` / `admin` ; seul `admin` relit une
  commande (`GET /v1/orders/{id}`) (ADR-0007).
- **Moindre privilège** : compte MongoDB applicatif à droits minimaux
  (`deploy/mongo/init-app-user.js`), lecture seule sur les données de l'ERP, API sans droit
  d'écriture sur les modèles.
- **Surface d'attaque réduite** : un seul port public, `/docs`, `/openapi.json` et
  `/metrics` inaccessibles depuis l'extérieur, image non-root sans `pip` ni sources annexes,
  limitation de débit, taille de requête bornée (ADR-0006).
- **Secrets** hors Git (`.gitignore`), dans Key Vault en cloud ; seules des empreintes de
  clés sont stockées.
- **Chaîne logicielle** : `pip-audit` et scan Trivy à chaque CI, SBOM et provenance publiés
  avec chaque image ([ci-cd.md](ci-cd.md)).
- **Traçabilité** : chaque accès est journalisé avec le **nom** de la clé et un `trace_id`,
  sans la clé ni le corps de la requête.

## 5. Droits des personnes et décision automatisée

- **Accès, rectification, effacement** (art. 15 à 17) : l'application ne connaît pas
  l'identité des clients. Les demandes sont reçues et traitées par le **responsable de
  traitement via l'ERP**, qui fournit les `order_id` concernés. Pour un effacement, ces
  identifiants sont supprimés de `api_orders` (opération `admin`, voir § 7). Les modèles
  déjà entraînés ne contiennent aucune commande individuelle : ils n'ont pas à être
  réentraînés.
- **Décision individuelle automatisée** (art. 22) : **non applicable**. La prédiction est
  une **aide à la décision** pour le logisticien, qui reste maître de l'ordre de
  préparation (bouton « Préparée »). Elle ne produit aucun effet juridique pour le client :
  une commande non éligible est livrée en mode standard, pas refusée. Le notebook d'origine
  le précisait déjà : *« le modèle ne doit pas remplacer les règles métier »*.
- **Transparence** : la model card (`GET /v1/model`) publie variables, métriques et
  limites du modèle.

## 6. Hébergement et sous-traitance

- Données hébergées dans l'**Union européenne** : région Azure **France Central**
  (ADR-0004). Aucun transfert hors UE n'est prévu par l'architecture.
- Microsoft agit en **sous-traitant** (art. 28) : les conditions de traitement des données
  (*Data Protection Addendum*) s'appliquent à l'abonnement. `ghcr.io` (GitHub) n'héberge
  que l'**image** de l'application, sans aucune donnée.
- Entrée à ajouter au **registre des traitements** (art. 30) :

| Champ | Valeur |
|---|---|
| Traitement | Prédiction d'éligibilité à la livraison express et préparation des livraisons du jour |
| Responsable | L'entreprise (service logistique) |
| Finalité | Organiser la préparation et proposer la livraison express quand elle est réalisable |
| Base légale | Exécution du contrat ; intérêt légitime |
| Catégories de personnes | Clients ayant passé commande |
| Données | Caractéristiques de commande pseudonymisées (§ 1) |
| Destinataires | Équipe logistique ; systèmes internes authentifiés par clé d'API |
| Durées | § 3 |
| Transferts hors UE | Aucun |
| Mesures de sécurité | § 4 |

## 7. Écarts restants et plan d'action

| Écart | Action | Priorité |
|---|---|---|
| Pas de durée de conservation appliquée sur `api_orders` | Ajouter un champ `received_at` et un index TTL de 13 mois dans `MongoOrderStore` ; équivalent par purge planifiée pour SQLite (dev) | Avant la production |
| Pas d'opération d'effacement par `order_id` | Ajouter `OrderStore.delete()` et une commande d'administration `express-orders delete <id>...`, journalisée | Avant la production |
| Rétention de la file de messages morts | Politique `x-message-ttl` de 7 jours | Avant la production |
| Noms de clés d'API parfois nominatifs | Nommer les clés par système appelant | Bonne pratique |

## 8. Autres normes

- **AI Act** (règlement (UE) 2024/1689) : un modèle d'aide à l'organisation logistique ne
  relève d'aucun usage de l'annexe III : ce n'est **pas un système à haut risque**. Les
  bonnes pratiques restent appliquées : documentation (model card, ADR), supervision
  humaine, suivi de la dérive et de la performance réelle (ADR-0014).
- **Sécurité** : la démarche suit les recommandations de l'**OWASP API Security Top 10**
  (authentification, autorisation par rôle, limitation de débit, pas d'exposition de la
  documentation en production) et le **guide de sécurité des API de l'ANSSI** (défense en
  profondeur, moindre privilège).
- **Versionnement et livraison** : *Semantic Versioning* et *Keep a Changelog*
  ([CONTRIBUTING](../CONTRIBUTING.md)).
