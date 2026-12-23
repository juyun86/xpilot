"""Local, installed model providers in the existing offroad model selector."""
from openpilot.system.ui.lib.multilang import tr
from openpilot.tesla import plugins
from openpilot.tesla.ui.offroad import switch_plugin

ROLE = "role:perception.model"


def choices(source):
  if source != "qcom":
    return []
  return [p for p in plugins.PLUGINS if p.ENABLE_PARAM and ROLE in p.CLAIMS and p.MANIFEST
          and "run_local_model" in p.MANIFEST.requires.get("host_api", ())]


def visible(enabled):
  return "sp_models" in enabled or any(p.NAME in enabled for p in choices("qcom"))


def selected(params):
  options = choices("qcom")
  if options:
    name = plugins.owner(params, ROLE)
    return next((p for p in options if p.NAME == name), None)
  return None


def available(state, provider):
  # Manager registers a local worker only after validating the device build.
  # It stays stopped while parked. Never start or warm up a model from the UI.
  sm = state.sm
  if not sm.alive["managerState"] or not sm.valid["managerState"]:
    return False
  if provider.NAME in (state.params.get(plugins.FAULTS_PARAM) or {}):
    return False
  return any("process:" + p.name in provider.CLAIMS for p in sm["managerState"].processes)


def can_edit(state):
  return (state.is_offroad() and not state.engaged and state.params.get_bool("IsOffroad")
          and not state.params.get_bool("IsEngaged"))


def select(state, provider):
  """None restores the saved SP selection. Never replace it with a local model reference."""
  if not can_edit(state):
    return tr("park first")
  params = plugins.view(state.params)
  current = selected(params)
  if provider is None:
    if current is None:
      return None
    return switch_plugin(current, False, params)
  if provider not in choices("qcom") or not available(state, provider):
    return tr("unavailable")
  if params.get("ModelManager_DownloadRef") or params.get_bool("ModelManager_ClearCache"):
    return tr("store busy")
  if plugins.owner(params, ROLE) not in ("sp_models", provider.NAME) and current is None:
    return tr("unavailable")
  return switch_plugin(provider, True, params)
