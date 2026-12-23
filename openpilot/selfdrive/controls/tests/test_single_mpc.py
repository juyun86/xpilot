"""Reject stale or malformed lead slots and prevent a positive prior from undoing braking or creep."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc
from openpilot.selfdrive.modeld.constants import ModelConstants


class TestSingleMpc(unittest.TestCase):
  def setUp(self):
    with patch.object(long_mpc, "AcadosOcpSolverCython", Mock()):
      self.mpc = long_mpc.LongitudinalMpc()
    self.mpc.run = Mock()
    self.radar = SimpleNamespace(leadOne=SimpleNamespace(present=False, modelProb=0.),
                                 leadTwo=SimpleNamespace(present=True, modelProb=.95, dRel=14., vLead=10., aLeadK=0., aLeadTau=1.5))

  def test_second_slot(self):
    self.mpc.set_cur_state(10., 0.)
    self.mpc.update(self.radar)
    radar_only = self.mpc.params[:, 2].copy()
    lead = SimpleNamespace(t=ModelConstants.LEAD_T_IDXS, x=[15.52] * 6, v=[10.] * 6, a=[0.] + [-2.] * 5)
    model = SimpleNamespace(leadsV3=[SimpleNamespace(), lead], velocity=SimpleNamespace(x=[10.]))
    self.mpc.update(model, self.radar)
    self.assertTrue(np.any(self.mpc.params[:, 2] < radar_only))
    self.mpc.update(model, self.radar, md_aligned=False)
    np.testing.assert_array_equal(self.mpc.params[:, 2], radar_only)
    lead.a[-1] = np.nan
    self.mpc.update(model, self.radar)
    np.testing.assert_array_equal(self.mpc.params[:, 2], radar_only)

  def test_protected_prior(self):
    prior = np.linspace(-1.5, 1., len(self.mpc.a_prev))
    for speed, accel, cap in ((10., -1.3, -1.3), (.5, -.2, -.2), (.2, -.5, -.5), (.2, -.2, 0.), (1.8, .6, .6)):
      with self.subTest(speed=speed, accel=accel):
        self.mpc.set_cur_state(speed, accel)
        self.mpc.a_prev = prior.copy()
        self.mpc.update(radarstate=self.radar, pessimistic_only=True)
        np.testing.assert_array_equal(self.mpc.params[:, 3], np.minimum(prior, cap))
        self.mpc.update(self.radar)
        np.testing.assert_array_equal(self.mpc.params[:, 3], prior)
