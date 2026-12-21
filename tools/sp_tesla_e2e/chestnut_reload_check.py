#!/usr/bin/env python3
"""Chestnut startup failures without hardware or native cereal.
- A cache hit hides a PCIe error, opens USB twice and leaves the device locked.
- Partial USB construction leaks a handle or cleanup closes a live device.
- A corrupt cache cannot rebuild, or a healthy cache is bypassed.
- A slow or unknown link starts AMD, or a valid SuperSpeed device is rejected.
- A failed or late warmup publishes a big model or cycles onroad.
"""
import contextlib
import os
from pathlib import Path
import pickle
import struct
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
hardware = ModuleType("openpilot.common.hardware")
hardware.AGNOS = True
hardware.__path__ = [str(ROOT / "openpilot/common/hardware")]
log = Mock()
with patch.dict(sys.modules, {"openpilot.common.hardware": hardware, "openpilot.common.swaglog": SimpleNamespace(cloudlog=log)}):
  from openpilot.common.hardware import usb
  from openpilot.selfdrive.modeld import helpers as startup
  from openpilot.sunnypilot.modeld_v2 import helpers as artifact


class TestCache(unittest.TestCase):
  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.path = str(Path(root.name) / "model")
    self.cache = Path(self.path + ".cache")
    self.header = struct.pack("<Q", 3) + b"key"
    self.cache.write_bytes(self.header + pickle.dumps({"run": "cached"}))
    self.enterContext(patch.object(artifact, "_cache_key", return_value=b"key"))
    self.enterContext(patch.object(artifact, "_extended", return_value=({"run": ({}, b"")}, {}, "")))
    self.enterContext(patch.object(artifact, "_write_cache"))
    self.jit = self.enterContext(patch.object(artifact, "PlainJit", return_value="rebuilt"))

  def test_cache(self):
    with patch.object(artifact, "_allocate_buffers", return_value=[]):
      self.assertEqual(artifact.load_model(self.path)["run"], "cached")
      self.jit.assert_not_called()
      for data in (b"", self.header + pickle.dumps([]), self.header + b"broken", self.header + b"\x80", struct.pack("<Q", 2**64 - 1)):
        self.cache.write_bytes(data)
        self.assertEqual(artifact.load_model(self.path)["run"], "rebuilt")

  def test_first_error(self):
    for error in (RuntimeError("PCIe BAR setup"), OSError("USB bulk IN"), ValueError("GPU init")):
      allocate = Mock(side_effect=[error, RuntimeError("Resource busy")])
      self.jit.side_effect = allocate
      with self.subTest(error=error), patch.object(artifact, "_allocate_buffers", allocate):
        with self.assertRaises(Exception) as caught:
          artifact.load_model(self.path)
        self.assertIs(caught.exception, error)
        self.assertEqual(allocate.call_count, 1)
        self.jit.assert_not_called()

  def test_usb_ownership(self):
    for failure in ("claim", "pcie", "upload", None):
      with self.subTest(failure=failure):
        self.check_ownership(failure)

  def check_ownership(self, failure):
    stack = self.enterContext(contextlib.ExitStack())
    error = RuntimeError(failure)
    devices = {}
    opened, fds = [], []
    libusb = Mock()

    class USB3:
      def __init__(self, dev):
        opened.append(dev)
        self.handle = dev
        if failure == "claim":
          raise error

    def acquire(name):
      fd = os.open(os.devnull, os.O_RDONLY)
      fds.append(fd)
      return fd

    system = SimpleNamespace(System=SimpleNamespace(flock_acquire=acquire), USB3=USB3)
    stack.enter_context(patch.dict(sys.modules, {
      "tinygrad.runtime.support.system": system,
      "tinygrad.runtime.support": SimpleNamespace(system=system),
      "tinygrad.runtime.autogen": SimpleNamespace(libusb=libusb),
      "tinygrad.device": SimpleNamespace(Device=SimpleNamespace(_opened_devices=devices)),
    }))

    def allocate(*args):
      system.System.flock_acquire("am_usb:1-4.lock")
      system.USB3(42)
      if failure == "pcie":
        raise error
      devices["AMD"] = object()
      if failure:
        raise error
      return []

    stack.enter_context(patch.object(artifact, "_allocate_buffers", allocate))
    try:
      if failure:
        with self.assertRaises(RuntimeError) as caught, artifact.chestnut_init_guard():
          artifact.load_model(self.path)
        self.assertIs(caught.exception, error)
      else:
        with artifact.chestnut_init_guard():
          artifact.load_model(self.path)
      if failure in ("claim", "pcie"):
        libusb.libusb_close.assert_called_once_with(42)
        with self.assertRaises(OSError):
          os.fstat(fds[0])
      else:
        os.fstat(fds[0])
        libusb.libusb_close.assert_not_called()
      self.assertEqual(opened, [42])
      self.assertIs(system.System.flock_acquire, acquire)
      self.assertIs(system.USB3, USB3)
    finally:
      for fd in fds:
        with contextlib.suppress(OSError):
          os.close(fd)


