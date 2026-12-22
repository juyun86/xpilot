"""Headless cases run with big_screen_e2e.py --host.
- Direct mode still reads back the view, tiles miss the fast path or rcpu rejects a non-identity target.
- Nested scissoring leaks, a moved HUD loses its transform, camera channels flip or alerts disappear.
- Radar-only frames reproject lanes or stale lanes survive re-engagement.
- Hidden leads continually rebuild filters or reuse old state on return.
- Scalar gradient math changes quantized channels at hue or alpha boundaries.
- Invisible draws still submit geometry, or skip filters, highlights and turn intent.
"""
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np


def check_onroad(state, sm_type, hud_type):
  import pyray as rl
  from openpilot.cereal import log
  from openpilot.selfdrive.ui.mici.onroad import torque_bar, driver_state, long_indicator
  from openpilot.selfdrive.ui.ui_state import UIStatus

  rect = rl.Rectangle(0, 0, 476, 240)
  sm = sm_type(state.sm)
  sm.recv_frame = dict(sm.recv_frame, selfdriveState=1, modelV2=1, extrinsicsCalibration=1)
  sm.alive = dict(sm.alive, longitudinalPlan=True)
  sm.valid = dict(sm.valid, radarState=True)
  sm.updated = {'carParams': False, 'modelV2': True, 'radarState': False, 'extrinsicsCalibration': False, 'modelDataV2SP': False}
  sm.update(selfdriveState=NS(enabled=True, alertSize=log.SelfdriveState.AlertSize.none, personality=NS(raw=1)),
            longitudinalPlan=NS(hasLead=True, longitudinalPlanSource=log.LongitudinalPlan.LongitudinalPlanSource.e2e),
            extrinsicsCalibration=NS(height=[1.2]), radarState=NS(leadOne=NS(present=True, dRel=15)))
  with patch.dict(vars(state), sm=sm, active_bundle=False, has_longitudinal_control=True, status=UIStatus.DISENGAGED):
    with patch.object(rl, 'draw_texture_ex') as texture, patch.object(rl, 'draw_texture_pro') as rotated, \
         patch.object(rl, 'draw_circle') as circle, patch.object(torque_bar, 'draw_polygon') as polygon:
      torque = torque_bar.TorqueBar()
      torque._torque_line_alpha_filter.x = .001
      torque.render(rect)
      assert 0 < torque._torque_line_alpha_filter.x < .001 and torque._torque_filter.x != 0
      polygon.assert_not_called()
      circle.assert_not_called()
      driver = driver_state.DriverStateRenderer(lines=True)
      driver._is_active = driver._awareness_unfull = driver._face_detected = True
      with patch.object(rl, 'draw_line_ex') as lines:
        driver._render(rect)
        assert driver._color_fade_filter.x < 1 and driver._head_angles[180].x > 0 and lines.called
      indicator = long_indicator.LongIndicator()
      indicator._personality = 0
      with patch.object(rl, 'get_time', return_value=12.0):
        indicator._render(rect)
      assert indicator._personality_changed_time == 12 and indicator._distance_filters[1][1].x > 0
      assert indicator._lead_car_filters[1].x > 0
      hud = hud_type()
      hud._wheel_alpha_filter.x = .5
      hud._turn_intent.render = Mock()
      hud._draw_steering_wheel(rect)
      assert hud._wheel_y_filter.x > 0 and 0 < hud._wheel_alpha_filter.x < .5
      hud._turn_intent.render.assert_called_once()
      texture.assert_not_called()
      rotated.assert_not_called()
      hud._show_wheel_critical = True
      hud._draw_steering_wheel(rect)
      assert texture.called and rotated.called

    stubs = {'openpilot.selfdrive.controls.radard': NS(RADAR_TO_CAMERA=1.5),
             'openpilot.selfdrive.locationd.calibrationd': NS(HEIGHT_INIT=[1.2]),
             'openpilot.selfdrive.ui.sunnypilot.onroad.blendful': NS(BlendfulRenderer=Mock)}
    with patch.dict(sys.modules, stubs), patch.object(UIStatus, 'OVERRIDE', 4, create=True):
      from openpilot.selfdrive.ui.mici.onroad.model_renderer import ModelRenderer
      renderer = ModelRenderer()
    state.status = UIStatus.ENGAGED
    line = NS(x=[0, 20, 40, 60], y=[0]*4, z=[0]*4)
    sm['modelV2'] = NS(position=line, laneLines=[line]*4, roadEdges=[line]*2, laneLineProbs=[1]*4, roadEdgeStds=[0]*2, acceleration=line)
    project = renderer._map_line_to_polygon = Mock(return_value=np.empty((0, 2), np.float32))
    renderer._update_leads = renderer._draw_lead_indicator = Mock()
    renderer._longitudinal_control = True
    renderer.set_rect(rect)
    accel = np.array([-3, 0, -0.5, 0, 0, 0, 0.5, 0, 3, 1], dtype=np.float32)
    renderer._acceleration_x = accel
    pts = np.zeros((20, 2), dtype=np.float32)
    pts[:10, 1] = [240, 230, 200, 180, 150, 140, 100, 80, 60, 0]
    renderer._path.projected_points = pts
    renderer._update_path_gradient()
    for i, actual in zip((0, 2, 4, 6, 8, 9), renderer._path_gradient.colors, strict=True):
      hue = np.clip(60 + accel[i] * 35, 0, 120)
      sat = min(abs(accel[i] * 1.5), 1)
      alpha = np.interp(1 - pts[i, 1] / rect.height, [.375, .75], [1, .35])
      expected = renderer._hsla_to_color(hue / 360., sat, np.interp(sat, [0, 1], [.95, .70]), alpha)
      assert (actual.r, actual.g, actual.b, actual.a) == (expected.r, expected.g, expected.b, expected.a)
    renderer._render(rect)
    assert project.call_count == 7
    old = renderer._lead_vehicles
    sm.updated.update(modelV2=False, radarState=True)
    sm['radarState'].leadOne.dRel = 30
    project.reset_mock()
    renderer._render(rect)
    assert project.call_count == 1 and project.call_args.args[3] == 2
    sm.valid['radarState'] = False
    renderer._render(rect)
    reset = renderer._lead_vehicles
    assert reset is not old
    renderer._render(rect)
    assert renderer._lead_vehicles is reset
    for change in ('calibration', 'transform', 'engage'):
      sm.updated.update(extrinsicsCalibration=change == 'calibration')
      if change == 'transform':
        renderer.set_transform(np.eye(3))
      elif change == 'engage':
        state.status = UIStatus.DISENGAGED
        renderer._render(rect)
        state.status = UIStatus.ENGAGED
      project.reset_mock()
      renderer._render(rect)
      assert project.call_count == 7, change
  return ModelRenderer


