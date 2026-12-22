#!/usr/bin/env python3
import os
import time

from openpilot.system.ui.lib import backend


def main():
  backend.launch(_run)


def _run():
  from openpilot.cereal import messaging
  from openpilot.common.hardware import COMMA_HARDWARE
  from openpilot.common.realtime import drop_realtime, set_core_affinity
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.selfdrive.ui.mici.layouts.main import MiciMainLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.tesla.ui.offroad import install_defaults_later
  from openpilot.tesla.ui.screen import BigScreenHost, is_big_screen

  cores = {6}
  if COMMA_HARDWARE:
    drop_realtime()
    try:
      set_core_affinity(list(cores))
    except OSError:
      pass  # Power save can offline cpu6. Retry on wake.

  override = os.getenv("XPILOT_GPU_FPS", "")
  gui_app.init_window("UI", host=BigScreenHost if is_big_screen() else None)
  MiciMainLayout()
  install_defaults_later(ui_state.is_offroad, ui_state.params)

  pm = messaging.PubMaster(['uiDebug'])
  for should_render, frame_time, cpu_time in gui_app.render():
    extra_start = time.monotonic()
    ui_state.update()
    if backend.gpu:
      gui_app.set_gpu_fps(ui_state.started, backend.gpu_fps(ui_state.started, ui_state.chestnut_active, override))

    if should_render:
      # reaffine after power save offlines our core
      if COMMA_HARDWARE and os.sched_getaffinity(0) != cores:
        try:
          set_core_affinity(list(cores))
        except OSError:
          pass

      extra_cpu = time.monotonic() - extra_start
      msg = messaging.new_message('uiDebug')
      msg.uiDebug.cpuTimeMillis = (cpu_time + extra_cpu) * 1000
      msg.uiDebug.frameTimeMillis = frame_time * 1000
      pm.send('uiDebug', msg)


if __name__ == "__main__":
  main()
