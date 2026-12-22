"""Optional UI-thread wall times. total includes state update and end_drawing pacing."""
import os
import time
from functools import wraps

from openpilot.common.swaglog import cloudlog


class StageTimes:
  interval = 5

  def __init__(self):
    self.mode = None
    self.reset()
    self.begin()

  def reset(self):
    self.start = time.perf_counter()
    self.frames = 0
    self.times = dict.fromkeys(('clear', 'nv12', 'model', 'hud', 'readback_blit', 'tiles', 'end_drawing', 'total'), 0.0)

  def begin(self):
    self.current = dict.fromkeys(self.times, 0.0)

  def add(self, stage, start):
    self.current[stage] += time.perf_counter() - start

  def means(self):
    # hud is all remaining widget work, including the scroller and icons.
    ms = {k: v * 1000 / self.frames for k, v in self.times.items()}
    ms['hud'] -= ms['nv12'] + ms['model']
    return ms

  def finish(self, mode, start, end_start):
    now = time.perf_counter()
    if mode != self.mode:
      self.reset()
      self.mode = mode
    for name, elapsed in self.current.items():
      self.times[name] += elapsed
    self.times['end_drawing'] += now - end_start
    self.times['total'] += now - start
    self.frames += 1
    if now - self.start >= self.interval:
      values = ' '.join(f'{k}={v:.3f}' for k, v in self.means().items())
      cloudlog.info(f'UI stages {mode} n={self.frames} ms {values}')
      self.reset()


profile = StageTimes() if os.getenv('UI_PROFILE_STAGES') == '1' else None


def measured(stage):
  def decorate(draw):
    if profile is None:
      return draw

    @wraps(draw)
    def timed(*args, **kwargs):
      start = time.perf_counter()
      result = draw(*args, **kwargs)
      profile.add(stage, start)
      return result
    return timed
  return decorate
