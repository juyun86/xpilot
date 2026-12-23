"""Late-bound display translations. Never change the event or its parameters."""
import re
from unicodedata import east_asian_width

from openpilot.system.ui.lib.multilang import multilang, tr


def visual_len(text: str) -> int:
  if text.isascii():
    return len(text)
  return sum(2 if east_asian_width(c) in ("W", "F") else 1 for c in text)


_NUM = r"([+-]?(?:\d+(?:\.\d+)?|nan|inf))"
_SPEED = r"(-?\d+ (?:km/h|mph))"
# Match complete messages only. Keep raw numbers, units and diagnostic IDs intact.
_PATTERNS = tuple((re.compile(pattern), key) for pattern, key in (
  (rf"Drive above {_SPEED} to engage", "Drive above {} to engage"),
  (rf"Steer Assist Unavailable Below {_SPEED}", "Steer Assist Unavailable Below {}"),
  (rf"Drive Above {_SPEED}", "Drive Above {}"),
  (rf"Calibrating: {_NUM}%", "Calibrating: {}%"),
  (rf"Recalibrating: {_NUM}%", "Recalibrating: {}%"),
  (r"(\d+) minutes? Left", "{} minutes Left"),
  (rf"{_NUM}% full", "{}% full"),
  (rf"Speed Error: {_NUM} m/s", "Speed Error: {} m/s"),
  (rf"Remount Device \(Pitch: {_NUM}\u00b0, Yaw: {_NUM}\u00b0\)", "Remount Device (Pitch: {}\u00b0, Yaw: {}\u00b0)"),
  (rf"Angle offset too high \(Offset: {_NUM}\u00b0\)", "Angle offset too high (Offset: {}\u00b0)"),
  (rf"Steering rack geometry may be off \(Ratio: {_NUM}\)", "Steering rack geometry may be off (Ratio: {})"),
  (rf"Check tires, pressure, or alignment \(Factor: {_NUM}\)", "Check tires, pressure, or alignment (Factor: {})"),
  (rf"{_NUM}% used", "{}% used"),
  (rf"{_NUM}% frames dropped", "{}% frames dropped"),
  (rf"Gas: {_NUM}%, Steer: {_NUM}%", "Gas: {}%, Steer: {}%"),
  (rf"Adjusting to {_SPEED} speed limit", "Adjusting to {} speed limit"),
  (rf"Speed Limit Assist: set to {_SPEED} to engage", "Speed Limit Assist: set to {} to engage"),
  (r"(\d+) day(?:s|\(s\))?", "{} days"),
  (rf"{_NUM} km/h over the speed limit", "{} km/h over the speed limit"),
  (rf"Maneuver Active: {_NUM} m/s\^2", "Maneuver Active: {} m/s^2"),
  (rf"Setting up to {_NUM} mph", "Setting up to {} mph"),
  (rf"Active sine {_NUM}Hz {_NUM}s", "Active sine {}Hz {}s"),
  (rf"Active {_NUM}m/s\u00b2 {_NUM}s", "Active {}m/s^2 {}s"),
  (rf"Set speed to {_NUM} mph", "Set speed to {} mph"),
  (r"Starting: (\d+)", "Starting: {}"),
  (r"Maximum (\d+) characters", "Maximum {} characters"),
  (r"Update available ([\s\S]*)\. Click to update\. Read the release notes at blog\.comma\.ai\.",
   "Update available {}. Click to update. Read the release notes at blog.comma.ai."),
  (r"required role (.+)", "required role {}"),
  (r"command failed: (.+)", "command failed: {}"),
  (r"index: (.+)", "index: {}"),
  (r"api (.+), host supports (.+)", "api {}, host supports {}"),
  (r"built for (.+), this device is (.+)", "built for {}, this device is {}"),
  (r"requires (.+), host supports (.+)", "requires {}, host supports {}"),
  (r"requires (.+)", "requires {}"),
  (r"bad requires\.(\w+): expected names", "bad requires.{}: expected names"),
))
_HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_CAMERAS = {"narrowRoadCamera", "wideRoadCamera", "cabinCamera"}


def translate_alert_text(text: str) -> str:
  if not text or multilang.language == "en":
    return text
  translated = tr(text)
  if not text.isascii() and _HAN.search(text):
    return text
  if translated != text:
    return translated
  if text.startswith("Following Distance: "):
    key = "Following Distance: {}"
    if tr(key) != key:
      return tr(key).format(tr(text[len("Following Distance: "):]))
  if text.endswith("Camera"):
    names = text.split(", ")
    if all(name in _CAMERAS for name in names):
      return ", ".join(map(tr, names))
  for pattern, key in _PATTERNS:
    if match := pattern.fullmatch(text):
      template = tr(key)
      if template != key:
        try:
          return template.format(*match.groups())
        except (ValueError, IndexError, KeyError):
          pass
      return text
  if "\n" in text:
    return "\n".join(translate_alert_text(line) for line in text.split("\n"))
  return text


def translate_offroad_alert(template: str, extra: str = "") -> str:
  if not template or multilang.language == "en":
    return template.replace("%1", extra)
  return translate_alert_text(template).replace("%1", translate_alert_text(extra))
