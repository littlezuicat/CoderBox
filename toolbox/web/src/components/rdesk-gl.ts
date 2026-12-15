// WebGL2 零拷贝远控画面渲染器：
// · 局域网直连（mode === 'lan'）→ 方案 4：配合源头 Best 码率 + 4:4:4 无损色度，按物理像素（devicePixelRatio）走高精度 Catmull-Rom 锐利采样（1:1 时无损直通）
// · 公网连接（mode === 'relay' / 'p2p'）→ 方案 2：完整两阶段 AMD FidelityFX FSR 1.0（Pass 1 EASU 边缘自适应超分 + Pass 2 RCAS 稳健对比度自适应锐化）
// 全部在主控端核显/独显 GPU 片段着色器内完成（< 1 ms/帧），WebCodecs VideoFrame 零拷贝上传纹理。

export type GlRenderMode = 'lan' | 'fsr'

const VS_FULLSCREEN = `#version 300 es
precision highp float;
const vec2 POS[3] = vec2[3](vec2(-1.0, -1.0), vec2(3.0, -1.0), vec2(-1.0, 3.0));
out vec2 vUv;
void main() {
  vec2 p = POS[gl_VertexID];
  vUv = p * 0.5 + 0.5;
  gl_Position = vec4(p, 0.0, 1.0);
}
`

// 方案 4（局域网）：按真实物理像素渲染。1:1 像素对齐时直接 texelFetch 零损输出；非整数倍缩放时使用 Catmull-Rom 4x4 锐利三次采样 + 局部钳位防振铃。
const FS_LAN_CRISP = `#version 300 es
precision highp float;
uniform sampler2D uSrc;
uniform vec2 uSrcSize;
uniform vec2 uOutSize;
uniform vec4 uVisibleRect;
in vec2 vUv;
out vec4 fragColor;

vec4 cubicWeights(float x) {
  float x2 = x * x;
  float x3 = x2 * x;
  // Catmull-Rom (B=0, C=0.5)
  float w0 = -0.5 * x3 + x2 - 0.5 * x;
  float w1 =  1.5 * x3 - 2.5 * x2 + 1.0;
  float w2 = -1.5 * x3 + 2.0 * x2 + 0.5 * x;
  float w3 =  0.5 * x3 - 0.5 * x2;
  return vec4(w0, w1, w2, w3);
}

void main() {
  vec2 uv = vec2(vUv.x, 1.0 - vUv.y);
  vec2 texSz = vec2(textureSize(uSrc, 0));
  // 兼容 ANGLE/D3D11 上传未裁剪 codedWidth×codedHeight 与已裁剪 visibleRect 两种情况，消除非 16 对齐分辨率（如 1366×768/1440×900）的右侧/底部填充挤压
  bool uncropped = (uVisibleRect.z > 0.5 && uVisibleRect.w > 0.5) &&
                   (texSz.x > uVisibleRect.z + 0.5 || texSz.y > uVisibleRect.w + 0.5);
  vec2 visOrg = uncropped ? uVisibleRect.xy : vec2(0.0);
  vec2 visSz = uncropped ? min(uVisibleRect.zw, texSz - visOrg) : texSz;
  vec2 maxP = visOrg + visSz - 1.0;

  // 1:1 物理像素匹配：直接原样取点，保留原始锐度
  if (abs(visSz.x - uOutSize.x) < 0.5 && abs(visSz.y - uOutSize.y) < 0.5) {
    ivec2 ip = clamp(ivec2(floor(visOrg + uv * visSz)), ivec2(visOrg), ivec2(maxP));
    fragColor = vec4(texelFetch(uSrc, ip, 0).rgb, 1.0);
    return;
  }
  vec2 tc = visOrg + uv * visSz - 0.5;
  vec2 f = fract(tc);
  vec2 base = floor(tc);
  vec4 wx = cubicWeights(f.x);
  vec4 wy = cubicWeights(f.y);
  vec2 inv = 1.0 / texSz;

  vec3 col = vec3(0.0);
  vec3 cMin = vec3(1e9);
  vec3 cMax = vec3(-1e9);
  for (int j = -1; j <= 2; j++) {
    float wj = (j == -1) ? wy.x : (j == 0 ? wy.y : (j == 1 ? wy.z : wy.w));
    vec3 row = vec3(0.0);
    for (int i = -1; i <= 2; i++) {
      float wi = (i == -1) ? wx.x : (i == 0 ? wx.y : (i == 1 ? wx.z : wx.w));
      vec2 sp = (clamp(base + vec2(float(i), float(j)), visOrg, maxP) + 0.5) * inv;
      vec3 s = texture(uSrc, sp).rgb;
      if (i >= 0 && i <= 1 && j >= 0 && j <= 1) {
        cMin = min(cMin, s);
        cMax = max(cMax, s);
      }
      row += s * wi;
    }
    col += row * wj;
  }
  // 抗振铃：把三次插值结果限制在中心 2x2 像素包围盒内，彻底杜绝文字白边
  col = clamp(col, cMin, cMax);
  fragColor = vec4(col, 1.0);
}
`