def check_viewport(state, sm_type, camera, model_type, hud_type):
  """Exercise the production frame generator on the real screen, with fixed projected lane geometry."""
  import pyray as rl
  from openpilot.system.ui.lib import application, cpu
  from openpilot.system.ui.lib.polygon import draw_polygon, Gradient
  from openpilot.tesla.ui import offroad, plugin_ui, screen, tiles

  app = application.gui_app
  direct = application.DIRECT_VIEWPORT
  scale = application.HOST_TEXTURE_SCALE
  size = tuple(int(n * scale) for n in tiles.MICI)
  host = screen.BigScreenHost()
  sm = sm_type(state.sm)
  sm.recv_frame = dict(sm.recv_frame, extrinsicsCalibration=1, modelV2=1)
  sm.updated = dict.fromkeys(('carParams', 'modelV2', 'radarState', 'extrinsicsCalibration'), False)
  sm.valid = dict(sm.valid, radarState=False)
  sm.update(extrinsicsCalibration=NS(height=[1.2]), modelV2=NS())
  # Full-size synthetic road frame, padded stride and UV offset. The
  # vertical crop exercises camera scissoring, not just HUD clipping.
  width, height, stride, offset = 1928, 1208, 2048, 1216 * 2048
  data = np.zeros((1216 + height // 2, stride), np.uint8)
  for i, (y, u, v) in enumerate(((81, 90, 240), (145, 54, 34), (41, 240, 110))):
    l, r = 2 * (width * i // 6), 2 * (width * (i + 1) // 6)
    data[:height, l:r] = y
    data[1216:, l:r:2], data[1216:, l+1:r:2] = u, v
  data[800:height, :width] += 52  # lighter lower corners detect a vertical flip
  frame = NS(width=width, height=height, stride=stride, uv_offset=offset, data=data)
  crop = np.diag([1., 1.4, 1.])
  hits = {'tiles': 0, 'view': 0, 'readbacks': 0}
  original_blit, original_read, original_target = cpu.blit_pixels, cpu.texture_pixels, cpu._target
  original_end = rl.end_drawing
  frames = 0
  stop = 120
  captured = []

  def read(target):
    if target is app._render_texture:
      hits['readbacks'] += 1
    return original_read(target)

  def blit(data, dest):
    hit = original_blit(data, dest)
    assert hit
    hits['view' if dest.width == tiles.VIEW[2] else 'tiles'] += 1
    return True

  def target():
    if direct and host.driving:
      m = rl.rl_get_matrix_modelview()
      assert (m.m0, m.m5, m.m12, m.m13) == (1, 1, 0, 0)
      assert not cpu._lib.rlGetActiveFramebuffer()
    original_target()

  corners = (rl.RED, rl.GREEN, rl.BLUE, rl.WHITE)

  def marks(w, h):
    for i, color in enumerate(corners):
      rl.draw_rectangle(w-8 if i & 1 else -8, h-8 if i & 2 else -8, 16, 16, color)

  def draw(rect):
    rl.begin_scissor_mode(0, 0, 536, 240)
    camera.render(rect)
    if direct and frames in (0, 59, 119):
      x, y, w, h = host._view
      img = cpu.screen()[::-1]
      for col, channel in ((x+3, 0), (x+w-4, 2)):
        assert img[y+3, col, :3].argmax() == img[y+h-4, col, :3].argmax() == channel
        assert img[y+h-4, col, 1] > img[y+3, col, 1] + 20
        assert img[y-2, col, :3].tolist() == img[y+h+2, col, :3].tolist() == [0]*3
    model.render(rect)
    hud.render(rect)
    rl.begin_scissor_mode(195, 150, 140, 18)
    box = rl.Rectangle(0, 0, 100, 20)
    pts = np.array([[0, 0], [100, 0], [100, 20], [0, 20]])
    gradient = Gradient((1, 0), (0, 0), [rl.RED, rl.BLUE], [])
    plugin_ui.draw_in(box, rl.Rectangle(190, 150, 150, 30), lambda: draw_polygon(box, pts, gradient=gradient))
    rl.end_scissor_mode()
    rl.end_scissor_mode()
    marks(536, 240)  # overdraw must still be clipped after both inner scissors end

  def end():
    nonlocal frames
    frames += 1
    if frames in (1, 60, 120):
      img = cpu.screen()[::-1]
      x, y, w, h = host._view
      def sample(u, v):
        return img[y + round(v*h/240), x + round(u*w/536), :3]
      for i, color in enumerate(corners):
        assert sample(532 if i & 1 else 4, 236 if i & 2 else 4).tolist() == list(color[:3])
      assert img[y-2, x+4, :3].tolist() == [0]*3
      assert [int(sample(u, 120).argmax()) for u in (150, 268, 385)] == [0, 1, 2]
      assert sample(18, 32).tolist() == [0, 100, 210], sample(18, 32)  # plugin HUD
      assert sample(206, 158)[0] > 180 and sample(320, 158)[2] > 180
      assert sample(320, 175)[2] < 120, sample(320, 175)
      ax, ay, aw, ah = tiles.alert_band(host._view)
      assert img[ay+ah//2, ax+aw//2, :3].tolist() == list(rl.PINK[:3])
      assert img[5, -5, :3].tolist() == list(rl.GREEN[:3])
      tx, ty, tw, th = tiles.tile_rect(host._placed['0'])
      for i, color in enumerate(corners):
        assert img[ty+(th-4 if i & 2 else 4), tx+(tw-4 if i & 1 else 4), :3].tolist() == list(color[:3])
    elif frames == 121:
      # Screen readback for recording precedes the optional burn-in visualization.
      x, y, w, h = host._view
      rgba = np.frombuffer(captured[0], np.uint8).reshape(1080, 2160, 4)[::-1]
      assert rgba[y+8, x+8].tolist() == list(rl.RED)
      nx, ny, nw, nh = tiles.nav_column(host._view)
      assert rgba[ny+nh//2, nx+nw//2].tolist() == list(rl.ORANGE)
      ax, ay, aw, ah = tiles.alert_band(host._view)
      assert rgba[ay+ah//2, ax+aw//2].tolist() == list(rl.PINK)
      assert cpu.screen()[::-1][y+8, x+8].tolist() == application.BURN_IN_COLORS[rl.RED[2]].tolist()
    elif frames == 122:
      assert host._mode == 'native' and host._view is None
    elif frames == 123:
      assert host._mode == 'mici' and host._view == offroad.FALLBACK_VIEW
      x, y, w, h = host._view
      assert cpu.screen()[::-1][y+h//2, x+w//2].tolist() == list(rl.GOLD)
      assert host.to_logical(x+w//2, y+h//2) == (268, 120)
    original_end()

  host._entries['0'].tile.draw = lambda rect, *_: marks(int(rect.width), int(rect.height))
  host.onroad_panels = (NS(render=lambda rect: rl.draw_rectangle_rec(rect, rl.PINK)), None, False)
  with patch.dict(vars(state), started=True, engaged=True, status=1, active_bundle=False, sm=sm, rainbow_path=False), \
       patch.dict(vars(app), _width=536, _height=240, _scale=scale, _scaled_width=size[0], _scaled_height=size[1],
                  _host=host, _nav_stack=[NS(render=draw)], _show_mouse_coords=False), \
       patch.object(camera.client, 'recv', lambda **kw: frame), patch.object(camera, '_calc_frame_matrix', lambda rect: crop), \
       patch.object(cpu, 'blit_pixels', blit), patch.object(cpu, 'texture_pixels', read), patch.object(cpu, '_target', target), \
       patch.object(rl, 'end_drawing', end), patch.object(rl, 'window_should_close', lambda: frames >= stop):
    model, hud = model_type(), hud_type()
    model._transform_dirty = model._lines_stale = False
    model._lane_line_probs[:] = 1
    for i, line in enumerate(model._lane_lines):
      x = 90 + i * 100
      line.projected_points = np.array([[x, 230], [x+5, 230], [230+i*15, 90], [228+i*15, 90]], np.float32)
    model._path.projected_points = np.array([[205, 240], [325, 240], [272, 140], [255, 140]], np.float32)
    app._render_texture = None
    gen = app.render()
    try:
      if application.profile:
        application.profile.reset()
        application.profile.interval = float('inf')  # return one aggregate even on slow hosts
      for rendered, *_ in gen:
        assert rendered
      assert frames == 120 and hits['tiles'] == 8 * frames, hits
      assert hits['view'] == hits['readbacks'] == (0 if direct else frames), hits
      assert (app._render_texture is None) == direct
      means = application.profile.means() if application.profile else None
      result = dict(id=40, frames=frames, mode='direct' if direct else f'{scale}x', ms=means, **hits)
      if means:
        assert application.profile.frames == frames and min(means.values()) >= 0
        assert (means['readback_blit'] == 0) == direct
      stop = 121
      host._view_position = (0, 1)
      host.onroad_panels = (host.onroad_panels[0], NS(render=lambda r: rl.draw_rectangle_rec(r, rl.ORANGE)), True)
      with patch.object(application, 'RECORD', True), patch.object(application, 'BURN_IN_MODE', True), \
           patch.object(app, '_ffmpeg_queue', NS(put=captured.append)):
        assert len(list(app.render())) == 1 and len(captured) == 1
      state.started = state.engaged = False
      host.bind_settings(app._nav_stack[0], None)
      stop = 122
      assert len(list(app.render())) == 1
      app._nav_stack = [NS(render=lambda r: rl.draw_rectangle_rec(r, rl.GOLD))]
      stop = 123
      assert len(list(app.render())) == 1
      return result
    finally:
      if application.profile:
        del application.profile.interval
      gen.close()
      host.close()
      if app._render_texture is not None:
        rl.unload_render_texture(app._render_texture)
