from __future__ import annotations

import pytest

from game.case import Case, load_case
from game.state import GameState


@pytest.fixture(scope="session")
def case() -> Case:
    return load_case()


@pytest.fixture
def state(case: Case) -> GameState:
    return GameState.new(case)
