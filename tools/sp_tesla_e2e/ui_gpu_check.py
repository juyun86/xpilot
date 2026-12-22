#!/usr/bin/env python3
"""Failure cases:
- Default CPU imports GL, or missing/partial/wrong GPU wheel shadows the CPU wheel.
- GPU selects system raylib, or a failed native import/window retries in the contaminated interpreter.
- Stale, unknown or false ChestnutActive leaves QCOM competing at 60 FPS.
- A native exit during startup causes repeated failed GPU launches.
"""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from openpilot.system.ui.lib import backend


def main():
  with TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True), patch.dict(sys.modules), patch.object(sys, 'path', sys.path.copy()):
    root = Path(tmp)
    with patch.object(backend, 'GPU_DIR', root):
      selected = []

      def start():
        selected.append(backend.gpu)

      backend.launch(start)
      os.environ['XPILOT_GPU_UI'] = '1'
      backend.launch(start)
      for name in ('pyray', 'raylib'):
        (root / name).mkdir()
        (root / name / '__init__.py').write_text('')
      meta = root / 'comma_deps_raylib-6.0.0.1.post103.dist-info'
      meta.mkdir()
      (meta / 'METADATA').write_text('Name: comma-deps-raylib\nVersion: 6.0.0.1.post112\n')
      extension = root / 'raylib/_raylib_cffi_comma.abi3.so'
      extension.touch()
      backend.launch(start)
      assert selected == [False] * 3 and str(root) not in sys.path
      (meta / 'METADATA').write_text('Name: comma-deps-raylib\nVersion: 6.0.0.1.post103\n')
      (root / 'raylib/__init__.py').write_text(
        'from types import SimpleNamespace\n_cffi = SimpleNamespace(__file__=' + repr(str(extension)) + ')\n')
      with patch.dict(sys.modules), patch.object(sys, 'path', sys.path.copy()), patch.dict(os.environ):
        backend.launch(start)
        assert selected[-1] and sys.path[0] == str(root) and os.environ['RAYLIB_BACKEND'] == 'comma'
        assert 'openpilot.system.ui.lib.cpu' not in sys.modules
      # No first frame: the next manager restart must stay on CPU.
      backend.launch(start)
      assert not selected[-1]
      backend.ready()
      for failure in ('import', 'window'):
        (root / 'pyray/__init__.py').write_text('raise ImportError("broken wheel")' if failure == 'import' else '')
        with patch.dict(sys.modules), patch.object(sys, 'path', sys.path.copy()), patch.dict(os.environ), patch.object(os, 'execve') as restart:
          def broken_window(failure=failure):
            assert failure == 'window' and backend.gpu
            raise RuntimeError('no EGL display')
          backend.launch(broken_window)
          restart.assert_called_once()
          assert restart.call_args.args[2]['XPILOT_GPU_UI'] == '0'
          backend.ready()

  assert [backend.gpu_fps(on, active, '') for on, active in
          [(False, None), (True, True), (True, False), (True, None), (True, True)]] == [60, 60, 30, 30, 60]
  for value in ('0', '70', 'oops', '-1'):
    assert backend.gpu_fps(True, False, value) == 30
  assert backend.gpu_fps(True, False, '24') == 24
  assert backend.gpu_fps(True, False, '60') == 60
  print('UI backend selection, clean CPU restart and GPU pacing OK')


if __name__ == '__main__':
  main()
