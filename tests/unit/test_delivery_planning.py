import pytest

from eligibilite_livraison.domain.delivery import DeliveryLane
from eligibilite_livraison.domain.errors import ModelUnavailableError
from eligibilite_livraison.infrastructure.dev.file_model_repository import FileModelRepository
from eligibilite_livraison.services.logistics import DeliveryBoard, DeliveryPlanningService
from eligibilite_livraison.services.predictor import PredictorProvider
from tests.conftest import MODEL_VERSION
from tests.streaming_fakes import order_event


@pytest.fixture
def board():
    return DeliveryBoard()


@pytest.fixture
def planning(artifacts_dir, board):
    predictors = PredictorProvider(FileModelRepository(artifacts_dir), MODEL_VERSION, 0.5)
    return DeliveryPlanningService(predictors, board)


def test_easy_order_goes_to_the_express_lane(planning, board, valid_order):
    task = planning.handle(order_event(valid_order, "CMD-EASY"))
    assert task.lane == DeliveryLane.EXPRESS
    assert task.model_version == MODEL_VERSION
    assert board.snapshot().tasks == [task]


def test_hard_order_goes_to_the_standard_lane(planning, hard_order):
    task = planning.handle(order_event(hard_order, "CMD-HARD"))
    assert task.lane == DeliveryLane.STANDARD
    assert task.out_of_stock


def test_missing_model_is_reported_so_the_message_can_be_retried(tmp_path, board, valid_order):
    predictors = PredictorProvider(FileModelRepository(tmp_path), MODEL_VERSION, 0.5)
    with pytest.raises(ModelUnavailableError):
        DeliveryPlanningService(predictors, board).handle(order_event(valid_order))
    assert board.snapshot().tasks == []