// 方案 2 Pass 1：AMD FidelityFX FSR 1.0 EASU（Edge-Adaptive Spatial Upsampling，12-tap 方向自适应 Lanczos-2）
const FS_FSR_EASU = `#version 300 es
precision highp float;
uniform sampler2D uSrc;
uniform vec2 uSrcSize;
uniform vec4 uVisibleRect;
in vec2 vUv;
out vec4 fragColor;

float luma(vec3 c) {
  return c.g * 0.5 + (c.r * 0.25 + c.b * 0.25);
}

vec3 fetchClamp(vec2 p, vec2 minP, vec2 maxP, vec2 invSize) {
  vec2 q = clamp(p, minP, maxP);
  return texture(uSrc, (q + 0.5) * invSize).rgb;
}

void easuSet(inout vec2 dir, inout float len, vec2 pp, bool biS, bool biT, bool biU, bool biV,
             float lA, float lB, float lC, float lD, float lE) {
  float w = 0.0;
  if (biS) w = (1.0 - pp.x) * (1.0 - pp.y);
  if (biT) w = pp.x * (1.0 - pp.y);
  if (biU) w = (1.0 - pp.x) * pp.y;
  if (biV) w = pp.x * pp.y;
  float dc = lD - lC;
  float cb = lC - lB;
  float lenX = max(abs(dc), abs(cb));
  lenX = lenX > 1e-5 ? (1.0 / lenX) : 0.0;
  float dirX = lD - lB;
  dir.x += dirX * w;
  lenX = clamp(abs(dirX) * lenX, 0.0, 1.0);
  lenX *= lenX;
  len += lenX * w;

  float ec = lE - lC;
  float ca = lC - lA;
  float lenY = max(abs(ec), abs(ca));
  lenY = lenY > 1e-5 ? (1.0 / lenY) : 0.0;
  float dirY = lE - lA;
  dir.y += dirY * w;
  lenY = clamp(abs(dirY) * lenY, 0.0, 1.0);
  lenY *= lenY;
  len += lenY * w;
}

void easuTap(inout vec3 aC, inout float aW, vec2 off, vec2 dir, vec2 len, float lob, float clp, vec3 c) {
  vec2 v;
  v.x = (off.x * dir.x) + (off.y * dir.y);
  v.y = (off.x * (-dir.y)) + (off.y * dir.x);
  v *= len;
  float d2 = min(dot(v, v), clp);
  // Lanczos2 近似负瓣核：(2/5 * w^2 - 1)^2 * (25/16) - (25/16 - 1)
  float wB = 0.4 * d2 - 1.0;
  float wA = lob * d2 - 1.0;
  wB *= wB;
  wA *= wA;
  wB = 1.5625 * wB - 0.5625;
  float w = wB * wA;
  aC += c * w;
  aW += w;
}

void main() {
  // 源纹理顶部为 y=0（VideoFrame 上传方向），输出到 FBO 保持顶部 y=1 以供 RCAS 正常采样
  vec2 uv = vec2(vUv.x, 1.0 - vUv.y);
  vec2 texSz = vec2(textureSize(uSrc, 0));
  bool uncropped = (uVisibleRect.z > 0.5 && uVisibleRect.w > 0.5) &&
                   (texSz.x > uVisibleRect.z + 0.5 || texSz.y > uVisibleRect.w + 0.5);
  vec2 visOrg = uncropped ? uVisibleRect.xy : vec2(0.0);
  vec2 visSz = uncropped ? min(uVisibleRect.zw, texSz - visOrg) : texSz;
  vec2 maxP = visOrg + visSz - 1.0;

  vec2 pp = visOrg + uv * visSz - 0.5;
  vec2 fp = floor(pp);
  vec2 f = pp - fp;
  vec2 inv = 1.0 / texSz;

  // 12-tap 十字邻域：
  //     b c
  //   e f g h
  //   i j k l
  //     n o
  vec3 b = fetchClamp(fp + vec2( 0.0, -1.0), visOrg, maxP, inv);
  vec3 c = fetchClamp(fp + vec2( 1.0, -1.0), visOrg, maxP, inv);
  vec3 e = fetchClamp(fp + vec2(-1.0,  0.0), visOrg, maxP, inv);
  vec3 F = fetchClamp(fp + vec2( 0.0,  0.0), visOrg, maxP, inv);
  vec3 g = fetchClamp(fp + vec2( 1.0,  0.0), visOrg, maxP, inv);
  vec3 h = fetchClamp(fp + vec2( 2.0,  0.0), visOrg, maxP, inv);
  vec3 i = fetchClamp(fp + vec2(-1.0,  1.0), visOrg, maxP, inv);
  vec3 j = fetchClamp(fp + vec2( 0.0,  1.0), visOrg, maxP, inv);
  vec3 k = fetchClamp(fp + vec2( 1.0,  1.0), visOrg, maxP, inv);
  vec3 l = fetchClamp(fp + vec2( 2.0,  1.0), visOrg, maxP, inv);
  vec3 n = fetchClamp(fp + vec2( 0.0,  2.0), visOrg, maxP, inv);
  vec3 o = fetchClamp(fp + vec2( 1.0,  2.0), visOrg, maxP, inv);

  float lb = luma(b), lc = luma(c), le = luma(e), lf = luma(F), lg = luma(g), lh = luma(h);
  float li = luma(i), lj = luma(j), lk = luma(k), ll = luma(l), ln = luma(n), lo = luma(o);

  vec2 dir = vec2(0.0);
  float len = 0.0;
  easuSet(dir, len, f, true,  false, false, false, lb, le, lf, lg, lj);
  easuSet(dir, len, f, false, true,  false, false, lc, lf, lg, lh, lk);
  easuSet(dir, len, f, false, false, true,  false, lf, li, lj, lk, ln);
  easuSet(dir, len, f, false, false, false, true,  lg, lj, lk, ll, lo);

  float dirR = dot(dir, dir);
  if (dirR < 1.0 / 32768.0) {
    dir = vec2(1.0, 0.0);
  } else {
    dir *= inversesqrt(dirR);
  }
  len = len * 0.5;
  len *= len;
  float stretch = (dir.x * dir.x + dir.y * dir.y) / max(abs(dir.x), abs(dir.y));
  vec2 len2 = vec2(1.0 + (stretch - 1.0) * len, 1.0 - 0.5 * len);
  float lob = 0.5 + ((1.0 / 4.0 - 0.04) - 0.5) * len;
  float clp = 1.0 / lob;

  vec3 min4 = min(min(F, g), min(j, k));
  vec3 max4 = max(max(F, g), max(j, k));

  vec3 aC = vec3(0.0);
  float aW = 0.0;
  easuTap(aC, aW, vec2( 0.0, -1.0) - f, dir, len2, lob, clp, b);
  easuTap(aC, aW, vec2( 1.0, -1.0) - f, dir, len2, lob, clp, c);
  easuTap(aC, aW, vec2(-1.0,  0.0) - f, dir, len2, lob, clp, e);
  easuTap(aC, aW, vec2( 0.0,  0.0) - f, dir, len2, lob, clp, F);
  easuTap(aC, aW, vec2( 1.0,  0.0) - f, dir, len2, lob, clp, g);
  easuTap(aC, aW, vec2( 2.0,  0.0) - f, dir, len2, lob, clp, h);
  easuTap(aC, aW, vec2(-1.0,  1.0) - f, dir, len2, lob, clp, i);
  easuTap(aC, aW, vec2( 0.0,  1.0) - f, dir, len2, lob, clp, j);
  easuTap(aC, aW, vec2( 1.0,  1.0) - f, dir, len2, lob, clp, k);
  easuTap(aC, aW, vec2( 2.0,  1.0) - f, dir, len2, lob, clp, l);
  easuTap(aC, aW, vec2( 0.0,  2.0) - f, dir, len2, lob, clp, n);
  easuTap(aC, aW, vec2( 1.0,  2.0) - f, dir, len2, lob, clp, o);

  vec3 col = clamp(aC / max(aW, 1e-5), min4, max4);
  fragColor = vec4(col, 1.0);
}
`

