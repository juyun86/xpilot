#!/usr/bin/env python3
import os
import time
import numpy as np

import openpilot.cereal.messaging as messaging
from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
from openpilot.selfdrive.controls.lib.long_owner import sp_longitudinal
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, LongitudinalPlanSource
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N, get_accel_from_plan, should_stop
from openpilot.selfdrive.car.cruise import V_CRUISE_MAX, V_CRUISE_UNSET
from openpilot.common.swaglog import cloudlog

from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP, StopHold
from openpilot.tesla import plugins

J_CRUISE_VALS = [1.6, 1.2, 0.8, 0.6]
J_CRUISE_BP = [0., 10.0, 25., 40.]
A_CRUISE_MIN = -0.5
A_FORCE_DECEL_MIN = -1.2
CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]


def get_cruise_accel(v_cruise, v_ego, a_cruise_prev, a_target_prev, dt, a_min=A_CRUISE_MIN):
  target_accel = np.clip(v_cruise - v_ego, a_min, ACCEL_MAX)
  j_cruise = np.interp(v_ego, J_CRUISE_BP, J_CRUISE_VALS)
  target_accel = float(np.clip(target_accel, min(a_cruise_prev, a_target_prev) - j_cruise * dt, a_cruise_prev + j_cruise * dt))

  return target_accel


def uss_reader():
  # Discover once per drive. No subscription or polling without an active provider.
  try:
    if any(p.NAME == 'park_uss' for p in plugins.PLUGINS):
      from openpilot.common.params import Params
      if any(p.NAME == 'park_uss' for p in plugins.active(Params())):
        return plugins.PluginMsgs()
  except (AttributeError, ImportError, OSError, RuntimeError, ValueError, TypeError):
    pass
  return None


def valid_row(row):
  return isinstance(row, list) and len(row) == 6 and all(type(x) is int and 1 <= x <= 500 for x in row)


def uss_hold(msgs, speed):
  if msgs is None or speed >= 25 / 3.6:
    return False
  try:
    data = msgs.latest("uss.state", "park_uss")
  except (ValueError, TypeError, OSError, RuntimeError):
    return False
  if not isinstance(data, dict):
    return False
  p, raw, reverse, flags = (data.get(k) for k in ("front", "raw", "reversed", "flags"))
  stamp, receipt = data.get("front_ns"), data.get("front_rx")
  if not (valid_row(p) and valid_row(raw) and type(reverse) is bool and p == (raw[::-1] if reverse else raw)
          and type(stamp) is int and type(receipt) is int and 0 <= time.monotonic_ns() - receipt <= 150_000_000):
    return False
  if "REPLAY" not in os.environ and hasattr(time, "CLOCK_BOOTTIME"):
    if not 0 <= time.clock_gettime_ns(time.CLOCK_BOOTTIME) - stamp <= 150_000_000:
      return False
  allowed = {
    "center": (p[2] <= 80 and min(p[1], p[3]) <= 150) or (p[3] <= 80 and min(p[2], p[4]) <= 150),
    "launch": max(p[2], p[3]) <= 100,
    "corner_left": p[0] <= 60 and p[1] <= 150, "corner_right": p[5] <= 60 and p[4] <= 150,
    "left": p[0] <= 80 and p[1] <= 150, "right": p[5] <= 80 and p[4] <= 150,
  }
  if isinstance(flags, list) and all(isinstance(k, str) and allowed.get(k) for k in flags):
    return bool(flags or min(p[1:5]) <= 120)
  return False


