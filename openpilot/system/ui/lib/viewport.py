"""Map the logical mici canvas onto a region of the CPU screen, on the UI thread."""
import math
from contextlib import contextmanager

import pyray as rl


class DirectViewport:
  def __init__(self, dst, width, height):
    self.x, self.y = round(dst.x), round(dst.y)
    self.w, self.h = round(dst.width), round(dst.height)
    self.sx, self.sy = self.w / width, self.h / height
    self.clips = [(self.x, self.y, self.w, self.h)]

  def _begin(self, x, y, w, h):
    # The main scroller and its road widget both set scissors. Intersect
    # instead of letting the inner end disable the outer screen clip.
    l, t, cw, ch = self.clips[-1]
    left = max(l, self.x + math.floor(x * self.sx))
    top = max(t, self.y + math.floor(y * self.sy))
    right = min(l + cw, self.x + math.ceil((x + w) * self.sx))
    bottom = min(t + ch, self.y + math.ceil((y + h) * self.sy))
    self.clips.append((left, top, max(0, right - left), max(0, bottom - top)))
    rl._orig_begin_scissor_mode(*self.clips[-1])

  def _end(self):
    self.clips.pop()
    rl._orig_begin_scissor_mode(*self.clips[-1])

  @contextmanager
  def drawing(self):
    # Only standard raylib primitives use the orthographic projection.
    # rcpu reads MODELVIEW, which stays at identity for the driving view.
    begin, end = rl.begin_scissor_mode, rl.end_scissor_mode
    rl._orig_begin_scissor_mode(*self.clips[0])
    rl.rl_matrix_mode(rl.RL_PROJECTION)
    rl.rl_push_matrix()
    rl.rl_load_identity()
    rl.rl_ortho(-self.x / self.sx, (rl.get_screen_width() - self.x) / self.sx,
                (rl.get_screen_height() - self.y) / self.sy, -self.y / self.sy, -1, 1)
    rl.rl_matrix_mode(rl.RL_MODELVIEW)
    rl.begin_scissor_mode, rl.end_scissor_mode = self._begin, self._end
    try:
      yield
    finally:
      rl.begin_scissor_mode, rl.end_scissor_mode = begin, end
      end()
      rl.rl_matrix_mode(rl.RL_PROJECTION)
      rl.rl_pop_matrix()
      rl.rl_matrix_mode(rl.RL_MODELVIEW)

  @contextmanager
  def pixels(self):
    # A moved HUD (draw_in) or zooming scroller may have its own local
    # transform. Fold that into the pixel mapping before targeting rcpu.
    m = rl.rl_get_matrix_modelview()
    if (m.m0, m.m5, m.m12, m.m13) == (1, 1, 0, 0):
      yield self.sx, self.sy, self.x, self.y
      return
    rl.rl_push_matrix()
    rl.rl_load_identity()
    try:
      yield self.sx * m.m0, self.sy * m.m5, self.x + self.sx * m.m12, self.y + self.sy * m.m13
    finally:
      rl.rl_pop_matrix()
