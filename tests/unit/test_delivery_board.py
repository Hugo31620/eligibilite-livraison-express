import threading
from datetime import date, timedelta

import pytest

from eligibilite_livraison.domain.delivery import DeliveryLane, DeliveryTask
from eligibilite_livraison.domain.errors import OrderNotFoundError
from eligibilite_livraison.services.logistics import DeliveryBoard
from tests.streaming_fakes import NOW, order_event

DAY = date(2026, 11, 20)


@pytest.fixture
def make_task(valid_order):
    def make(order_id="CMD-1", day=DAY, lane=DeliveryLane.EXPRESS, **order_changes):
        event = order_event({**valid_order, **order_changes}, order_id, day)
        return DeliveryTask(
            order_id=order_id,
            source=event.source,
            delivery_date=day,
            received_at=NOW,
            lane=lane,
            probability=0.9 if lane == DeliveryLane.EXPRESS else 0.2,
            model_version="1.0.0",
            order=event.order,
        )

    return make


@pytest.fixture
def board():
    return DeliveryBoard(days_kept=3, clock=lambda: NOW)


def test_empty_board_has_no_day(board):
    snapshot = board.snapshot()
    assert snapshot.day is None
    assert snapshot.tasks == []
    assert snapshot.summary.total == 0


def test_default_day_is_the_most_recent_one(board, make_task):
    board.upsert(make_task("CMD-1", DAY))
    board.upsert(make_task("CMD-2", DAY + timedelta(days=1)))
    snapshot = board.snapshot()
    assert snapshot.days == [DAY + timedelta(days=1), DAY]
    assert [task.order_id for task in snapshot.tasks] == ["CMD-2"]
    assert [task.order_id for task in board.snapshot(DAY).tasks] == ["CMD-1"]


def test_current_day_follows_the_last_order_received_even_if_older(board, make_task):
    board.upsert(make_task("CMD-1", DAY + timedelta(days=5)))
    board.upsert(make_task("CMD-2", DAY))
    assert board.snapshot().day == DAY
    board.upsert(make_task("CMD-1", DAY + timedelta(days=5)))  # relivraison : ne change rien
    assert board.snapshot().day == DAY


def test_tasks_are_sorted_by_what_to_prepare_first(board, make_task):
    board.upsert(make_task("CMD-STD", lane=DeliveryLane.STANDARD, hour=8))
    board.upsert(make_task("CMD-EXP-LATE", hour=15))
    board.upsert(make_task("CMD-EXP-EARLY", hour=9))
    board.upsert(make_task("CMD-EXP-DONE", hour=7))
    board.mark_prepared("CMD-EXP-DONE")

    order = [task.order_id for task in board.snapshot().tasks]
    assert order == ["CMD-EXP-EARLY", "CMD-EXP-LATE", "CMD-STD", "CMD-EXP-DONE"]


def test_summary_counts(board, make_task):
    board.upsert(make_task("CMD-1"))
    board.upsert(make_task("CMD-2", stock_available=0))
    board.upsert(make_task("CMD-3", lane=DeliveryLane.STANDARD))
    board.mark_prepared("CMD-1")

    summary = board.snapshot().summary
    assert (summary.total, summary.express, summary.standard) == (3, 2, 1)
    assert summary.prepared == 1
    assert summary.express_to_prepare == 1
    assert summary.out_of_stock == 1


def test_redelivered_message_is_idempotent_and_keeps_the_work_done(board, make_task):
    assert board.upsert(make_task("CMD-1")) is True
    board.mark_prepared("CMD-1")

    assert board.upsert(make_task("CMD-1")) is False  # même message livré deux fois
    tasks = board.snapshot().tasks
    assert len(tasks) == 1
    assert tasks[0].prepared is True
    assert tasks[0].prepared_at == NOW


def test_preparation_can_be_cancelled(board, make_task):
    board.upsert(make_task("CMD-1"))
    board.mark_prepared("CMD-1")
    task = board.mark_prepared("CMD-1", prepared=False)
    assert task.prepared is False
    assert task.prepared_at is None


def test_unknown_order_cannot_be_marked(board):
    with pytest.raises(OrderNotFoundError):
        board.mark_prepared("CMD-INCONNUE")


def test_old_days_are_forgotten(board, make_task):
    for offset in range(5):
        board.upsert(make_task(f"CMD-{offset}", DAY + timedelta(days=offset)))
    assert board.snapshot().days == [DAY + timedelta(days=n) for n in (4, 3, 2)]
    with pytest.raises(OrderNotFoundError):
        board.mark_prepared("CMD-0")


def test_the_day_still_active_is_kept_even_if_its_date_is_older(board, make_task):
    for offset in (10, 11, 12):
        board.upsert(make_task(f"CMD-{offset}", DAY + timedelta(days=offset)))
    board.upsert(make_task("CMD-TODAY", DAY))  # 4 jours pour 3 places : le 10 part
    assert board.snapshot().day == DAY
    assert DAY + timedelta(days=10) not in board.snapshot().days


def test_waiting_reader_is_woken_up_by_a_change(board, make_task):
    version = board.version
    woken: list[int] = []
    reader = threading.Thread(target=lambda: woken.append(board.wait_for_change(version, 5)))
    reader.start()
    board.upsert(make_task("CMD-1"))
    reader.join(timeout=5)
    assert woken == [version + 1]


def test_wait_returns_on_timeout_or_close(board):
    assert board.wait_for_change(board.version, timeout=0.01) == board.version
    board.close()
    assert board.closed
    assert board.wait_for_change(board.version, timeout=5) == board.version


def test_days_kept_must_be_positive():
    with pytest.raises(ValueError, match="days_kept"):
        DeliveryBoard(days_kept=0)