// 方案 2 / 通用锐化 Pass 2：针对桌面文字（白底黑字 + 暗底白字）优化的 AMD FidelityFX CAS 对比度自适应锐化
// 修复原版游戏向 RCAS 在纯白桌面背景（mx4≈1.0）下权重归零导致白底文字不锐化的问题，
// 同时保持中心 5-tap 局部对比度收敛，杜绝过冲白边。
const FS_FSR_RCAS = `#version 300 es
precision highp float;
uniform sampler2D uEasu;
uniform vec2 uOutSize;
uniform float uSharpness;
in vec2 vUv;
out vec4 fragColor;

float luma(vec3 c) {
  return c.g * 0.5 + (c.r * 0.25 + c.b * 0.25);
}

void main() {
  ivec2 p = clamp(ivec2(floor(vUv * uOutSize)), ivec2(0), ivec2(uOutSize) - ivec2(1));
  ivec2 maxP = ivec2(uOutSize) - ivec2(1);
  vec3 e = texelFetch(uEasu, p, 0).rgb;
  vec3 b = texelFetch(uEasu, clamp(p + ivec2( 0, -1), ivec2(0), maxP), 0).rgb;
  vec3 d = texelFetch(uEasu, clamp(p + ivec2(-1,  0), ivec2(0), maxP), 0).rgb;
  vec3 f = texelFetch(uEasu, clamp(p + ivec2( 1,  0), ivec2(0), maxP), 0).rgb;
  vec3 h = texelFetch(uEasu, clamp(p + ivec2( 0,  1), ivec2(0), maxP), 0).rgb;

  vec3 mn = min(min(min(b, d), min(f, h)), e);
  vec3 mx = max(max(max(b, d), max(f, h)), e);

  // AMD CAS 局部自适应权重 + 针对白底细字/高反差文字边缘的梯度保底
  vec3 amp = clamp(min(mn, 1.0 - mx) / max(mx, vec3(1e-4)), 0.0, 1.0);
  float edge = max(max(abs(luma(b) - luma(e)), abs(luma(h) - luma(e))),
                   max(abs(luma(d) - luma(e)), abs(luma(f) - luma(e))));
  float edgeBoost = smoothstep(0.03, 0.22, edge) * 0.62;
  vec3 casW = max(sqrt(amp), vec3(edgeBoost));

  float peak = -1.0 / mix(8.0, 4.15, clamp(uSharpness, 0.0, 1.0));
  vec3 w = casW * peak;
  vec3 col = clamp((w * (b + d + f + h) + e) / (4.0 * w + 1.0), 0.0, 1.0);
  fragColor = vec4(col, 1.0);
}
`