class LongitudinalPlanner(LongitudinalPlannerSP):
  def __init__(self, CP, CP_SP, init_v=0.0, init_a=0.0, dt=DT_MDL):
    self.CP = CP
    self.mpc = LongitudinalMpc(dt=dt)
    LongitudinalPlannerSP.__init__(self, self.CP, CP_SP, self.mpc)
    self.stop_hold = StopHold()
    self.uss_msgs = uss_reader()
    self.owner_sp_prev = None
    self.fcw = False
    self.dt = dt
    # plannerd may wrap accel_boost. Reset only our own filters, even while a plugin is active.
    self.sp_accel_boost = AccelBoost(dt)
    self.accel_boost = self.sp_accel_boost

    self.v_desired_filter = FirstOrderFilter(init_v, 2.0, self.dt)
    self.a_cruise = init_a
    self.output_a_target = init_a
    self.output_should_stop = False

    self.v_desired_trajectory = np.zeros(CONTROL_N)
    self.a_desired_trajectory = np.zeros(CONTROL_N)
    self.j_desired_trajectory = np.zeros(CONTROL_N)

  def update(self, sm):
    LongitudinalPlannerSP.update(self, sm)

    v_ego = sm['carState'].vEgo
    v_cruise_kph = min(sm['carState'].vCruise, V_CRUISE_MAX)
    v_cruise = v_cruise_kph * CV.KPH_TO_MS
    a_cruise_min = A_CRUISE_MIN
    if sm['controlsState'].forceDecel:
      a_cruise_min = A_FORCE_DECEL_MIN
      v_cruise = 0.0

    owner_sp = sp_longitudinal(self.CP, sm['carControlSP'])
    g8 = self.CP.brand == 'tesla' and sm['carControlSP'].longOwnerAvailable
    takeover = g8 and owner_sp and self.owner_sp_prev is False
    self.owner_sp_prev = owner_sp
    long_control_off = sm['controlsState'].longControlState == LongCtrlState.off

    # Reset current state when not engaged, or user is controlling the speed
    reset_state = long_control_off if owner_sp else not sm['selfdriveState'].enabled
    # PCM cruise speed may be updated a few cycles later, check if initialized
    v_cruise_initialized = sm['carState'].vCruise != V_CRUISE_UNSET
    reset_state = reset_state or not v_cruise_initialized or (g8 and not owner_sp) or takeover

    if reset_state:
      self.v_desired_filter.x = v_ego
      self.output_a_target = np.clip(sm['carState'].aEgo, ACCEL_MIN, ACCEL_MAX)
      self.a_cruise = self.output_a_target
      self.sp_accel_boost.reset()

    if takeover:
      self.mpc.reset()
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
      self.mpc.a_prev[:] = sm['carState'].aEgo
      for i in range(len(self.mpc.a_solution)):
        self.mpc.solver.set(i, 'x', self.mpc.x0)

    # Prevent divergence, smooth in current v_ego
    self.v_desired_filter.x = max(0.0, self.v_desired_filter.update(v_ego))

    # No change cost when user is controlling the speed, or when standstill
    prev_accel_constraint = not (reset_state or sm['carState'].standstill)

    # Get new v_cruise and a_target from Smart Cruise Control and Speed Limit Assist
    prev_output_a_target = self.output_a_target
    v_cruise, self.output_a_target = LongitudinalPlannerSP.update_targets(self, sm, self.v_desired_filter.x, self.output_a_target, v_cruise)

    self.mpc.set_weights(prev_accel_constraint, personality=sm['selfdriveState'].personality)
    if owner_sp and not takeover:
      self.mpc.set_cur_state(self.v_desired_filter.x, self.output_a_target)
    else:
      self.mpc.set_cur_state(v_ego, sm['carState'].aEgo)
    rs = sm['radarState']
    rs_md = rs.mdMonoTime
    md_aligned = rs_md > 0 and 0 <= sm.logMonoTime['modelV2'] - rs_md <= 150_000_000
    action = sm['modelV2'].action
    protect = (self.output_should_stop or action.shouldStop or min(prev_output_a_target, self.output_a_target, action.desiredAcceleration) <= -1.2
               or (rs.leadOne.present and rs.leadOne.aLeadK <= -1.3)
               or (self.uss_msgs is not None and uss_hold(self.uss_msgs, min(v_ego, self.v_desired_filter.x))))
    self.mpc.update(sm['modelV2'] if owner_sp and not takeover else None, rs, personality=sm['selfdriveState'].personality,
                    pessimistic_only=protect, md_aligned=md_aligned)

    self.v_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.v_solution)
    self.a_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC, self.mpc.a_solution)
    self.j_desired_trajectory = np.interp(CONTROL_N_T_IDX, T_IDXS_MPC[:-1], self.mpc.j_solution)

    # TODO counter is only needed because radar is glitchy, remove once radar is gone
    self.fcw = self.mpc.crash_cnt > 2 and not sm['carState'].standstill
    if self.fcw:
      cloudlog.info("FCW triggered")

    # Save starting point for next iteration
    a_prev = self.output_a_target

    action_t =  self.CP.longitudinalActuatorDelay + DT_MDL
    output_a_target_mpc = get_accel_from_plan(self.v_desired_trajectory, self.a_desired_trajectory, CONTROL_N_T_IDX,
                                              action_t=action_t)
    output_should_stop_mpc = should_stop(v_ego, output_a_target_mpc)
    output_a_target_e2e = sm['modelV2'].action.desiredAcceleration
    output_should_stop_e2e = sm['modelV2'].action.shouldStop

    self.a_cruise = get_cruise_accel(v_cruise, self.v_desired_filter.x, self.a_cruise, prev_output_a_target, self.dt, a_cruise_min)
    cruise_should_stop = should_stop(v_ego, self.a_cruise)

    self.sp_accel_boost.curve_enabled = owner_sp and not takeover and not self.scc.vision.is_active
    output_a_target_e2e = self.accel_boost.update(sm, output_a_target_e2e, output_a_target_mpc, self.a_cruise)
    # The wrapper always advances the SP fallback. Apply its curve offset exactly once.
    if self.sp_accel_boost.curve_enabled:
      output_a_target_e2e += self.sp_accel_boost.curve_speed.accel_offset
    plugins.set_long_inputs(self, sm, output_a_target_e2e, output_a_target_mpc, v_cruise,
                            reset_state or not owner_sp or self.mpc.last_solve_failed)

    candidates = [(output_a_target_mpc, self.mpc.source, output_should_stop_mpc),
                  (self.a_cruise, LongitudinalPlanSource.cruise, cruise_should_stop),
                  (output_a_target_e2e, LongitudinalPlanSource.e2e, output_should_stop_e2e)]

    output_a_target, self.mpc.source, _ = min(candidates, key=lambda c: c[0])
    self.output_should_stop = self.stop_hold.update(any(stop for _, _, stop in candidates))
    self.output_a_target = np.clip(output_a_target, ACCEL_MIN, ACCEL_MAX)
    plugins.apply_long_planner(self.plugin_long_planner, self, sm)  # xpilot role:long.planner may replace the plan

    self.v_desired_filter.x = self.v_desired_filter.x + self.dt * (self.output_a_target + a_prev) / 2.0

  def publish(self, sm, pm):
    plan_send = messaging.new_message('longitudinalPlan')

    plan_send.valid = sm.all_checks()

    longitudinalPlan = plan_send.longitudinalPlan
    longitudinalPlan.modelMonoTime = sm.logMonoTime['modelV2']
    longitudinalPlan.processingDelay = (plan_send.logMonoTime - sm.logMonoTime['modelV2']) / 1e9
    longitudinalPlan.solverExecutionTime = self.mpc.solve_time

    longitudinalPlan.speeds = self.v_desired_trajectory.tolist()
    longitudinalPlan.accels = self.a_desired_trajectory.tolist()
    longitudinalPlan.jerks = self.j_desired_trajectory.tolist()

    longitudinalPlan.hasLead = sm['radarState'].leadOne.present or sm['radarState'].leadTwo.present
    longitudinalPlan.longitudinalPlanSource = self.mpc.source
    longitudinalPlan.fcw = self.fcw

    longitudinalPlan.aTarget = float(self.output_a_target)
    longitudinalPlan.accelBoost = float(self.accel_boost.total_boost)
    longitudinalPlan.shouldStop = bool(self.output_should_stop)
    longitudinalPlan.allowBrake = True

    pm.send('longitudinalPlan', plan_send)

    self.publish_longitudinal_plan_sp(sm, pm)
