"""Headless cases run with big_screen_e2e.py --host.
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
