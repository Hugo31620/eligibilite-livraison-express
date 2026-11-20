import pytest

from eligibilite_livraison.config import Settings
from eligibilite_livraison.data.synthetic import SyntheticDatasetSource
from eligibilite_livraison.domain.errors import ConfigurationError
from eligibilite_livraison.infrastructure.dev.sqlite_order_store import SqliteOrderStore
from eligibilite_livraison.infrastructure.factory import build_infrastructure


def test_dev_uses_local_storage_and_synthetic_data(tmp_path):
    infrastructure = build_infrastructure(Settings(orders_db_path=tmp_path / "orders.db"))
    assert isinstance(infrastructure.order_store, SqliteOrderStore)
    assert isinstance(infrastructure.dataset_source, SyntheticDatasetSource)


@pytest.mark.parametrize("env", ["test", "prod"])
def test_test_and_prod_use_mongodb_without_connecting_at_startup(env):
    from eligibilite_livraison.infrastructure.mongo.erp_dataset_source import (
        MongoErpDatasetSource,
    )
    from eligibilite_livraison.infrastructure.mongo.mongo_order_store import MongoOrderStore

    # Hôte inexistant : la construction doit réussir, la connexion n'a lieu qu'à l'usage.
    settings = Settings(env=env, mongo_uri="mongodb://hote-inexistant.invalid:27017")
    infrastructure = build_infrastructure(settings)

    assert isinstance(infrastructure.order_store, MongoOrderStore)
    assert isinstance(infrastructure.dataset_source, MongoErpDatasetSource)


def test_unknown_environment_is_refused():
    with pytest.raises(ConfigurationError, match="staging"):
        build_infrastructure(Settings(env="staging"))


def test_streaming_is_disabled_without_broker(tmp_path):
    from eligibilite_livraison.infrastructure.dev.disabled_event_publisher import (
        DisabledEventPublisher,
    )

    infrastructure = build_infrastructure(Settings(orders_db_path=tmp_path / "orders.db"))
    assert isinstance(infrastructure.event_publisher, DisabledEventPublisher)


def test_rabbitmq_is_used_without_connecting_at_startup(tmp_path):
    pytest.importorskip("pika")
    from eligibilite_livraison.infrastructure.factory import build_event_consumer
    from eligibilite_livraison.infrastructure.rabbitmq.consumer import RabbitMqOrderEventConsumer
    from eligibilite_livraison.infrastructure.rabbitmq.publisher import (
        RabbitMqOrderEventPublisher,
    )

    settings = Settings(
        orders_db_path=tmp_path / "orders.db",
        rabbitmq_url="amqp://user:pass@hote-inexistant.invalid:5672/%2F",
    )
    assert isinstance(build_infrastructure(settings).event_publisher, RabbitMqOrderEventPublisher)
    assert isinstance(build_event_consumer(settings), RabbitMqOrderEventConsumer)


def test_consumer_requires_a_broker():
    from eligibilite_livraison.infrastructure.factory import build_event_consumer

    with pytest.raises(ConfigurationError, match="RABBITMQ_URL"):
        build_event_consumer(Settings())


def test_erp_feed_only_exists_in_test_and_prod():
    from eligibilite_livraison.infrastructure.factory import build_new_order_source

    with pytest.raises(ConfigurationError, match="flux ERP"):
        build_new_order_source(Settings(env="dev"))


def test_erp_feed_reads_the_analytical_database_lazily():
    pytest.importorskip("pymongo")
    from eligibilite_livraison.infrastructure.factory import build_new_order_source
    from eligibilite_livraison.infrastructure.mongo.erp_new_order_source import (
        MongoErpNewOrderSource,
    )

    settings = Settings(env="test", mongo_uri="mongodb://hote-inexistant.invalid:27017")
    assert isinstance(build_new_order_source(settings), MongoErpNewOrderSource)
