"""Failure modes for the model upgrade:
- QCOM gets the stale catalog or the Chestnut slot, or duplicate short names pick the wrong artifact.
- Interrupted transfers reuse different weights, lose pieces, or publish failures as success (test_manager_download).
- Lead means mix with deviations, calibration ramps from zero, or turn cleanup wipes lane changes (sibling tests).
- Native recurrent inputs alias their outputs, or advance on failed inference.
- Writable weights reserve swap or modify disk. New tinygrad fails to compile or copies stale frames.
"""
import mmap
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

from openpilot.sunnypilot.models.fetcher import ModelFetcher
from openpilot.sunnypilot.models.helpers import resolve_bundle_by_ref
from openpilot.sunnypilot.modeld_v2 import helpers


class TestModelUpgrade(unittest.TestCase):
  def test_catalog_slots(self):
    for chestnut, filename in ((False, "driving_models_v27.json"), (True, "driving_models_chestnut_v28.json")):
      source = ModelFetcher.active_source(chestnut)
      url, suffix = ModelFetcher.MODEL_SOURCES[source]
      self.assertEqual(url.rsplit("/", 1)[1], filename)
      self.assertEqual(suffix, "_Chestnut" if chestnut else "")
    old, new = (SimpleNamespace(internalName="SM", ref=ref) for ref in ("sad", "springbock"))
    self.assertEqual(resolve_bundle_by_ref("springbock", {"chestnut": [old, new]}), (new, "chestnut"))

  def test_state_rotation(self):
    from openpilot.sunnypilot.modeld_v2.model_adapters import NativeTinygradAdapter
    adapter = NativeTinygradAdapter.__new__(NativeTinygradAdapter)
    current, future = object(), object()
    adapter.host, adapter.frame_inputs = None, {}
    adapter.state_pairs = {"feat": "next_feat"}
    adapter.input_queues = {"feat": current}
    adapter.outputs = {"next_feat": future, "outputs": object()}
    adapter.run_model = Mock(side_effect=[None, RuntimeError])
    self.assertIs(adapter.run(), adapter.outputs["outputs"])
    self.assertIs(adapter.input_queues["feat"], future)
    self.assertIs(adapter.outputs["next_feat"], current)
    with self.assertRaises(RuntimeError):
      adapter.run()
    self.assertIs(adapter.input_queues["feat"], future)

  def test_private_mapping(self):
    with TemporaryDirectory() as tmp:
      path = str(Path(tmp) / "plain.pkl")
      helpers.write_bundle(path, {"run": ({"data": [0, 3]}, b"abc")})
      with patch.object(helpers.mmap, "mmap", wraps=mmap.mmap) as mapping:
        parts, _ = helpers.read_parts(path)
        if sys.platform == "linux":
          self.assertTrue(mapping.call_args.kwargs.get("flags", 0) & 0x4000)
      parts["run"][1][0] = 42
      self.assertEqual(helpers.read_parts(path)[0]["run"][1][0], ord("a"))

  def test_repeated_copy(self):
    from tinygrad import Tensor
    from openpilot.selfdrive.modeld.modeld import compile_copy, run_with_model_source
    from openpilot.tesla.model_source import ModelSource
    self.assertTrue(callable(run_with_model_source) and callable(ModelSource))
    host = np.arange(16, dtype=np.float32)
    copy = compile_copy(Tensor(host, device="NPY").to("CPU"))
    for _ in range(2):
      np.testing.assert_array_equal((copy() * 2).numpy(), host * 2)
      host += 3