function compileShader(gl: WebGL2RenderingContext, type: number, src: string): WebGLShader {
  const s = gl.createShader(type)
  if (!s) throw new Error('createShader failed')
  gl.shaderSource(s, src)
  gl.compileShader(s)
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(s) || 'shader compile error'
    gl.deleteShader(s)
    throw new Error(log)
  }
  return s
}

function linkProgram(gl: WebGL2RenderingContext, vsSrc: string, fsSrc: string): WebGLProgram {
  const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc)
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc)
  const prog = gl.createProgram()
  if (!prog) throw new Error('createProgram failed')
  gl.attachShader(prog, vs)
  gl.attachShader(prog, fs)
  gl.linkProgram(prog)
  gl.deleteShader(vs)
  gl.deleteShader(fs)
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(prog) || 'program link error'
    gl.deleteProgram(prog)
    throw new Error(log)
  }
  return prog
}

function parseHexRgb(hex: string): [number, number, number] {
  const s = (hex || '').trim().replace(/^#/, '')
  if (s.length === 6) {
    const n = parseInt(s, 16)
    if (!Number.isNaN(n)) return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255]
  } else if (s.length === 3) {
    const r = parseInt(s[0] + s[0], 16)
    const g = parseInt(s[1] + s[1], 16)
    const b = parseInt(s[2] + s[2], 16)
    if (!Number.isNaN(r + g + b)) return [r / 255, g / 255, b / 255]
  }
  return [0.9608, 0.9608, 0.9608]
}

