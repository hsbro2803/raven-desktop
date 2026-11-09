/* ============ Фон «жидкий блоб» ============
   Порт fluid_blob.frag из DeepSeek-apk (GLSL ES 100 → WebGL1 как есть),
   палитра перекрашена под Raven: тёмный графит + оранж/янтарь. */
"use strict";

const BLOB_FRAG = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

uniform vec4 color1;
uniform vec4 color2;
uniform vec4 color3;
uniform vec2 resolution;
uniform vec2 offset;
uniform float time;
uniform float pixelRatio;
uniform float scale;
uniform float rotation;
uniform float colorCount;
uniform float grain;
uniform float proportion;
uniform float softness;
uniform float shape;
uniform float shapeScale;
uniform float distortion;
uniform float swirl;
uniform float swirlIterations;

const float PT_TWO_PI = 6.28318530718;
const float PT_PI = 3.14159265359;

vec2 pt_rotate(vec2 uv, float th) {
    return mat2(cos(th), sin(th), -sin(th), cos(th)) * uv;
}

float pt_random(vec2 st) {
    return fract(sin(dot(st, vec2(12.9898, 78.233))) * 43758.5453123);
}

float pt_noise(vec2 st) {
    vec2 i = floor(st);
    vec2 f = fract(st);
    float a = pt_random(i);
    float b = pt_random(i + vec2(1.0, 0.0));
    float c = pt_random(i + vec2(0.0, 1.0));
    float d = pt_random(i + vec2(1.0, 1.0));
    vec2 u = f * f * (3.0 - 2.0 * f);
    float x1 = mix(a, b, u.x);
    float x2 = mix(c, d, u.x);
    return mix(x1, x2, u.y);
}

vec3 pt_blendMulti(float mixer, float soft) {
    float e = 0.35 * (1.0 - soft);
    vec3 col = color1.rgb;
    if (colorCount > 1.5) {
        float r1 = smoothstep(e, 0.7 - e, mixer);
        col = mix(col, color2.rgb, r1);
    }
    if (colorCount > 2.5) {
        float r2 = smoothstep(0.3 + e, 1.0 - e, mixer);
        col = mix(col, color3.rgb, r2);
    }
    return col;
}

