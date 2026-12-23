import sys
import threading
import time
from pathlib import Path

from openpilot.common.hardware import AGNOS
from openpilot.common.hardware.usb import USB_DEVICES_PATH, get_usb_state, is_chestnut_runtime_device
from openpilot.common.swaglog import cloudlog

MODELS_DIR = Path(__file__).resolve().parent / 'models'


def modeld_pkl_path(chestnut: bool):
  prefix = 'big_' if chestnut else ''
  return MODELS_DIR / f'{prefix}driving_tinygrad.pkl'

def load_oob(path, chestnut=False):
  from tinygrad import Context
  device = 'USB+AMD:LLVM' if chestnut else 'QCOM' if AGNOS else 'METAL' if sys.platform == 'darwin' else 'CPU:LLVM'
  with Context(DEV=device):
    from tinygrad_repo.examples.openpilot.helpers import load_pickle
    return load_pickle(path, out_of_band=True)

def chestnut_present() -> bool:
  for d in USB_DEVICES_PATH.glob("*"):
    try:
      device = {"vendorId": int((d / "idVendor").read_text(), 16), "productId": int((d / "idProduct").read_text(), 16),
                "product": (d / "product").read_text().strip()}
      if is_chestnut_runtime_device(device):
        return True
    except Exception:
      pass
  return False


class ChestnutLinkError(RuntimeError):
  pass


def wait_for_chestnut(timeout: float = 10., *, require_fast_link=False) -> None:
  # the cable is detected before chestnut enumerates
  st = time.monotonic()
  while not chestnut_present():
    if time.monotonic() - st > timeout:
      raise TimeoutError("chestnut did not enumerate")
    time.sleep(0.1)

  if require_fast_link:
    speeds = [d["speedMbps"] for d in get_usb_state() if is_chestnut_runtime_device(d)]
    if not speeds or min(speeds) < 5000:
      raise ChestnutLinkError("Chestnut USB link unavailable or below 5000 Mbps")


def load_chestnut(factory, params, timeout: float, *, require_big=False):
  model = None

  def load_big():
    nonlocal model
    try:
      wait_for_chestnut(require_fast_link=require_big)
      candidate = factory()
      candidate.warmup()
      model = candidate
    except Exception:
      cloudlog.exception("big model load failed")

  loader = threading.Thread(target=load_big, daemon=True)
  loader.start()
  loader.join(timeout)
  # Never publish a late result. A local provider replaces this process on failure.
  loaded = None if loader.is_alive() else model
  if loaded is None and not require_big and not params.get_bool("ChestnutRetry"):
    # Preserve the native one-cycle retry when a crank cuts power during loading.
    params.put_bool("ChestnutRetry", True)
    params.put_bool("OnroadCycleRequested", True)
  else:
    params.put_bool("ChestnutActive", loaded is not None)
  return loaded


def chestnut_compiled() -> bool:
  path = modeld_pkl_path(chestnut=True)
  return path.is_file() and all(
    (MODELS_DIR / f'big_driving_warp_{size}_tinygrad.pkl').is_file() for size in ('1344x760', '1928x1208'))
