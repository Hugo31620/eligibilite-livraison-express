# Grille d'évaluation : où trouver chaque critère

Correspondance entre le barème du projet « Transformer un notebook en application prête à
la production » et les éléments du dépôt. Chaque ligne pointe vers la preuve à montrer en
soutenance.

| Critère (points) | Preuve dans le dépôt | Démonstration rapide |
|---|---|---|
| **Documents de collaboration** (0,5) | [README](../README.md), [CONTRIBUTING](../CONTRIBUTING.md), [CODE_OF_CONDUCT](../CODE_OF_CONDUCT.md), [SECURITY](../SECURITY.md), [LICENSE](../LICENSE), [CHANGELOG](../CHANGELOG.md), modèles d'issues et de PR (`.github/`) | Ouvrir une issue sur GitHub : le formulaire apparaît |
| **Clean Code, séparation dev / test / prod** (0,5) | Ports `abstractions/` ↔ adaptateurs `infrastructure/dev|mongo|rabbitmq`, choix par `APP_ENV` dans `infrastructure/factory.py`, racine de composition `container.py` ; tableau SOLID / DRY / YAGNI du README | [architecture.md § 3](architecture.md#3-un-même-code-trois-environnements) |
| **Architecture : schéma + ADR** (1) | [architecture.md](architecture.md) (composants, observabilité, environnements, cible Azure) ; 14 ADR dans [`docs/adr/`](adr/) | Schéma § 1 |
| **Documentation d'utilisation** (0,5) | README « Démarrage rapide » (Python 3.10+, commandes Windows et Linux), Docker, test, monitoring, prod | `express-train` puis `uvicorn ...` |
| **Organisation du dépôt GitHub** (0,5) | GitFlow : `main`, `develop`, `feature/*`, `release/*`, `hotfix/*` ; tags SemVer ; arborescence `src/`, `tests/unit|integration|api`, `docs/`, `deploy/` | `git log --graph --oneline --all` |
| **Sécurisation de l'infrastructure** (1) | Variables d'environnement (`.env.example`, `.env.prod.example`, secrets hors Git), un seul port public (proxy), image **rootless** (uid 10001, vérifié en CI), secrets GitHub limités par `permissions:`, clés d'API hachées, MongoDB à moindre privilège | ADR-0006, ADR-0007, [ci-cd.md § Secrets](ci-cd.md#secrets-utilisés) |
| **Documentation du code** (0,5) | Docstrings de modules et de classes, **typage** partout (Pydantic, dataclasses, annotations), `ruff` propre | `src/eligibilite_livraison/services/predictor.py` |
| **ADR de déploiement** (1) | ADR-0003 (plateforme Docker), ADR-0004 (Azure, services), ADR-0005 (Blue/Green, rollback), ADR-0009 (orchestration du réentraînement) | ADR-0005 |
| **Documentation de la CI/CD** (1) | [ci-cd.md](ci-cd.md) : schémas du chemin complet, des jobs, de l'image multi-stage, du Blue/Green | Onglet *Actions* de GitHub |
| **Sauvegarde et chargement des artefacts ML** (0,5) | `artifacts/X.Y.Z/` immuable + empreinte SHA-256 vérifiée **avant** `joblib.load` ; l'API **ne réentraîne jamais** au démarrage (chargement paresseux, `/health/ready` = 503 tant que le modèle manque) | ADR-0002 ; test `tests/integration/test_file_model_repository.py` |
| **Docker fonctionnel** (0,5) | `Dockerfile`, `docker-compose.yml` / `.test.yml` / `.prod.yml` | `docker compose up -d` puis `curl localhost:8080/health` |
| **Docker intégré à la CI/CD** (1) | `ci.yml` construit et teste l'image à chaque push ; `release.yml` la publie sur `ghcr.io` à chaque tag | `docker pull ghcr.io/hugo31620/eligibilite-livraison-express:1.4.0` |
| **Docker sécurisé et minimal** (0,5) | Multi-stage `build → test → prod`, base slim, non-root, sans `pip` ni tests ni `.env`, `HEALTHCHECK`, scan **Trivy**, SBOM et provenance | Résumé du job `docker` (taille de l'image) |
| **GitHub Actions fonctionnels** (1) | Lint, tests sur 4 versions de Python avec vrais MongoDB et RabbitMQ, audit, build et contrôle d'image, publication | Badges CI et Release du README |
| **Tests de la pipeline de données (ETL) en CI** (0,5) | Extraction, traduction, qualité, chargement, entraînement : [ci-cd.md § ETL](ci-cd.md#tests-de-la-pipeline-de-données-etl-en-ci) | Rapport JUnit publié par la CI |
| **Traitement par lot (batch)** (0,5) | `POST /v1/predictions/batch` (≤ 1 000 commandes, vectorisé) ; job `retrainer` qui réentraîne par lot (ADR-0009) | `docker compose -f docker-compose.test.yml logs -f retrainer` |
| **Temps réel (bonus)** (0,5) | RabbitMQ Publisher / Consumer, tableau du logisticien mis à jour en direct (SSE), commandes express en tête (ADR-0010) | <http://localhost:8090> avec le compose de test |
| **Monitoring ML + API** (0,5) | Prometheus (RED, SLO, burn rate), Grafana, traces OpenTelemetry / Jaeger, journaux ELK, dérive PSI et ROC AUC réelle (ADR-0011 à 0014, [observability.md](observability.md)) | Grafana <http://localhost:3000> |
| **Estimation budgétaire** (0,5) | [budget.md](budget.md) : hypothèses, tarifs sourcés, ≈ 108 $ / mois en production, leviers chiffrés | — |
| **Normes (RGPD…)** (0,5) | [rgpd.md](rgpd.md) : inventaire, art. 5, conservation, art. 22, registre, plan d'action ; journal d'accès nginx à IP tronquée ; AI Act, OWASP | `deploy/nginx/nginx.conf` |
