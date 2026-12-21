import math

import numpy as np
from openpilot.cereal import log
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.curve_speed import CurveSpeed

PLAN_GATE = [-0.5, 1.0]  # m/s the plan runs ahead of holding the current speed: no boost at 0.5 behind, full boost at 1 ahead


def get_accel_boost(personality=log.LongitudinalPersonality.standard):
  # extra accel on top of the model's in m/s^2, and the extra fraction of the model's accel when speeding up
  if personality == log.LongitudinalPersonality.relaxed:
    return 0.0, 0.0
  elif personality == log.LongitudinalPersonality.standard:
    return 0.15, 0.1
  elif personality == log.LongitudinalPersonality.aggressive:
    return 0.3, 0.2
  else:
    raise NotImplementedError("Longitudinal personality not supported")


class AccelBoost:
  def __init__(self, dt=DT_MDL):
    self.curve_speed = CurveSpeed(dt)
    self.total_boost = 0.0
    self.plan_ahead_filter = FirstOrderFilter(0.0, 0.3, dt, initialized=False)  # smooths 1-3 frame blips in the plan
    self.bias_filter = FirstOrderFilter(0.0, 1.0, dt)  # the bias drops at once when the plan slows and comes back over ~1 s

  def reset(self):
    self.curve_speed.reset()
    self.total_boost = 0.0
    self.plan_ahead_filter.initialized = False
    self.bias_filter.x = 0.0

  def update(self, sm, output_a_target_e2e, output_a_target_mpc, a_cruise):
    # Keep the xpilot boost hook signature. MPC and cruise still limit the result in the planner.
    model = sm['modelV2']
    pos = model.position
    if (not len(pos.x) or len(pos.t) != len(pos.x) or len(model.velocity.x) != len(pos.x) or
        len(model.orientationRate.z) != len(pos.x) or not math.isfinite(pos.x[-1]) or
        not math.isfinite(pos.t[-1]) or pos.t[-1] <= 0 or
        not all(sm.valid[s] and sm.alive[s] and sm.freq_ok[s] for s in ('vehicleParameters', 'modelV2')) or
        not sm['vehicleParameters'].valid or not math.isfinite(sm['vehicleParameters'].roll)):
      self.reset()
      return output_a_target_e2e

    # Use the 1.0 curve prediction only to suppress boost. SP owns curve deceleration.
    curve_offset = self.curve_speed.update(model, sm['vehicleParameters'].roll)
    bias, gain = get_accel_boost(sm['selfdriveState'].personality)
    # m/s the plan's average speed over the next 10 s (distance / time) runs ahead of the current speed
    plan_ahead = pos.x[-1] / pos.t[-1] - max(sm['carState'].vEgo, 1.0)
    self.plan_ahead_filter.update(plan_ahead)
    gate = np.interp(self.plan_ahead_filter.x, PLAN_GATE, [0.0, 1.0]) if curve_offset == 0.0 else 0.0  # clear road ahead, none while slowing for a curve
    self.bias_filter.x = min(self.bias_filter.x, bias * gate)  # drop at once when a slowdown shows up in the plan
    self.bias_filter.update(bias * gate)  # come back slowly once it clears

    gas_boost = gate * gain * max(output_a_target_e2e, 0.0)  # boost gas only while the road ahead is clear, braking is left to the model
    self.total_boost = float(gas_boost + self.bias_filter.x)
    return output_a_target_e2e + self.total_boost
