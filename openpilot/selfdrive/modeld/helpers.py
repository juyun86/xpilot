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


def wait_for_chestnut(timeout: float = 10.) -> None:
  # The cable is detected before Chestnut enumerates.
  st = time.monotonic()
  while True:
    # tinygrad selects the device independently, so reject mixed fast and slow links.
    speed = min((d["speedMbps"] for d in get_usb_state() if is_chestnut_runtime_device(d)), default=None)
    if speed is not None:
      break
    if time.monotonic() - st > timeout:
      raise TimeoutError("chestnut did not enumerate")
    time.sleep(0.1)
  if speed < 5000:
    raise ChestnutLinkError(f"Chestnut USB speed {speed} Mbps, need at least 5000 Mbps")


def load_chestnut(factory, params, timeout: float):
  model = None
  retry = False

  def load_big():
    nonlocal model, retry
    try:
      wait_for_chestnut()
    except ChestnutLinkError as e:
      cloudlog.warning(f"{e}, using small model")
      return
    except TimeoutError:
      # A crank can cut power before enumeration. Only retry this case.
      retry = True
      return
    except Exception:
      cloudlog.exception("Chestnut USB probe failed, using small model")
      return

    try:
      candidate = factory()
      candidate.warmup()
      model = candidate
    except Exception:
      cloudlog.exception("Chestnut load failed, using small model")

  loader = threading.Thread(target=load_big, daemon=True)
  loader.start()
  loader.join(timeout)
  if loader.is_alive():
    # A daemon blocked in native code cannot be cancelled. Never publish a late result.
    cloudlog.error(f"Chestnut load timed out after {timeout}s, using small model")
    params.put_bool("ChestnutActive", False)
    return None
  params.put_bool("ChestnutActive", model is not None)
  if retry:
    cloudlog.warning("Chestnut did not enumerate, using small model")
    if not params.get_bool("ChestnutRetry"):
      params.put_bool("ChestnutRetry", True)
      params.put_bool("OnroadCycleRequested", True)
  return model


def chestnut_compiled() -> bool:
  path = modeld_pkl_path(chestnut=True)
  return path.is_file() and all(
    (MODELS_DIR / f'big_driving_warp_{size}_tinygrad.pkl').is_file() for size in ('1344x760', '1928x1208'))
