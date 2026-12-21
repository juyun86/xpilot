"""CPU drawing on the active pyray target (commaai/raylib src/rcpu.h, eed0793).

The wheel exports rcpu from the CFFI extension but only wraps it in its
separate nanobind module. Loading that module would create a second renderer.
"""
import functools
import threading
import cffi
import numpy as np
import raylib


_ffi = cffi.FFI()
_ffi.cdef("""
  int rlGetVersion(void);
  int GetScreenWidth(void);
  int GetScreenHeight(void);
  unsigned int rlGetActiveFramebuffer(void);
  void rlDrawRenderBatchActive(void);
  unsigned char *rlReadScreenPixels(int width, int height);
  void MemFree(void *ptr);
  int cr_target_raylib(void);
  int cr_raylib_screen(uint8_t **pixels, int *width, int *height);
  void cr_polygon(const float *xy, int count, const uint32_t *colors, int color_count, float tx, float ty, float t0);
  void cr_nv12(const uint8_t *y_plane, const uint8_t *uv_plane, int stride, int width, int height,
               float dx, float dy, float dw, float dh, _Bool flip_x, const uint8_t *curve, int saturation, _Bool new_frame);
""")
_lib = _ffi.dlopen(raylib._cffi.__file__)


def _target():
  status = _lib.cr_target_raylib()
  if status < 0:
    raise OSError(-status, "Cannot draw on current raylib target")


def screen() -> np.ndarray:
  """Bottom-up RGBA view valid until end_drawing()."""
  pixels = _ffi.new("uint8_t **")
  w, h = _ffi.new("int *"), _ffi.new("int *")
  status = _lib.cr_raylib_screen(pixels, w, h)
  if status < 0:
    raise OSError(-status, "Cannot access raylib screen")
  return np.frombuffer(_ffi.buffer(pixels[0], w[0] * h[0] * 4), np.uint8).reshape(h[0], w[0], 4)


@functools.lru_cache(maxsize=16)
def _scale_indices(src: int, dst: int) -> np.ndarray:
  # Point sample at destination pixel centers.
  return ((2 * np.arange(dst, dtype=np.intp) + 1) * src) // (2 * dst)


def texture_pixels(target) -> np.ndarray | None:
  """Snapshot an opaque render target while it is bound. Returns top-down packed RGBA."""
  # rlsw's glGetTexImage is a no-op. rlReadScreenPixels reads the current
  # color buffer, normalizes BGRA and returns opaque rows in display order.
  texture = target.texture
  w, h = texture.width, texture.height
  if not target.id or not texture.id or w <= 0 or h <= 0 or _lib.rlGetVersion() != 0:  # RL_OPENGL_SOFTWARE
    return None
  if _lib.rlGetActiveFramebuffer() != target.id:
    return None
  _lib.rlDrawRenderBatchActive()
  ptr = _lib.rlReadScreenPixels(w, h)
  if not ptr:
    return None
  # The ndarray keeps the CFFI buffer (and its allocation) alive until released.
  owner = _ffi.gc(ptr, _lib.MemFree)
  return np.frombuffer(_ffi.buffer(owner, w * h * 4), dtype=np.uint32).reshape(h, w)


_scratch = threading.local()


def blit_pixels(pixels: np.ndarray | None, dest) -> bool:
  """Copy opaque top-down pixels only onto the untransformed main screen."""
  if pixels is None or pixels.ndim != 2 or pixels.dtype != np.uint32 or not pixels.size:
    return False
  coords = dest.x, dest.y, dest.width, dest.height
  if not all(float(v).is_integer() for v in coords) or _lib.rlGetActiveFramebuffer():
    return False
  x, y, w, h = map(int, coords)
  sw, sh = _lib.GetScreenWidth(), _lib.GetScreenHeight()
  if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > sw or y + h > sh:
    return False
  try:
    # cr_raylib_screen flushes earlier draws. The comma backend rotates
    # only on presentation, so the drawing surface is still landscape.
    raw = screen()
  except OSError:
    return False
  if raw.shape != (sh, sw, 4) or raw.dtype != np.uint8 or not raw.flags.c_contiguous or not raw.flags.writeable:
    return False
  dst = raw.view(np.uint32)[::-1, :, 0][y:y + h, x:x + w]
  ph, pw = pixels.shape
  if pw != w:
    buf = getattr(_scratch, "horizontal", None)
    if buf is None or buf.shape != (ph, w):
      buf = _scratch.horizontal = np.empty((ph, w), dtype=np.uint32)
    pixels = np.take(pixels, _scale_indices(pw, w), axis=1, out=buf, mode="clip")
  dst[:] = pixels if ph == h else pixels[_scale_indices(ph, h)]
  return True


def polygon(points: np.ndarray, colors: np.ndarray, tx=0., ty=0., t0=0.):
  if points.ndim != 2 or points.shape[1] != 2 or points.dtype != np.float32 or colors.dtype != np.uint32 or not colors.size:
    raise ValueError("Expected float32 (N,2) points and packed RGBA colors")
  _target()
  _lib.cr_polygon(_ffi.from_buffer("float[]", points), len(points), _ffi.from_buffer("uint32_t[]", colors), colors.size, tx, ty, t0)


def nv12(frame, dst, flip_x: bool, curve: np.ndarray, new_frame: bool):
  width, height, stride, offset = frame.width, frame.height, frame.stride, frame.uv_offset
  data = _ffi.from_buffer("uint8_t[]", frame.data)
  if (width <= 0 or height <= 0 or width % 2 or height % 2 or stride < width or offset < stride * height
      or offset + stride * (height // 2 - 1) + width > len(data) or curve.shape != (1280,) or curve.dtype != np.uint8):
    raise ValueError("Invalid NV12 frame layout or color curve")
  _target()
  # Xpilot always uses full saturation, including when engaged.
  _lib.cr_nv12(data, data + offset, stride, width, height, dst.x, dst.y, dst.width, dst.height,
               flip_x, _ffi.from_buffer("uint8_t[]", curve), 256, new_frame)
