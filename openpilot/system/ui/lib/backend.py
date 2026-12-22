"""Select one raylib before UI imports. Never unload/reload CFFI in place."""
import os
import sys
import traceback
import select
import threading
import time
from pathlib import Path

GPU_DIR = Path('/data/xpilot_ui_gpu_deps')
GPU_VERSION = '6.0.0.1.post103'
gpu = False


def gpu_fps(started: bool, chestnut_active: bool | None, override: str) -> int:
  try:
    fps = int(override or 0)
    if 1 <= fps <= 60:
      return fps
  except ValueError:
    pass
  return 30 if started and chestnut_active is not True else 60


class GpuPacer:
  """Main-thread state. Only wake.set() crosses from the touch thread."""
  def __init__(self):
    self.adaptive = os.getenv('XPILOT_GPU_ADAPTIVE', '1') != '0'
    self.wake = threading.Event()
    self.held: set[int] = set()
    self.started = False
    self.ceiling = 60
    self.activity()

  def update(self, started: bool, ceiling: int):
    self.started, self.ceiling = started, ceiling

  def activity(self):
    self.active_until = time.monotonic() + 1.5

  def touch(self, slot: int, down: bool):
    if down:
      self.held.add(slot)
    else:
      self.held.discard(slot)
    self.activity()

  @property
  def rate(self) -> int:
    if not self.adaptive or self.held or time.monotonic() < self.active_until:
      return self.ceiling
    return min(self.ceiling, 20 if self.started else 10)

  def wait(self):
    # post103 blocks on drmWaitVBlank after PageFlip. Leave one refresh for
    # the next draw + swap. A queued touch interrupts only the extra delay.
    rate = self.rate
    if rate < 60:
      self.wake.wait(1 / rate - 1 / 60)


def make_pacer() -> GpuPacer | None:
  return GpuPacer() if gpu else None


def touch_fd() -> int | None:
  # Observe raylib's existing evdev queue. Never open another input device
  # or read from its descriptor. Fall back to 140 Hz if ambiguous.
  try:
    inputs = []
    for path in Path('/proc/self/fd').iterdir():
      try:
        target = path.readlink()
      except OSError:
        continue
      if target.match('/dev/input/event*'):
        inputs.append((int(path.name), target.name))
    if len(inputs) == 1:
      fd, name = inputs[0]
      if 'touch' in (Path('/sys/class/input') / name / 'device/name').read_text().lower():
        return fd
  except OSError:
    pass
  return None


def wait_input(fd: int) -> bool:
  try:
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    events = poller.poll(100)
    return not events or events[0][1] == select.POLLIN
  except (OSError, ValueError):
    return False


def ready():
  # A native abort before the first swap leaves this latch for manager's next launch.
  (GPU_DIR / '.starting').unlink(missing_ok=True)


def _prepare():
  if 'raylib' in sys.modules or 'pyray' in sys.modules:
    raise RuntimeError('raylib already imported')
  if os.getenv('RECORD') == '1' or 'BURN_IN' in os.environ:
    raise RuntimeError('screen diagnostics require CPU rendering')
  metadata = GPU_DIR / f'comma_deps_raylib-{GPU_VERSION}.dist-info/METADATA'
  if f'Version: {GPU_VERSION}' not in metadata.read_text(encoding='utf-8').splitlines():
    raise RuntimeError('wrong wheel version')
  for rel in ('pyray/__init__.py', 'raylib/__init__.py', 'raylib/_raylib_cffi_comma.abi3.so'):
    path = GPU_DIR / rel
    if not path.is_file() or path.resolve() != path:
      raise RuntimeError(f'invalid GPU file: {path}')
  with (GPU_DIR / '.starting').open('x') as latch:
    latch.write(str(os.getpid()))


def launch(run):
  global gpu
  gpu = False
  if os.getenv('XPILOT_GPU_UI') != '1':
    return run()
  try:
    _prepare()
  except (OSError, ValueError, RuntimeError) as exc:
    print(f'UI GPU unavailable ({exc}), using system CPU raylib post112', file=sys.stderr, flush=True)
    return run()

  try:
    sys.path.insert(0, str(GPU_DIR))
    os.environ['RAYLIB_BACKEND'] = 'comma'
    import raylib
    import pyray
    if (Path(raylib._cffi.__file__).resolve() != GPU_DIR / 'raylib/_raylib_cffi_comma.abi3.so' or
        Path(pyray.__file__).resolve() != GPU_DIR / 'pyray/__init__.py'):
      raise RuntimeError('unexpected raylib origin')
    gpu = True
    print(f'UI GPU {GPU_VERSION}: {raylib._cffi.__file__}', flush=True)
    return run()
  except Exception:
    traceback.print_exc()
    print('GPU UI failed, restarting on system CPU raylib post112', file=sys.stderr, flush=True)
    # Preserve the PID supervised by manager. exec releases the old GL context,
    # Python threads, native symbols and CFFI module cache in one operation.
    env = dict(os.environ, XPILOT_GPU_UI='0', RAYLIB_BACKEND='comma')
    root = str(Path(__file__).resolve().parents[4])
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (root, env.get('PYTHONPATH'))))
    code = 'from openpilot.system.manager.process import launcher; launcher("openpilot.selfdrive.ui.ui", "ui")'
    os.execve(sys.executable, [sys.executable, '-c', code], env)
