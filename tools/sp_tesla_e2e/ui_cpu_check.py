#!/usr/bin/env python3
"""Failures before running:
- GPU imports reachable in CPU mode, or installer still requires GL.
- Missing host viewport, or tile refresh occurs after screen drawing starts.
- CPU rasterizer bypasses render texture, scale, clipping, fill or gradient.
- Padded NV12 loses color on engagement or cabin mirror/brightness breaks.
Run big_screen_e2e.py --host with RAYLIB_BACKEND=headless for the pixel cases.
"""
import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def main():
  lib = ROOT / 'openpilot/system/ui/lib'
  # Only these GPU-only modules may issue shader calls. Elsewhere all GPU
  # imports must be inside an explicit positive backend.gpu branch.
  gpu_files = {lib / f'{name}.py' for name in ('egl', 'shader_polygon', 'gpu_camera')}
  assert all(p.is_file() for p in gpu_files)
  for folder in ('openpilot/system/ui', 'openpilot/selfdrive/ui', 'openpilot/tesla/ui'):
    for path in (ROOT / folder).rglob('*.py'):
      if path in gpu_files:
        continue
      source = path.read_text(encoding='utf-8')
      assert 'load_shader' not in source and 'begin_shader_mode' not in source, path
      tree = ast.parse(source)
      guarded = {n for branch in ast.walk(tree) if isinstance(branch, ast.If) and ast.unparse(branch.test) == 'backend.gpu'
                 for stmt in branch.body for n in ast.walk(stmt)}
      for node in ast.walk(tree):
        if isinstance(node, (ast.ImportFrom, ast.Import)):
          names = [a.name.split('.')[-1] for a in node.names]
          if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module.split('.')[-1])
          if set(names) & {p.stem for p in gpu_files}:
            assert node in guarded, path
  build = (ROOT / 'openpilot/selfdrive/ui/SConscript').read_text(encoding='utf-8')
  assert 'raylib_libs = common + ["raylib_comma", "drm"]' in build
  assert not any(name in build for name in ('GLESv2', 'EGL', 'gbm'))
  render = (lib / 'application.py').read_text(encoding='utf-8').split('  def render(self):', 1)[1]
  assert render.index('self._host.viewport()') < render.index('rl.begin_drawing()') < render.index('self._host.render()')
  assert 'self._mouse.to_logical = self._host.to_logical' in (lib / 'application.py').read_text(encoding='utf-8')
  print('CPU UI imports, DRM linkage and host ordering OK')


if __name__ == '__main__':
  main()
