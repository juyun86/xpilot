"""CPU drawing on the active pyray target (commaai/raylib src/rcpu.h, eed0793).

The wheel exports rcpu from the CFFI extension but only wraps it in its
separate nanobind module. Loading that module would create a second renderer.
"""
import cffi
import numpy as np
import raylib


_ffi = cffi.FFI()
_ffi.cdef("""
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
