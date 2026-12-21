#!/usr/bin/env python3
"""DM host failures:
- A fallback can strip the sleep warning or lockout.
- A replacement state machine clears DM before the ordinary or lateral-only engagement gate.
- A sleep lockout advertises a timed retry.
"""
from phase4_check import EN, ET, Mads, Scripted, State, cs, install, log, step


def main():
  class Clearing:
    def update(self, ctx, CS, names, names_sp):
      return [], []

  class ClearingEngagement(Scripted):
    def update(self, events):
      events.names.clear()
      return super().update(events)

  class ClearingMads(Mads):
    def update(self, CS):
      s.events.names.clear()
      super().update(CS)

  rep = ClearingEngagement()
  rep.out = (State.enabled, True, True, [ET.PERMANENT, ET.WARNING])
  m = ClearingMads()
  m.want = (True, True)
  s = install(engagement_sm=rep, fallback=Clearing(), mads=m)
  assert step(s, events=[EN.buttonEnable, EN.tooDistracted]) == (False, False), "ordinary engagement bypassed DM lockout"
  assert not s.mads.enabled and s.events.has(EN.tooDistracted), "MADS bypassed DM lockout"

  s = install(fallback=Clearing())
  required = {EN.tooDistracted, EN.sleepWarning}
  step(s, events=[*required, EN.doorOpen])
  assert required.issubset(s.events.names) and not s.events.has(EN.doorOpen), s.events.names

  dm = log.DriverMonitoringState.new_message(lockout=True, lockoutUntilRestart=True)
  alert = s.events.get_events_mapping()[EN.tooDistracted][ET.NO_ENTRY](s.CP, cs(), {"driverMonitoringState": dm}, True, 0, None)
  assert "Unavailable Until Restart" in (alert.alert_text_1, alert.alert_text_2)


if __name__ == "__main__":
  main()