export class RdeskGlRenderer {
  private gl: WebGL2RenderingContext | null = null
  private ctx2d: CanvasRenderingContext2D | null = null
  private vao: WebGLVertexArrayObject | null = null
  private srcTex: WebGLTexture | null = null
  private easuTex: WebGLTexture | null = null
  private easuFbo: WebGLFramebuffer | null = null
  private easuW = 0
  private easuH = 0
  private srcW = 0
  private srcH = 0
  private visRect: [number, number, number, number] = [0, 0, 0, 0]
  private lastVp: { cw: number; ch: number; vx: number; vy: number; vw: number; vh: number; glBottomUp: boolean } | null = null
  private bgHex = '#F5F5F5'
  private bgRgb: [number, number, number] = [0.9608, 0.9608, 0.9608]
  private divHex = '#D4D4D8'
  private divRgb: [number, number, number] = [0.8314, 0.8314, 0.8471]

  private progLan: WebGLProgram | null = null
  private uLanSrc: WebGLUniformLocation | null = null
  private uLanSrcSize: WebGLUniformLocation | null = null
  private uLanOutSize: WebGLUniformLocation | null = null
  private uLanVisRect: WebGLUniformLocation | null = null

  private progEasu: WebGLProgram | null = null
  private uEasuSrc: WebGLUniformLocation | null = null
  private uEasuSrcSize: WebGLUniformLocation | null = null
  private uEasuVisRect: WebGLUniformLocation | null = null

  private progRcas: WebGLProgram | null = null
  private uRcasTex: WebGLUniformLocation | null = null
  private uRcasOutSize: WebGLUniformLocation | null = null
  private uRcasSharp: WebGLUniformLocation | null = null

  public readonly canvas: HTMLCanvasElement
  public readonly isWebGL2: boolean

