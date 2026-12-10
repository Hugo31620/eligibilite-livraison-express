# CI/CD : du poste du développeur à la production

Ce document décrit le chemin complet d'une modification, de la branche `feature/*` à la
mise en production. Les fichiers concernés sont
[`ci.yml`](../.github/workflows/ci.yml), [`release.yml`](../.github/workflows/release.yml),
le [`Dockerfile`](../Dockerfile) et [CONTRIBUTING.md](../CONTRIBUTING.md). La stratégie de
mise en production est décidée dans l'[ADR-0005](adr/ADR-0005-strategie-de-deploiement.md).

## Vue d'ensemble

```mermaid
flowchart LR
    dev["Poste du développeur<br/>ruff + pytest en local"] -- "git push" --> feat["feature/*"]
    feat -- "Pull Request" --> ci_pr{{"CI (ci.yml)"}}
    ci_pr -- "vert + revue" --> develop["develop"]
    develop -- "push" --> ci_dev{{"CI (ci.yml)"}}
    develop -- "release/X.Y.Z<br/>version + CHANGELOG" --> rel["release/*"]
    rel -- "merge" --> main["main"]
    main -- "tag vX.Y.Z" --> cd{{"Release (release.yml)"}}
    cd -- "image testée, SBOM, provenance" --> ghcr[("ghcr.io<br/>:X.Y.Z  :X.Y  :latest")]
    ghcr -- "déploiement Blue/Green<br/>(ADR-0005)" --> prod["Production"]
    hot["hotfix/*"] -- "depuis main" --> main
```

## 1. Intégration continue — `ci.yml`

Déclenchée à **chaque push** sur `main`, `develop`, `feature/**`, `release/**`,
`hotfix/**` et à **chaque Pull Request** vers `main` ou `develop`. Une PR ne peut être
fusionnée que si la CI est verte.

```mermaid
flowchart TB
    push(["push / pull_request"]) --> lint & test & audit
    lint["lint<br/>ruff check"]
    test["test — matrice Python 3.10 → 3.13<br/>services : vrai MongoDB + vrai RabbitMQ<br/>pytest (≈ 350 tests) + rapport JUnit"]
    audit["audit<br/>pip-audit (informatif)"]
    lint & test --> docker
    subgraph docker["docker (si lint et test sont verts)"]
        direction TB
        d1["valider les 4 fichiers compose"] --> d2["nginx -t"] --> d3["promtool : config + règles SLO"]
        d3 --> d4["build cible test<br/>(pytest + ruff DANS l'image)"] --> d5["build cible prod"]
        d5 --> d6["contrôles : uid 10001, ni pytest ni pip,<br/>/health répond"] --> d7["taille de l'image + scan Trivy"]
    end
```

| Job | Ce qui est vérifié | Bloquant |
|---|---|:-:|
| `lint` | Style, imports, bugs probables (`ruff`, règles E, F, I, N, UP, B, SIM, C4, PT) | ✅ |
| `test` | Toute la suite `pytest` sur 4 versions de Python, avec un **vrai MongoDB** et un **vrai RabbitMQ** | ✅ |
| `audit` | Vulnérabilités connues des dépendances (`pip-audit`) | ❌ informatif |
| `docker` | Compose valides, config nginx, règles Prometheus, tests rejoués dans l'image, image de prod non-root et minimale qui démarre, scan Trivy | ✅ (Trivy informatif) |

### Tests de la pipeline de données (ETL) en CI

La pipeline de données est testée à chaque exécution du job `test` :

| Étape ETL | Tests |
|---|---|
| **Extraction** depuis l'ERP (MongoDB) | `tests/integration/test_erp_dataset_source.py`, `test_erp_new_order_source.py`, `test_mongo_erp_end_to_end.py` (vrai MongoDB en CI) |
| **Transformation** : couche anti-corruption (vocabulaire, unités, valeurs inconnues rejetées et comptées) | `tests/unit/test_erp_translation.py` |
| **Qualité** : validation et nettoyage (`validate(clean(x))` passe toujours) | `tests/unit/test_data_quality.py`, `test_synthetic_source.py` |
| **Chargement** : stockage des commandes (contrat rejoué sur SQLite, `mongomock`, vrai MongoDB) | `tests/integration/test_order_store.py` |
| **Entraînement** de bout en bout puis prédiction | `tests/integration/test_training_service.py`, `test_retraining.py` |
| **Flux temps réel** ERP → RabbitMQ → tableau | `tests/unit/test_erp_feed.py`, `tests/integration/test_rabbitmq_stream.py` (vrai RabbitMQ en CI) |

