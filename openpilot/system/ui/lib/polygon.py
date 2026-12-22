import functools
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pyray as rl

from openpilot.system.ui.lib import cpu
from openpilot.system.ui.lib.application import gui_app


@dataclass
class Gradient:
  start: tuple[float, float]
  end: tuple[float, float]
  colors: list[rl.Color]
  stops: list[float]

  def __post_init__(self):
    if not len(self.stops):
      self.stops = [i / max(1, len(self.colors) - 1) for i in range(len(self.colors))]


def _rgba(color):
  # pyray constants are tuples, while rl.Color constructs a CFFI struct.
  return color if isinstance(color, tuple) else (color.r, color.g, color.b, color.a)


def _pack(color: rl.Color) -> int:
  r, g, b, a = _rgba(color)
  return r | g << 8 | b << 16 | a << 24


@functools.lru_cache(maxsize=16)
def _ramp(colors: tuple[tuple[int, int, int, int], ...], stops: tuple[float, ...]) -> np.ndarray:
  """the gradient's colors at 256 steps of t"""
  t = np.linspace(0.0, 1.0, 256)
  channels = np.array(colors, dtype=np.float32)
  ramp = np.empty((256, 4), dtype=np.uint8)
  for i in range(4):
    ramp[:, i] = np.rint(np.interp(t, stops, channels[:, i]))
  return ramp.view(np.uint32).ravel()


def _gradient_ramp(gradient: Gradient, origin_rect: rl.Rectangle) -> tuple[np.ndarray, float, float, float]:
  """the gradient for cpu.polygon: its ramp of colors, and t's coefficients in x and y.
  t measures y from the bottom of the screen, as in the original UI gradients"""
  start_x = origin_rect.x + gradient.start[0] * origin_rect.width
  start_y = origin_rect.y + gradient.start[1] * origin_rect.height
  end_x = origin_rect.x + gradient.end[0] * origin_rect.width
  end_y = origin_rect.y + gradient.end[1] * origin_rect.height
  dx = start_x - end_x
  dy = start_y - end_y
  length2 = max(dx * dx + dy * dy, 1e-6)

  # t = ((x, height - y) - end) . (dx, dy) / length2
  tx = dx / length2
  ty = -dy / length2
  t0 = (-end_x * dx + (gui_app.height - end_y) * dy) / length2

  stops = tuple(min(max(float(s), 0.0), 1.0) for s in gradient.stops[:len(gradient.colors)])
  colors = tuple(_rgba(c) for c in gradient.colors[:len(stops)])
  return _ramp(colors, stops), tx, ty, t0


def draw_polygon(origin_rect: rl.Rectangle, points: np.ndarray,
                 color: Optional[rl.Color] = None, gradient: Gradient | None = None):  # noqa: UP045  # rl.Color is a function, so `rl.Color | None` fails
  """Fill a polygon with a color or a gradient, by the nonzero winding rule"""
  assert (color is not None) != (gradient is not None), "Either color or gradient must be provided"
  if len(points) < 3:
    return

  pts = np.ascontiguousarray(points, dtype=np.float32)
  if gradient is not None:
    colors, tx, ty, t0 = _gradient_ramp(gradient, origin_rect)
  else:
    colors, tx, ty, t0 = np.array([_pack(color)], np.uint32), 0., 0., 0.
  if gui_app.direct_viewport is None:
    cpu.polygon(pts, colors, tx, ty, t0)
    return

  with gui_app.direct_viewport.pixels() as (sx, sy, x, y):
    mapped = np.empty_like(pts)
    mapped[:, 0] = pts[:, 0] * sx + x
    mapped[:, 1] = pts[:, 1] * sy + y
    # Evaluate the logical gradient at the inverse-mapped screen point.
    tx, ty = tx / sx, ty / sy
    cpu.polygon(mapped, colors, tx, ty, t0 - tx * x - ty * y)
