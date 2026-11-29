"""Regression tests for safe shutdown with active producers."""

import ast
from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    "scheduler_ok,consumer_ok,consumer_running,expected_drain",
    [
        (True, True, False, True),
        (True, False, True, False),
        (False, True, False, False),
        (False, False, True, False),
        (True, False, False, False),
        (False, False, False, False),
    ],
)
def test_shutdown_guard(
    scheduler_ok,
    consumer_ok,
    consumer_running,
    expected_drain,
):
    path = Path("scripts/run_hotel_mvp.py")
    tree = ast.parse(path.read_text())

    blocks = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "durable_pipeline"
        and any(
            isinstance(item, ast.Name)
            and item.id == "producers_stopped"
            for item in ast.walk(node)
        )
    ]

    assert len(blocks) == 1

    pipeline = Mock()
    pipeline.stop.return_value = True

    consumer = Mock()
    consumer.is_running = consumer_running

    namespace = {
        "durable_pipeline": pipeline,
        "scheduler_ok": scheduler_ok,
        "consumer_ok": consumer_ok,
        "consumer": consumer,
    }

    module = ast.Module(
        body=[blocks[0]],
        type_ignores=[],
    )

    exec(
        compile(module, str(path), "exec"),
        namespace,
    )

    pipeline.stop.assert_called_once_with(
        drain=expected_drain,
        producers_stopped=expected_drain,
    )

    assert namespace["clips_stopped"] is consumer_ok