### Image Docker construite en plusieurs étapes

```mermaid
flowchart LR
    build["build<br/>roues Python"] --> test_stage["test<br/>+ pytest, ruff : la CI exécute<br/>les tests DANS l'image"]
    build --> prod_stage["prod (slim)<br/>uid 10001, sans pip, sans tests,<br/>sans .env ni doc, HEALTHCHECK"]
```

L'image de production n'est publiée **que si l'étape `test` de la même image passe**.

## 2. Livraison continue — `release.yml`

Déclenchée par un **tag `vX.Y.Z`**, créé à la fin d'une branche `release/*` ou
`hotfix/*` (GitFlow, voir [CONTRIBUTING](../CONTRIBUTING.md#publier-une-version-mainteneurs)).

1. **Cohérence** : le tag doit être égal à la version de `pyproject.toml`, et le
   `CHANGELOG.md` doit avoir une section pour cette version. Sinon, échec.
2. **Tests dans l'image** (cible `test`).
3. **Construction et publication** de la cible `prod` sur
   `ghcr.io/hugo31620/eligibilite-livraison-express` avec les tags `X.Y.Z`, `X.Y` et
   `latest`, plus un **SBOM** et une **attestation de provenance**.
4. **Release GitHub** créée avec les notes extraites du CHANGELOG.

### Secrets utilisés

| Secret | Où | Usage |
|---|---|---|
| `GITHUB_TOKEN` | Fourni automatiquement par GitHub, droits limités par `permissions:` (`contents: write`, `packages: write` pour la release ; `contents: read` pour la CI) | Publier sur `ghcr.io`, créer la Release |
| `GHCR_TOKEN` (facultatif) | Secret du dépôt (*Settings → Secrets and variables → Actions*) | Publier vers un autre registre que celui du propriétaire |

Aucun secret applicatif (clés d'API, mot de passe MongoDB) n'est utilisé par la CI : les
tests créent leurs propres clés dans des dossiers temporaires, et MongoDB / RabbitMQ de CI
sont jetables.

## 3. Déploiement — stratégie Blue/Green (ADR-0005)

```mermaid
sequenceDiagram
    participant Ops as Mainteneur
    participant ACA as Azure Container Apps
    participant Blue as Révision blue (en service)
    participant Green as Révision green (nouvelle)
    Ops->>ACA: déployer l'image ghcr.io/...:X.Y.Z, label green, 0 % du trafic
    ACA->>Green: démarre
    Ops->>Green: tests de fumée (health/ready, /v1/model, prédictions de référence)
    alt tests verts
        Ops->>ACA: green = 100 %, blue = 0 %
        Note over Blue: reste active 24 h pour un retour arrière en une commande
    else échec
        Ops->>ACA: désactiver green (blue n'a jamais cessé de servir)
    end
```

- **Changement de modèle seul** : même image, autre `MODEL_VERSION`, donc nouvelle révision,
  même procédure. Le `retrainer` publie une nouvelle version **sans la servir** : la mise en
  service reste une décision humaine (ADR-0009, ADR-0014).
- **Hotfix** : branche `hotfix/X.Y.Z` depuis `main`, même chaîne de tests (jamais sautée),
  fusion dans `main` **et** `develop`.
- Le déploiement vers Azure n'est pas automatisé dans ce dépôt (voir « non fait » dans le
  README). L'étape suivante serait un job `deploy` déclenché après `release.yml`, avec une
  identité fédérée (OIDC) plutôt qu'un secret stocké.

## 4. Environnements

| | dev | test | prod |
|---|---|---|---|
| Lancement | `uvicorn` ou `docker compose` | `docker-compose.test.yml` (+ observabilité) | `docker-compose.prod.yml` / Azure |
| Image | construite localement | construite localement | **épinglée** `ghcr.io/...:X.Y.Z` |
| Données | jeu synthétique, SQLite | simulateur ERP, MongoDB | ETL de l'entreprise, MongoDB authentifié |
| Secrets | `.env` local (hors Git) | `secrets/` local | `.env.prod` hors Git / Key Vault |
| `/docs` | ✅ | ❌ | ❌ |
