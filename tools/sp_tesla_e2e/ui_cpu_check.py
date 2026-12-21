#!/usr/bin/env python3
"""Failures before running:
- Removed rendering modules still referenced, or installer still requires GL.
- Missing host viewport, or tile refresh occurs after screen drawing starts.
- CPU rasterizer bypasses render texture, scale, clipping, fill or gradient.
- Padded NV12 loses color on engagement or cabin mirror/brightness breaks.
- A blit flips, mirrors or corrupts adjacent pixels, or writes through a bound FBO.
- Scaling allocates per frame, shares scratch between threads or reuses the wrong shape.
- Empty, fractional, offscreen or rotated targets use the fast path.
Run big_screen_e2e.py --host with RAYLIB_BACKEND=headless for the pixel cases.
"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np


ROOT = Path(__file__).resolve().parents[2]


def check_blit(lib):
  # The CI job has NumPy but no window system or raylib wheel.
  native = Mock()
  native.rlGetActiveFramebuffer.return_value = 0
  native.GetScreenWidth.return_value = 2160
  native.GetScreenHeight.return_value = 1080
  ffi = Mock()
  ffi.dlopen.return_value = native
  spec = spec_from_file_location('cpu', lib / 'cpu.py')
  cpu = module_from_spec(spec)
  with patch.dict('sys.modules', cffi=SimpleNamespace(FFI=lambda: ffi), raylib=SimpleNamespace(_cffi=SimpleNamespace(__file__='fake'))):
    spec.loader.exec_module(cpu)
  blit = cpu.blit_pixels
  raw = np.zeros((1080, 2160, 4), np.uint8)
  cpu.screen = lambda: raw
  pixels = np.array([[1, 2, 3], [4, 5, 6]], np.uint32)
  def rect(x, y, w, h):
    return SimpleNamespace(x=x, y=y, width=w, height=h)

  for scale in (1, 3):
    raw.fill(0)
    w, h = 3 * scale, 2 * scale
    assert blit(pixels, rect(17, 23, w, h))
    actual = raw.view(np.uint32)[::-1, :, 0]
    expected = np.repeat(np.repeat(pixels, scale, axis=0), scale, axis=1)
    np.testing.assert_array_equal(actual[23:23 + h, 17:17 + w], expected)
    assert np.count_nonzero(actual) == w * h

  from concurrent.futures import ThreadPoolExecutor
  with patch.object(np, 'take', wraps=np.take) as take:
    def scale_buffer(w):
      assert blit(pixels, rect(0, 0, w, 2))
      buf = take.call_args.kwargs.get('out')
      assert buf is not None and buf.shape == (2, w)
      return buf

    first = scale_buffer(9)
    assert scale_buffer(9) is first
    with ThreadPoolExecutor(1) as pool:
      assert pool.submit(scale_buffer, 9).result() is not first
    scale_buffer(6)
    np.testing.assert_array_equal(raw.view(np.uint32)[::-1, :, 0][:2, :6], pixels.repeat(2, axis=1))

  raw.fill(0)
  dest = rect(0, 0, 3, 2)
  for args in [(-1, 0, 3, 2), (2158, 0, 3, 2), (0, 1079, 3, 2), (0, 0, 0, 2), (0.25, 0, 3, 2), (0, 0, 3, float('nan'))]:
    assert not blit(pixels, rect(*args))
  for invalid in (None, pixels[:0], pixels[:, :0], pixels.astype(np.uint8), pixels.ravel()):
    assert not blit(invalid, dest)
  native.rlGetActiveFramebuffer.return_value = 1
  assert not blit(pixels, dest)
  native.rlGetActiveFramebuffer.return_value = 0
  assert not raw.any()
  raw = raw.reshape(2160, 1080, 4)
  assert not blit(pixels, dest) and not raw.any()


def main():
  lib = ROOT / 'openpilot/system/ui/lib'
  check_blit(lib)
  for old in ('egl', 'shader_polygon'):
    assert not (lib / f'{old}.py').exists(), f'legacy {old} renderer still present'
    for folder in ('openpilot', 'tools'):
      for path in (ROOT / folder).rglob('*.py'):
        assert f'ui.lib.{old}'.encode() not in path.read_bytes(), path
  for folder in ('openpilot/system/ui', 'openpilot/selfdrive/ui', 'openpilot/tesla/ui'):
    for path in (ROOT / folder).rglob('*.py'):
      source = path.read_text(encoding='utf-8')
      assert 'load_shader' not in source and 'begin_shader_mode' not in source, path
  build = (ROOT / 'openpilot/selfdrive/ui/SConscript').read_text(encoding='utf-8')
  assert 'raylib_libs = common + ["raylib_comma", "drm"]' in build
  assert not any(name in build for name in ('GLESv2', 'EGL', 'gbm'))
  render = (lib / 'application.py').read_text(encoding='utf-8').split('  def render(self):', 1)[1]
  assert render.index('self._host.viewport()') < render.index('rl.begin_drawing()') < render.index('self._host.render()')
  assert 'self._mouse.to_logical = self._host.to_logical' in (lib / 'application.py').read_text(encoding='utf-8')
  print('CPU UI imports, DRM linkage and host ordering OK')


if __name__ == '__main__':
  main()
