"""VisionIPC NV12 -> DMA-BUF -> EGLImage -> GLES3 external texture."""
import pyray as rl

from openpilot.system.ui.lib import egl

VERTEX_SHADER = """
#version 300 es
precision highp float;
in vec3 vertexPosition;
in vec2 vertexTexCoord;
uniform mat4 mvp;
out vec2 fragTexCoord;
void main() {
  fragTexCoord = vertexTexCoord;
  gl_Position = mvp * vec4(vertexPosition, 1.0);
}
"""

FRAGMENT_SHADER = """
#version 300 es
#extension GL_OES_EGL_image_external_essl3 : require
precision mediump float;
in vec2 fragTexCoord;
uniform samplerExternalOES texture0;
uniform int enhance_driver;
out vec4 fragColor;
void main() {
  vec3 rgb = texture(texture0, fragTexCoord).rgb * 0.85;
  if (enhance_driver == 1) {
    rgb = clamp((rgb + 0.15 - 0.5) * 0.88 + 0.5, 0.0, 1.0);
    rgb = pow(smoothstep(0.0, 1.0, rgb), vec3(0.8));
  }
  fragColor = vec4(rgb, 1.0);
}
"""


class GPUCamera:
  def __init__(self):
    self.images: dict[int, egl.EGLImage] = {}
    self.shader = rl.load_shader_from_memory(VERTEX_SHADER, FRAGMENT_SHADER)
    if not self.shader.id or self.shader.id == rl.rl_get_shader_id_default():
      raise RuntimeError("External camera shader failed to compile")
    self.enhance = rl.get_shader_location(self.shader, "enhance_driver")
    self.cabin = rl.ffi.new("int[1]")
    self.external = egl.new_external_texture()
    # Raylib submits the quad with its normal 2D texture. The shader samples
    # the separate external target on the same texture unit.
    self.quad = rl.Texture(rl.rl_get_texture_id_default(), 1, 1, 1, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8)

  def draw(self, frame, dst, cabin):
    image = self.images.get(frame.idx)
    if image is None:
      image = egl.create_egl_image(frame.width, frame.height, frame.stride, frame.fd, frame.uv_offset)
      if image is None:
        raise RuntimeError("Cannot import VisionIPC DMA-BUF")
      self.images[frame.idx] = image

    self.cabin[0] = int(cabin)
    src = rl.Rectangle(0, 0, -1 if cabin else 1, 1)
    rl.begin_shader_mode(self.shader)
    try:
      egl.bind_egl_image_to_texture(self.external, image)
      rl.set_shader_value(self.shader, self.enhance, self.cabin, rl.ShaderUniformDataType.SHADER_UNIFORM_INT)
      rl.draw_texture_pro(self.quad, src, dst, rl.Vector2(0, 0), 0.0, rl.WHITE)
    finally:
      rl.end_shader_mode()

  def clear(self):
    for image in self.images.values():
      egl.destroy_egl_image(image)
    self.images.clear()

  def close(self):
    self.clear()
    if rl.is_window_ready():
      egl.delete_external_texture(self.external)
      rl.unload_shader(self.shader)