class TestStartup(unittest.TestCase):
  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.device = Path(root.name) / "1-4"
    self.device.mkdir()
    for key, value in (("idVendor", "3801"), ("idProduct", "0001"), ("product", usb.CHESTNUT_USB_PRODUCT), ("speed", "5000")):
      (self.device / key).write_text(value)
    self.enterContext(patch.object(usb, "USB_DEVICES_PATH", Path(root.name)))
    self.enterContext(patch.object(startup, "USB_DEVICES_PATH", Path(root.name), create=True))
    log.reset_mock()
    self.params = Mock()
    self.params.get_bool.return_value = False
    self.factory = Mock()

  def test_speeds(self):
    for speed in ("12", "480", "0", "unknown", "4999", "5000", "10000"):
      with self.subTest(speed=speed):
        (self.device / "speed").write_text(speed)
        self.assertTrue(startup.chestnut_present())
        if speed in ("5000", "10000"):
          startup.wait_for_chestnut(timeout=0)
        else:
          with self.assertRaises(RuntimeError):
            startup.wait_for_chestnut(timeout=0)
    (self.device / "product").write_text("unrelated")
    with self.assertRaises(TimeoutError):
      startup.wait_for_chestnut(timeout=0)

  def test_slow_fallback(self):
    for speed in ("12", "480"):
      (self.device / "speed").write_text(speed)
      self.assertIsNone(startup.load_chestnut(self.factory, self.params, 2))
      self.factory.assert_not_called()
      self.params.put_bool.assert_called_once_with("ChestnutActive", False)
      self.params.reset_mock()
      self.assertIn(speed, str(log.warning.call_args))

  def test_warmup(self):
    self.factory.return_value.warmup.side_effect = RuntimeError("GPU init")
    self.assertIsNone(startup.load_chestnut(self.factory, self.params, 2))
    log.exception.assert_called_once()
    self.params.put_bool.assert_called_once_with("ChestnutActive", False)
    self.factory.return_value.warmup.side_effect = None
    self.assertIs(startup.load_chestnut(self.factory, self.params, 2), self.factory.return_value)
    self.params.put_bool.assert_called_with("ChestnutActive", True)

  def test_late_result(self):
    release, done = threading.Event(), threading.Event()

    def warmup():
      release.wait(3)
      done.set()

    self.factory.return_value.warmup.side_effect = warmup
    try:
      self.assertIsNone(startup.load_chestnut(self.factory, self.params, 0.05))
    finally:
      release.set()
    self.assertTrue(done.wait(2))
    self.params.put_bool.assert_called_once_with("ChestnutActive", False)
    log.error.assert_called_once()

  def test_enumeration_retry(self):
    with patch.object(startup, "wait_for_chestnut", side_effect=TimeoutError):
      self.assertIsNone(startup.load_chestnut(self.factory, self.params, 2))
    self.factory.assert_not_called()
    self.params.put_bool.assert_any_call("OnroadCycleRequested", True)
    self.params.reset_mock()
    self.params.get_bool.return_value = True
    with patch.object(startup, "wait_for_chestnut", side_effect=TimeoutError):
      self.assertIsNone(startup.load_chestnut(self.factory, self.params, 2))
    self.params.put_bool.assert_called_once_with("ChestnutActive", False)


if __name__ == "__main__":
  unittest.main()
