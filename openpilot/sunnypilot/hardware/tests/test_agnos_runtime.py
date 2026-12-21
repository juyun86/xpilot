"""Failures: wrong board/version, blocked upgrade, missing GPIO, unwanted power reset, dual modem owners, disabled OTA."""
import ast
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]


class TestRuntime(unittest.TestCase):
  def test_launcher(self):
    source = (ROOT / "launch_chffrplus.sh").read_text()
    init = source[source.index("function agnos_init"):source.index("function launch")]
    # Intercept sudo and rm. The nonexistent updater exits under errexit on a version mismatch.
    script = """
set -e
source launch_env.sh
sudo() { echo "$*"; }
rm() { :; }
DIR=/nonexistent
""" + init + """
agnos_init "$1"
"""
    with tempfile.TemporaryDirectory() as tmp:
      model = Path(tmp) / "model"
      for board, profile, version, gpio in (("tici", "standard", "20.8", True), ("tici", "c3xl", "20.8", False),
                                            ("tizi", "standard", "20.8", False), ("mici", "standard", "20.8", False),
                                            ("tici", "standard", "19.9", False), ("tici", "standard", "20.7", True)):
        model.write_bytes(f"comma {board}\0".encode())
        env = {**os.environ, "SUNNYPILOT_HARDWARE_MODEL_FILE": model.as_posix(), "SUNNYPILOT_HARDWARE_PROFILE": profile}
        result = subprocess.run(["bash", "-c", script, "test", version], cwd=ROOT, env=env, text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0 if version == "20.8" else 127, result.stderr)
        calls = [line for line in result.stdout.splitlines() if "agnos_runtime.py" in line]
        self.assertEqual(calls, ["-n /usr/bin/python3 -I /nonexistent/openpilot/sunnypilot/hardware/agnos_runtime.py"] if gpio else [])
        if version != "20.8":
          self.assertIn("/comma/updater", result.stderr)

  def test_manager_ownership(self):
    tree = ast.parse((ROOT / "openpilot/system/manager/process_config.py").read_text())
    for name in ("modem", "updated"):
      call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                  and n.func.id == "PythonProcess" and n.args[0].value == name)
      enabled = next(k.value for k in call.keywords if k.arg == "enabled")
      for pc, owned in ((False, True), (False, False), (True, False)):
        env = {"PC": pc, "COMMA_HARDWARE": not pc, "system_owns_modem": lambda owned=owned: owned}
        self.assertEqual(eval(compile(ast.Expression(enabled), "<manager>", "eval"), env), not pc and (name == "updated" or not owned))

  def test_modem(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import system_owns_modem
    with patch("subprocess.check_output") as show:
      for unit, state, expected in (("enabled", "failed", True), ("enabled-runtime", "inactive", True), ("disabled", "active", True),
                                    ("static", "activating", True), ("disabled", "inactive", False), ("", "inactive", False)):
        show.return_value = f"UnitFileState={unit}\nActiveState={state}\n"
        self.assertEqual(system_owns_modem(), expected)
      show.side_effect = subprocess.TimeoutExpired("systemctl", 1)
      with patch("pathlib.Path.is_symlink", return_value=False):
        self.assertFalse(system_owns_modem())
      with patch("pathlib.Path.is_symlink", return_value=True):
        self.assertTrue(system_owns_modem())

  def test_gpio_gate(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import needs_c3_gpio
    for model, profile, version, expected in (("tici", "standard", "19.9", False), ("tici", "standard", "20.8", True),
                                              ("tici", "standard", "20.0", True), ("tici", "standard", "20.foo", False),
                                              ("tici", "c3xl", "20.8", False), ("mici", "standard", "20.8", False),
                                              ("tizi", "standard", "20.8", False), ("tici", "", "20.8", False)):
      self.assertEqual(needs_c3_gpio(f"comma {model}", profile, version), expected)

  def test_gpio_init(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import init_c3_gpio
    with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run, patch("os.chown", create=True), patch("os.chmod"):
      root = Path(tmp)
      for pin in (30, 32, 33, 1264):
        gpio = root / f"gpio{pin}"
        gpio.mkdir()
        for name in ("direction", "value", "edge", "active_low"):
          (gpio / name).write_text("1")
      direction = root / "gpio30/direction"
      run.return_value.returncode = 1
      init_c3_gpio(root, 42)
      self.assertEqual(direction.read_text(), "high")
      self.assertEqual(run.call_args.args[0], ["systemctl", "start", "power_drop_monitor.service"])
      direction.write_text("out")
      run.reset_mock()
      run.return_value.returncode = 0
      init_c3_gpio(root, 42)
      self.assertEqual(direction.read_text(), "out")
      self.assertEqual(run.call_count, 1)
      self.assertFalse((root / "export").exists())
      run.reset_mock()
      (root / "gpio30/value").write_text("0")
      with self.assertRaisesRegex(RuntimeError, "GPIO 30"):
        init_c3_gpio(root, 42)
      run.assert_not_called()

  def test_export_missing_pin(self):
    from openpilot.sunnypilot.hardware.agnos_runtime import init_c3_gpio
    with tempfile.TemporaryDirectory() as tmp, patch("time.sleep"), patch("os.chown", create=True), patch("os.chmod"), patch("subprocess.run") as run:
      root = Path(tmp)
      with self.assertRaisesRegex(TimeoutError, "GPIO 30"):
        init_c3_gpio(root, 42)
      self.assertEqual((root / "export").read_text(), "30")
      run.assert_not_called()
