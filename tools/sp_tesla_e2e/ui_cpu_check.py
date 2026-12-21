#!/usr/bin/env python3
"""Failures before running:
- Removed rendering modules still referenced, or installer still requires GL.
- Missing host viewport, or tile refresh occurs after screen drawing starts.
- CPU rasterizer bypasses render texture, scale, clipping, fill or gradient.
- Padded NV12 loses color on engagement or cabin mirror/brightness breaks.
Run big_screen_e2e.py --host with RAYLIB_BACKEND=headless for the pixel cases.
"""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def main():
  lib = ROOT / 'openpilot/system/ui/lib'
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
