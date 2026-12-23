"""Failure modes for the openpilot 1.0 backport, using synthetic inputs.
- Mixed timestamp units corrupt delay. Low-speed action curvature spikes or bypasses the standstill hold.
- Inference overwrites its input or fails to advance the recurrent state after a successful frame.
- Engagement transients, invalid calibration or yaw-only spikes trip alerts. Real sustained faults get hidden.
- Chestnut file reads block event processing, or the background reader loses the unset/failed distinction.
- Override history, missing predictions or a curve add unwanted boost. A plugin failure loses the warm fallback.
- Relaxed keeps the old time gap, or aggressive gains leak into another personality.
"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from openpilot.cereal import log
from openpilot.selfdrive.controls.lib import longitudinal_planner as lp
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import get_T_FOLLOW, get_jerk_factor
from openpilot.selfdrive.modeld import modeld
from openpilot.selfdrive.selfdrived.helpers import ExcessiveActuationCheck, ExcessiveActuationType
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.tesla import plugins

Personality = log.LongitudinalPersonality


class Messages(dict):
  def all_checks(self):
    return True


class TestCorePort(unittest.TestCase):
  def test_plan_delay(self):
    sm = Messages(radarState=NS(leadOne=NS(present=False), leadTwo=NS(present=True)))
    sm.logMonoTime = {'modelV2': 850_000_000_000}
    msg = NS(logMonoTime=850_025_000_000, longitudinalPlan=NS())
    planner = NS(mpc=NS(solve_time=0., source=0), fcw=False, output_a_target=0., output_should_stop=False,
                 accel_boost=lp.AccelBoost(), publish_longitudinal_plan_sp=Mock(),
                 v_desired_trajectory=np.zeros(17), a_desired_trajectory=np.zeros(17), j_desired_trajectory=np.zeros(17))
    with patch.object(lp.messaging, 'new_message', return_value=msg):
      lp.LongitudinalPlanner.publish(planner, sm, Mock())
    self.assertEqual(msg.longitudinalPlan.modelMonoTime, sm.logMonoTime['modelV2'])
    self.assertAlmostEqual(msg.longitudinalPlan.processingDelay, .025)
    self.assertTrue(msg.longitudinalPlan.hasLead)
    self.assertEqual(msg.longitudinalPlan.accelBoost, 0.)

  def test_low_speed_action(self):
    prev = NS(desiredCurvature=.01, desiredAcceleration=0.)
    for speed, want in ((.2, .01), (1., .16), (2.5, .16), (5., .04)):
      action = modeld.get_action_from_model({'action': np.array([[1., 0.]])}, prev, .1, .2, speed)
      self.assertAlmostEqual(action.desiredCurvature, want)

  def test_recurrent_frames(self):
    state = modeld.ModelState.__new__(modeld.ModelState)
    state.vision_input_names = ()
    state.prev_desire = np.zeros(2)
    state.npy = {k: np.zeros(2) for k in ('desire', 'traffic_convention', 'action_t')}
    state.input_device, state.input_host = Mock(), Mock()
    state.run_warp, state.warp_inputs = Mock(), {}
    state.state_pairs = {'hidden': 'next_hidden'}
    first, second = np.zeros(1), np.zeros(1)
    state.input_queues = {'hidden': first}
    state.outputs = {'next_hidden': second, 'outputs': NS(numpy=lambda: np.zeros((1, 1)))}
    state.chestnut, state.output_slices, state.parser = False, {}, Mock()
    inputs = {k: np.zeros(2) for k in ('desire_pulse', 'traffic_convention', 'action_t')}

    def infer(output_buffers, hidden, new_img):
      self.assertFalse(np.shares_memory(output_buffers['next_hidden'], hidden))
      output_buffers['next_hidden'][:] = hidden + 1

    state.run_model = infer
    for i, buf in enumerate((second, first, second), 1):
      state.run({}, {}, inputs)
      self.assertIs(state.input_queues['hidden'], buf)
      self.assertEqual(buf[0], i)
    state.run_model = Mock(side_effect=RuntimeError)
    with self.assertRaises(RuntimeError):
      state.run({}, {}, inputs)
    self.assertIs(state.input_queues['hidden'], second)

  def test_actuation(self):
    cs = NS(vEgo=20., aEgo=10., steeringPressed=False)
    pose = NS(acceleration=NS(x=10.), angular_velocity=NS(yaw=.5))
    sm = Messages(carControl=NS(longActive=True, latActive=False), controlsState=NS(curvature=0.),
              vehicleParameters=NS(valid=True, roll=0.))
    check = ExcessiveActuationCheck()
    for _ in range(125):
      self.assertIsNone(check.update(sm, cs, pose))
    self.assertEqual(check.update(sm, cs, pose), ExcessiveActuationType.LONGITUDINAL)
    sm['carControl'] = NS(longActive=False, latActive=True)
    for valid, curvature in ((True, 0.), (True, -.02), (False, .02)):
      sm['vehicleParameters'].valid, sm['controlsState'].curvature = valid, curvature
      for _ in range(150):
        self.assertIsNone(check.update(sm, cs, pose))
    sm['vehicleParameters'].valid = True
    for _ in range(125):
      self.assertIsNone(check.update(sm, cs, pose))
    self.assertEqual(check.update(sm, cs, pose), ExcessiveActuationType.LATERAL)
    cs.steeringPressed = True
    self.assertIsNone(check.update(sm, cs, pose))

  def test_chestnut_cache(self):
    driver = SelfdriveD.__new__(SelfdriveD)
    driver.params, driver.mads = Mock(), Mock()
    for active in (None, False, True):
      driver.params.get.return_value = active
      driver.params.get_bool.return_value = active is None
      with patch('time.sleep'):
        driver.params_thread(NS(is_set=Mock(side_effect=[False, True])))
      self.assertIs(driver.chestnut_active, active)
      self.assertIs(driver.chestnut_loading, active is None)
    for key in ('ChestnutLoading', 'ChestnutActive'):
      self.assertNotIn(key, SelfdriveD.update_events.__code__.co_consts)

  def test_personalities(self):
    for p, gap, jerk in ((Personality.relaxed, 1.45, 1.), (Personality.standard, 1.45, 1.), (Personality.aggressive, 1.25, .5)):
      self.assertEqual(get_T_FOLLOW(p), gap)
      self.assertEqual(get_jerk_factor(p), jerk)

  def test_boost(self):
    model = NS(position=NS(x=[0., 220.], t=[0., 10.]), orientationRate=NS(z=[0., 0.]), velocity=NS(x=[20., 20.]))
    sm = Messages(selfdriveState=NS(enabled=True, personality=Personality.standard), carState=NS(vEgo=20., gasPressed=False),
                  vehicleParameters=NS(roll=0., valid=True), modelV2=model)
    sm.valid = sm.alive = sm.freq_ok = {'vehicleParameters': True, 'modelV2': True}
    boost = lp.AccelBoost()

    def step():
      return boost.update(sm, .5, 2., 2.)

    self.assertAlmostEqual(step(), .55 + .15 / 21)
    for p, expected in ((Personality.standard, .7), (Personality.aggressive, .9), (Personality.relaxed, .5)):
      sm['selfdriveState'].personality = p
      for i in range(300):
        sm['carState'].gasPressed = i % 3 == 0
        result = step()
      self.assertAlmostEqual(result, expected, places=5)
      self.assertAlmostEqual(boost.total_boost, expected - .5, places=5)
    sm['selfdriveState'].personality = Personality.standard
    guard = plugins._GuardedAccelBoost(NS(update=Mock(side_effect=[.8, float('nan')])), boost)
    with patch.object(plugins, 'record_fault'):
      self.assertEqual(guard.update(sm, .5, 2., 2.), .8)
      self.assertAlmostEqual(guard.update(sm, .5, 2., 2.), .55 + .15 * (1 - (20 / 21)**2))
    self.assertEqual(guard.total_boost, boost.total_boost)
    model.orientationRate.z[0] = .2
    self.assertEqual(step(), .5)
    model.orientationRate.z[0] = 0.
    boost.reset()
    self.assertAlmostEqual(step(), .55 + .15 / 21)
    for times in ([], [0., 0.], [0., float('nan')]):
      model.position.t = times
      self.assertEqual(step(), .5)
    model.position.t, model.position.x = [0., 10.], [0., 190.]
    self.assertEqual(step(), .5)


if __name__ == '__main__':
  unittest.main()