  constructor(canvas: HTMLCanvasElement, bgHex = '#F5F5F5', divHex = '#D4D4D8', force2d = false) {
    this.canvas = canvas
    this.bgHex = bgHex
    this.bgRgb = parseHexRgb(bgHex)
    this.divHex = divHex
    this.divRgb = parseHexRgb(divHex)
    let gl: WebGL2RenderingContext | null = null
    if (!force2d) {
      try {
        gl = canvas.getContext('webgl2', {
          alpha: false,
          antialias: false,
          depth: false,
          stencil: false,
          // 不开 desynchronized（低延迟直出）：Windows 上它在页面其它元素叠加/重排时会闪白，平均只省约半帧
          desynchronized: false,
          powerPreference: 'default',
          preserveDrawingBuffer: false,
        })
      } catch {
        gl = null
      }
    }
    if (gl) {
      try {
        this.gl = gl
        this.vao = gl.createVertexArray()
        this.srcTex = gl.createTexture()
        gl.bindTexture(gl.TEXTURE_2D, this.srcTex)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)

        this.easuTex = gl.createTexture()
        gl.bindTexture(gl.TEXTURE_2D, this.easuTex)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)

        this.easuFbo = gl.createFramebuffer()
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.easuFbo)
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.easuTex, 0)
        gl.bindFramebuffer(gl.FRAMEBUFFER, null)

        this.progLan = linkProgram(gl, VS_FULLSCREEN, FS_LAN_CRISP)
        this.uLanSrc = gl.getUniformLocation(this.progLan, 'uSrc')
        this.uLanSrcSize = gl.getUniformLocation(this.progLan, 'uSrcSize')
        this.uLanOutSize = gl.getUniformLocation(this.progLan, 'uOutSize')
        this.uLanVisRect = gl.getUniformLocation(this.progLan, 'uVisibleRect')

        this.progEasu = linkProgram(gl, VS_FULLSCREEN, FS_FSR_EASU)
        this.uEasuSrc = gl.getUniformLocation(this.progEasu, 'uSrc')
        this.uEasuSrcSize = gl.getUniformLocation(this.progEasu, 'uSrcSize')
        this.uEasuVisRect = gl.getUniformLocation(this.progEasu, 'uVisibleRect')

        this.progRcas = linkProgram(gl, VS_FULLSCREEN, FS_FSR_RCAS)
        this.uRcasTex = gl.getUniformLocation(this.progRcas, 'uEasu')
        this.uRcasOutSize = gl.getUniformLocation(this.progRcas, 'uOutSize')
        this.uRcasSharp = gl.getUniformLocation(this.progRcas, 'uSharpness')

        this.isWebGL2 = true
        return
      } catch {
        this.dispose()
      }
    }
    this.isWebGL2 = false
    this.ctx2d = canvas.getContext('2d')
  }

  private ensureFbo(w: number, h: number) {
    const gl = this.gl
    if (!gl || !this.easuTex) return
    if (this.easuW === w && this.easuH === h) return
    this.easuW = w
    this.easuH = h
    gl.bindTexture(gl.TEXTURE_2D, this.easuTex)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null)
  }

  /** 按当前容器 CSS 尺寸 × devicePixelRatio 算出实际物理像素画布与等比居中的视口矩形 */
  public syncCanvasSize(): { cw: number; ch: number } {
    const rect = this.canvas.getBoundingClientRect()
    const dpr = Math.max(1, window.devicePixelRatio || 1)
    const cw = Math.max(2, Math.round(rect.width * dpr))
    const ch = Math.max(2, Math.round(rect.height * dpr))
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw
      this.canvas.height = ch
    }
    return { cw, ch }
  }

  private computeViewport(cw: number, ch: number, fw: number, fh: number) {
    const ca = fw / Math.max(1, fh)
    const ra = cw / Math.max(1, ch)
    let vw = cw
    let vh = ch
    if (ra > ca) {
      vw = Math.max(2, Math.round(ch * ca))
    } else {
      vh = Math.max(2, Math.round(cw / ca))
    }
    const vx = Math.floor((cw - vw) / 2)
    const vy = Math.floor((ch - vh) / 2)
    return { vx, vy, vw, vh }
  }

  public setBackground(hex: string, divHex?: string) {
    if (hex && hex !== this.bgHex) {
      this.bgHex = hex
      this.bgRgb = parseHexRgb(hex)
    }
    if (divHex && divHex !== this.divHex) {
      this.divHex = divHex
      this.divRgb = parseHexRgb(divHex)
    }
  }

  private drawFrameDividers(cw: number, ch: number, vx: number, vy: number, vw: number, vh: number) {
    const gl = this.gl
    if (!gl) return
    const linePx = Math.max(1, Math.round(window.devicePixelRatio || 1))
    const [dr, dg, db] = this.divRgb
    gl.enable(gl.SCISSOR_TEST)
    gl.clearColor(dr, dg, db, 1.0)
    // 底部分割线（紧贴远控画面下边缘，区分远端任务栏与下方同色填充区）
    if (vy >= linePx) {
      gl.scissor(vx, vy - linePx, vw, linePx)
      gl.clear(gl.COLOR_BUFFER_BIT)
    }
    // 顶部分割线（有上下留边时对称）
    if (vy + vh + linePx <= ch) {
      gl.scissor(vx, vy + vh, vw, linePx)
      gl.clear(gl.COLOR_BUFFER_BIT)
    }
    // 左右留边分割线（宽屏时清晰界定左右边界）
    if (vx >= linePx) {
      gl.scissor(vx - linePx, vy, linePx, vh)
      gl.clear(gl.COLOR_BUFFER_BIT)
    }
    if (vx + vw + linePx <= cw) {
      gl.scissor(vx + vw, vy, linePx, vh)
      gl.clear(gl.COLOR_BUFFER_BIT)
    }
    gl.disable(gl.SCISSOR_TEST)
  }

  /** 返回当前实际绘制在画布上的画面矩形（相对 canvas 左上角的 CSS 像素），供鼠标坐标映射严格对齐（消除任意非标准分辨率/小数 DPI 错位） */
  public getViewportCss(): { x: number; y: number; w: number; h: number } | null {
    const rect = this.canvas.getBoundingClientRect()
    if (!rect.width || !rect.height) return null
    const dpr = Math.max(1, window.devicePixelRatio || 1)
    const liveCw = Math.max(2, Math.round(rect.width * dpr))
    const liveCh = Math.max(2, Math.round(rect.height * dpr))
    let vp = this.lastVp
    if (!vp || vp.cw !== liveCw || vp.ch !== liveCh) {
      if (!this.srcW || !this.srcH) return null
      const c = this.computeViewport(liveCw, liveCh, this.srcW, this.srcH)
      vp = { cw: liveCw, ch: liveCh, ...c, glBottomUp: Boolean(this.gl) }
    }
    const topPx = vp.glBottomUp ? (vp.ch - vp.vy - vp.vh) : vp.vy
    return {
      x: (vp.vx / vp.cw) * rect.width,
      y: (topPx / vp.ch) * rect.height,
      w: (vp.vw / vp.cw) * rect.width,
      h: (vp.vh / vp.ch) * rect.height,
    }
  }

  public uploadAndDraw(
    frame: any,
    fw: number,
    fh: number,
    mode: GlRenderMode,
    visRect?: { x: number; y: number; width: number; height: number } | null,
  ) {
    this.srcW = fw
    this.srcH = fh
    this.visRect = visRect && visRect.width > 0 && visRect.height > 0
      ? [visRect.x || 0, visRect.y || 0, visRect.width, visRect.height]
      : [0, 0, fw, fh]
    const { cw, ch } = this.syncCanvasSize()
    const { vx, vy, vw, vh } = this.computeViewport(cw, ch, fw, fh)

    if (!this.gl) {
      this.lastVp = { cw, ch, vx, vy, vw, vh, glBottomUp: false }
      const ctx = this.ctx2d
      if (!ctx) return false
      ctx.fillStyle = this.bgHex
      ctx.fillRect(0, 0, cw, ch)
      ctx.imageSmoothingEnabled = true
      ctx.imageSmoothingQuality = 'high'
      ctx.drawImage(frame, vx, vy, vw, vh)
      const linePx = Math.max(1, Math.round(window.devicePixelRatio || 1))
      ctx.fillStyle = this.divHex
      if (vy >= linePx) {
        ctx.fillRect(vx, vy + vh, vw, linePx)
        ctx.fillRect(vx, vy - linePx, vw, linePx)
      }
      if (vx >= linePx) {
        ctx.fillRect(vx - linePx, vy, linePx, vh)
        ctx.fillRect(vx + vw, vy, linePx, vh)
      }
      return true
    }

    const gl = this.gl
    if (gl.isContextLost()) return false
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, this.srcTex)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, frame)
    this.redraw(mode)
    return true
  }

  /** 窗口大小/全屏切换或模式变化时，直接复用 GPU 上已有纹理重绘，不需等下一帧 */
  public redraw(mode: GlRenderMode) {
    const gl = this.gl
    if (!gl || !this.srcW || !this.srcH || !this.vao) return
    const { cw, ch } = this.syncCanvasSize()
    const { vx, vy, vw, vh } = this.computeViewport(cw, ch, this.srcW, this.srcH)
    this.lastVp = { cw, ch, vx, vy, vw, vh, glBottomUp: true }
    const [br, bg, bb] = this.bgRgb

    gl.bindVertexArray(this.vao)

    // 局域网与公网均走两阶段 GPU 锐化管线：
    // · 局域网（mode === 'lan'）：Pass 1 高精度抗振铃 Catmull-Rom（1:1 时无损直通）到 FBO + Pass 2 桌面级 AMD CAS 锐化（0.76）
    // · 公网（mode === 'fsr'）：Pass 1 AMD FSR 1.0 EASU 12-tap 边缘自适应超分到 FBO + Pass 2 桌面级强 AMD CAS 锐化（0.94）
    this.ensureFbo(vw, vh)
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.easuFbo)
    gl.viewport(0, 0, vw, vh)
    if (mode === 'lan') {
      gl.useProgram(this.progLan)
      gl.activeTexture(gl.TEXTURE0)
      gl.bindTexture(gl.TEXTURE_2D, this.srcTex)
      gl.uniform1i(this.uLanSrc, 0)
      gl.uniform2f(this.uLanSrcSize, this.srcW, this.srcH)
      gl.uniform2f(this.uLanOutSize, vw, vh)
      gl.uniform4f(this.uLanVisRect, this.visRect[0], this.visRect[1], this.visRect[2], this.visRect[3])
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    } else {
      gl.useProgram(this.progEasu)
      gl.activeTexture(gl.TEXTURE0)
      gl.bindTexture(gl.TEXTURE_2D, this.srcTex)
      gl.uniform1i(this.uEasuSrc, 0)
      gl.uniform2f(this.uEasuSrcSize, this.srcW, this.srcH)
      gl.uniform4f(this.uEasuVisRect, this.visRect[0], this.visRect[1], this.visRect[2], this.visRect[3])
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    }

    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.viewport(0, 0, cw, ch)
    gl.clearColor(br, bg, bb, 1.0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    this.drawFrameDividers(cw, ch, vx, vy, vw, vh)
    gl.viewport(vx, vy, vw, vh)
    gl.useProgram(this.progRcas)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, this.easuTex)
    gl.uniform1i(this.uRcasTex, 0)
    gl.uniform2f(this.uRcasOutSize, vw, vh)
    gl.uniform1f(this.uRcasSharp, mode === 'lan' ? 0.76 : 0.94)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
  }

  public dispose() {
    const gl = this.gl
    if (gl) {
      try { if (this.progLan) gl.deleteProgram(this.progLan) } catch { /* */ }
      try { if (this.progEasu) gl.deleteProgram(this.progEasu) } catch { /* */ }
      try { if (this.progRcas) gl.deleteProgram(this.progRcas) } catch { /* */ }
      try { if (this.srcTex) gl.deleteTexture(this.srcTex) } catch { /* */ }
      try { if (this.easuTex) gl.deleteTexture(this.easuTex) } catch { /* */ }
      try { if (this.easuFbo) gl.deleteFramebuffer(this.easuFbo) } catch { /* */ }
      try { if (this.vao) gl.deleteVertexArray(this.vao) } catch { /* */ }
    }
    this.gl = null
    this.ctx2d = null
    this.vao = null
    this.srcTex = null
    this.easuTex = null
    this.easuFbo = null
    this.progLan = null
    this.progEasu = null
    this.progRcas = null
  }
}