void main() {
    vec2 fragCoord = gl_FragCoord.xy;
    vec2 uv = fragCoord / resolution;

    float t = 0.5 * time;
    float noise_scale = 0.0005 + 0.006 * scale;

    uv -= 0.5;
    uv *= (noise_scale * resolution);
    uv = pt_rotate(uv, rotation * 0.5 * PT_PI);
    uv /= pixelRatio;
    uv += 0.5;
    uv += offset;

    float n1 = pt_noise(uv + t);
    float n2 = pt_noise(uv * 2.0 - t);
    float angle = n1 * PT_TWO_PI;
    uv += (4.0 * distortion * n2) * vec2(cos(angle), sin(angle));

    float sw = clamp(swirl, 0.0, 2.0);
    if (sw > 0.0) {
        float iterations = ceil(clamp(swirlIterations, 1.0, 10.0));
        for (int i = 1; i <= 10; i++) {
            float fi = float(i);
            if (fi > iterations) { break; }
            float k = sw / fi;
            uv.x += k * cos(t + fi * 1.5 * uv.y);
            uv.y += k * cos(t + fi * uv.x);
        }
    }

    float prop = clamp(proportion, 0.0, 1.0);
    float propD = prop - 0.5;
    float propBias = 0.48 * sign(propD) * sqrt(abs(propD));
    float shapeVal = 0.0;
    float mixer = 0.0;
    if (shape < 0.5) {
        vec2 checks_shape_uv = uv * (0.5 + 3.5 * shapeScale);
        shapeVal = 0.5 + 0.5 * sin(checks_shape_uv.x) * cos(checks_shape_uv.y);
        mixer = shapeVal + propBias;
    } else if (shape < 1.5) {
        vec2 stripes_shape_uv = uv * (0.25 + 3.0 * shapeScale);
        float f = fract(stripes_shape_uv.y);
        shapeVal = smoothstep(0.0, 0.55, f) * smoothstep(1.0, 0.45, f);
        mixer = shapeVal + propBias;
    } else {
        float sh = 1.0 - uv.y;
        sh -= 0.5;
        sh /= (noise_scale * resolution.y);
        sh += 0.5;
        float shape_scaling = 0.2 * (1.0 - shapeScale);
        shapeVal = smoothstep(0.45 - shape_scaling, 0.55 + shape_scaling, sh + 0.3 * propD);
        mixer = shapeVal;
    }

    vec3 col = pt_blendMulti(mixer, clamp(softness, 0.0, 1.0));

    if (grain > 0.0) {
        float g = pt_random(fragCoord + vec2(time * 100.0));
        col += (g - 0.5) * grain;
    }

    // Raven: приглушаем к тёмному, чтобы текст читался
    col = mix(col, col * 0.34, 0.72);
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}
`;

const BLOB_VERT = `
attribute vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }
`;

window.BgBlob = (function () {
  let gl = null, raf = 0, started = false, uni = {};
  let resize = null;

  function compile(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(s));
    }
    return s;
  }

  function start(canvas) {
    if (started) return;
    try {
      gl = canvas.getContext("webgl", { antialias: false, alpha: false });
      if (!gl) throw new Error("no webgl");
      const prog = gl.createProgram();
      gl.attachShader(prog, compile(gl.VERTEX_SHADER, BLOB_VERT));
      gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, BLOB_FRAG));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(prog));
      }
      gl.useProgram(prog);

      const buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(prog, "aPos");
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

      ["color1", "color2", "color3", "resolution", "offset", "time", "pixelRatio",
        "scale", "rotation", "colorCount", "grain", "proportion", "softness",
        "shape", "shapeScale", "distortion", "swirl", "swirlIterations"]
        .forEach((n) => (uni[n] = gl.getUniformLocation(prog, n)));

      // палитра Raven (тёмный янтарь → оранж → песок)
      gl.uniform4f(uni.color1, 0.09, 0.07, 0.05, 1.0);
      gl.uniform4f(uni.color2, 0.34, 0.14, 0.05, 1.0);
      gl.uniform4f(uni.color3, 0.62, 0.26, 0.09, 1.0);
      gl.uniform2f(uni.offset, 0.0, 0.0);
      gl.uniform1f(uni.pixelRatio, 1.0);
      gl.uniform1f(uni.scale, 0.42);
      gl.uniform1f(uni.rotation, 0.28);
      gl.uniform1f(uni.colorCount, 3.0);
      gl.uniform1f(uni.grain, 0.015);
      gl.uniform1f(uni.proportion, 0.5);
      gl.uniform1f(uni.softness, 0.85);
      gl.uniform1f(uni.shape, 0.0);
      gl.uniform1f(uni.shapeScale, 0.55);
      gl.uniform1f(uni.distortion, 0.45);
      gl.uniform1f(uni.swirl, 0.9);
      gl.uniform1f(uni.swirlIterations, 6.0);

      const resizeHandler = () => {
        canvas.width = innerWidth;
        canvas.height = innerHeight;
        gl.viewport(0, 0, canvas.width, canvas.height);
        gl.uniform2f(uni.resolution, canvas.width, canvas.height);
      };
      resize = resizeHandler;
      addEventListener("resize", resize);
      resize();

      const t0 = performance.now();
      (function frame() {
        gl.uniform1f(uni.time, (performance.now() - t0) / 1000);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        raf = requestAnimationFrame(frame);
      })();
      started = true;
    } catch (e) {
      // WebGL недоступен — остаёмся на частицах
      if (window.console) console.warn("blob off:", e.message);
    }
  }

  function stop() {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    started = false;
    if (resize) {
      removeEventListener("resize", resize);
      resize = null;
    }
    gl = null;
  }

  return { start, stop, get active() { return started; } };
})();
