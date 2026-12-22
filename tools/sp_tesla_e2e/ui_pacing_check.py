#!/usr/bin/env python3
"""Failure cases:
- GPU sleeps through first press, a long drag, second finger, release or page change.
- Pacing changes filter constants, CPU mode or the QCOM ceiling.
- Waiting for touch consumes raylib input or fails on an invalid descriptor.
"""
import ast
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from openpilot.system.ui.lib import backend


def main():
  source = Path(backend.__file__).with_name('application.py').read_text(encoding='utf-8')
  for method in (x for x in ast.walk(ast.parse(source)) if isinstance(x, ast.FunctionDef)):
    if any(isinstance(x, ast.Attribute) and x.attr == '_target_fps' and isinstance(x.ctx, ast.Store) for x in ast.walk(method)):
      assert method.name in ('__init__', 'init_window'), method.name

  with patch.dict(os.environ, {}, clear=True), patch('time.monotonic', return_value=0.) as clock:
    assert backend.make_pacer() is None
    with patch.object(backend, 'gpu', True):
      p = backend.make_pacer()
      assert p.rate == 60
      clock.return_value = 1.499
      assert p.rate == 60
      clock.return_value = 1.5
      assert p.rate == 10
      p.update(True, 60)
      assert p.rate == 20
      p.touch(0, True)
      p.touch(1, True)
      p.touch(0, False)
      clock.return_value = 5.
      assert p.rate == 60
      p.touch(1, False)
      clock.return_value = 6.49
      assert p.rate == 60
      clock.return_value = 6.5
      assert p.rate == 20
      p.update(False, 60)
      assert p.rate == 10
      p.activity()
      assert p.rate == 60
      p.update(True, 30)
      assert p.rate == 30
      os.environ['XPILOT_GPU_ADAPTIVE'] = '0'
      fixed = backend.make_pacer()
      clock.return_value = 100.
      assert fixed.rate == 60
      p.wake.set()
      assert p.rate == 20
      p.wait()
      assert p.wake.is_set()  # only the queue consumer may clear this
  if sys.platform == 'linux':
    reader, writer = os.pipe()
    try:
      os.write(writer, b'first tap')
      assert backend.wait_input(reader)
      assert os.read(reader, 9) == b'first tap'
      os.close(reader)
      assert not backend.wait_input(reader)
    finally:
      os.close(writer)
  print('GPU idle, touch, page, opt-out, CPU isolation and stable filter rate OK')


if __name__ == '__main__':
  main()
