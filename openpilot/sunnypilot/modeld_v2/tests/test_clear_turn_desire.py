"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import numpy as np
from tinygrad.tensor import Tensor

from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.modeld_v2.modeld import ModelState


class TestClearTurnDesire(OpenpilotTestCase):
  def test_clears_only_turn_history(self):
    desire_q = Tensor(np.ones((100, 1, 8), np.float32)).contiguous().realize()
    img_q = Tensor(np.ones((10, 8), np.float32)).contiguous().realize()
    model = SimpleNamespace(constants=SimpleNamespace(DESIRE_LEN=8), adapter=SimpleNamespace(input_queues={'desire_q': desire_q, 'img_q': img_q}))
    ModelState.clear_turn_desire(cast(ModelState, model))
    history = desire_q.numpy()
    assert (history[..., 1:3] == 0).all()
    assert (history[..., [0, 3, 4, 5, 6, 7]] == 1).all()
    assert (img_q.numpy() == 1).all()

  def test_unmapped_history_is_written_back(self):
    # USB device memory can return a staging copy even with allow_zero_copy.
    queue = Tensor(np.ones((4, 1, 8), np.float32)).realize()
    model = SimpleNamespace(constants=SimpleNamespace(DESIRE_LEN=8), adapter=SimpleNamespace(input_queues={'state_desire_q': queue}))
    with patch.object(queue.uop.buffer, '_host_mv', return_value=None):
      ModelState.clear_turn_desire(cast(ModelState, model))
    np.testing.assert_array_equal(queue.numpy()[0, 0], [1, 0, 0, 1, 1, 1, 1, 1])
