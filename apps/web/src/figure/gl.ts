/** Draws the 3D figure (WebGL 2, no library). One drawing surface is shared by every figure
 *  on screen and copied into each one's own canvas, so a list of ten exercises doesn't ask
 *  the phone for ten.
 *
 *  The body is a set of soft parts (solid.ts). Each part's own little mesh is pushed onto the
 *  surface where all the parts melt together, in the vertex shader: the look of a sculpted
 *  body at the cost of a few thousand points, whatever the size on screen. */
import { MAX_PARTS, type Parts, type Thing } from './shapes'
import { unit, sub, cross, type V3 } from './lift'

export interface View {
  /** What the camera turns around and looks at. */
  centre: V3
  /** Half the height shown. */
  half: number
  yaw: number
  pitch: number
  /** What points up in the picture, when it isn't the room's up. */
  top?: V3
  dark: boolean
  /** Seen from near: more points, or the shade between arm and body gets ragged edges. */
  near?: boolean
  /** How far the figure has got over the floor; null when it stays where it is. */
  gone: number | null
}

const FIELD = `
#define N_MAX ${MAX_PARTS}
uniform highp vec4 uB[${MAX_PARTS * 3}];
uniform int uCount;
// The first of them are enough to cast shade.
uniform int uShade;
// Which parts each part melts into, as bits (solid.ts SEG).
const int JOINED[11] = int[11](0x0ab, 0x007, 0x006, 0x019, 0x018, 0x061, 0x260, 0x181, 0x580, 0x240, 0x500);
vec3 turn(vec4 q, vec3 v){ return v + 2.*cross(q.xyz, cross(q.xyz, v) + q.w*v); }
// Distance to one part and the way out of it.
vec4 part(int i, vec3 p){
  vec4 a=uB[i*3], b=uB[i*3+1], c=uB[i*3+2];
  if(c.z<0.){ vec3 pa=p-a.xyz, ba=b.xyz-a.xyz; float h=clamp(dot(pa,ba)/dot(ba,ba),0.,1.); vec3 d=pa-ba*h; float l=length(d)+1e-4; return vec4(d/l, l-mix(c.x,c.y,h)); }
  vec3 l=turn(vec4(-b.xyz,b.w), p-a.xyz); vec3 e=l/c.xyz, g=e/c.xyz; float k0=length(e), k1=length(g)+1e-5;
  return vec4(turn(b, g/k1), k0<.05 ? -min(c.x,min(c.y,c.z)) : k0*(k0-1.)/k1);
}
// The melted surface as part "seg" sees it.
vec4 melted(vec3 p, int seg){
  vec4 r=vec4(0.,1.,0.,1e5); int mask=JOINED[seg];
  for(int i=0;i<uCount;i++){
    if((mask>>int(uB[i*3+2].w)&1)==0) continue;
    vec4 d=part(i,p); float k=uB[i*3].w;
    float t=clamp(.5+.5*(r.w-d.w)/k,0.,1.);
    r=vec4(mix(r.xyz,d.xyz,t), mix(r.w,d.w,t)-k*t*(1.-t));
  }
  return r;
}
float nearest(vec3 p){ float r=1e5; for(int i=0;i<uShade;i++) r=min(r,part(i,p).w); return r; }
`

const VERTEX = `#version 300 es
precision highp float; precision highp int;
layout(location=0) in vec3 aP; layout(location=1) in vec3 aN;
uniform int uMode, uFirst; uniform mat4 uCam; uniform vec3 uKey;
uniform vec3 uAt, uX, uY, uZ, uSize;
out vec3 vP, vN; out vec4 vC;
${FIELD}
void light(vec3 p, vec3 n){
  float ao=0., w=1.;
  for(int k=1;k<4;k++){ float h=float(k)*3.6; ao+=max(0.,h-nearest(p+n*h))*w; w*=.66; }
  vC.x=clamp(1.-ao*.075,0.,1.);
  float s=1., q=4.;
  for(int k=0;k<7;k++){ float h=nearest(p+n*1.2+uKey*q); s=min(s,.5+.5*h/(q*.16)); q+=clamp(h,5.,16.); }
  s=clamp(s,0.,1.); vC.y=s*s*(3.-2.*s);
}
void main(){
  vec3 p, n; vC=vec4(1.,1.,0.,0.);
  if(uMode==0){
    int i=uFirst+gl_InstanceID; vec4 a=uB[i*3], b=uB[i*3+1], c=uB[i*3+2]; int seg=int(c.w);
    if(c.z<0.){
      vec3 z=normalize(b.xyz-a.xyz), x=normalize(abs(z.y)>.8?cross(z,vec3(1,0,0)):cross(z,vec3(0,1,0))), y=cross(z,x);
      // The middle of the mesh is the length of the limb, the ends its two caps.
      float v=aP.z*2., t=clamp(v*.75+.5,0.,1.); float up=v>.667?(v-.667)*3.:v<-.667?(v+.667)*3.:0.;
      float lat=up*1.5708; vec3 d=(x*aN.x+y*aN.y)*cos(lat)+z*sin(lat);
      p=mix(a.xyz,b.xyz,t)+d*mix(c.x,c.y,t);
    } else p=a.xyz+turn(b, aP.xyz*2.*c.xyz);
    vec4 r;
    for(int k=0;k<3;k++){ r=melted(p,seg); p-=r.xyz*r.w; }
    r=melted(p,seg); n=normalize(r.xyz); p-=n*r.w;
    float s=0., m=0., shoe=0.; int mask=JOINED[seg];
    for(int k=0;k<uCount;k++){ float w=uB[k*3+2].w; if((mask>>int(w)&1)==0) continue;
      float f=fract(w), e=exp(-max(part(k,p).w,-1.)/(f>.6?.35:1.9)); s+=e; if(f>.6) shoe+=e; else m+=e*f*2.5; }
    vC.z=m/s; vC.w=shoe/s;
    light(p,n);
  } else {
    vec3 l=aP*2.*uSize, ln=aN;
    if(uMode==2){ float r=uSize.x+uSize.y*aN.z; l=vec3(aP.xy*2.*r, uSize.y*aP.z*2.); ln=vec3(aP.xy*2.*aN.z, aP.z*2.); }
    p=uAt+uX*l.x+uY*l.y+uZ*l.z; n=normalize(uX*ln.x+uY*ln.y+uZ*ln.z);
    if(uMode==3){ n=vec3(0,1,0); float s=0.;
      for(int k=0;k<4;k++){ float h=2.+float(k*k)*4.; s+=max(0.,1.-max(0.,nearest(p+vec3(0,h,0)))/(h+3.))*(.42-.08*float(k)); }
      vC.x=s; } else light(p,n);
  }
  vP=p; vN=n; gl_Position=uCam*vec4(p,1.);
}`

const FRAGMENT = `#version 300 es
precision highp float; precision highp int;
in vec3 vP, vN; in vec4 vC; out vec4 o;
uniform int uMode, uLook; uniform vec3 uKey, uRim, uRim2, uEye, uAt; uniform float uDark, uAlpha, uGone, uMarks;
void main(){
  if(uMode==3){
    float far=1.-smoothstep(.6,1.,length(vP.xz-uAt.xz)/uAlpha), a=min(.62,vC.x)*far;
    // Marks across the path, which pass under a figure that goes somewhere.
    float d=abs(fract((vP.x+uGone)/44.)-.5)*44., s=uMarks*far*(1.-smoothstep(2.5,3.5,d))*(1.-smoothstep(26.,30.,abs(vP.z-uAt.z)))*mix(.42,.6,uDark)*(1.-a);
    o=vec4(mix(vec3(.05,.15,.20),vec3(0.),uDark)*a+mix(vec3(.05,.25,.32),vec3(.45,.85,.92),uDark)*s,a+s); return; }
  vec3 n=normalize(vN), r=normalize(vP-uEye); if(uMode==0&&dot(n,r)>.25) n=normalize(n-r*dot(n,r));
  vec3 al; float gloss, hard=60.;
  if(uMode==0){
    al=mix(vec3(.50,.565,.61),vec3(.23,.285,.32),uDark);
    al=mix(al, mix(vec3(.012,.25,.32),vec3(.02,.30,.355),uDark), smoothstep(.08,.92,vC.z));
    al=mix(al, mix(vec3(.05,.075,.095),vec3(.06,.08,.095),uDark), smoothstep(.35,.65,vC.w)); gloss=.16; hard=26.;
  } else if(uLook==1){ al=mix(vec3(.10,.135,.16),vec3(.075,.10,.12),uDark); gloss=.08; hard=14.; }
  else if(uLook==2){ al=vec3(.02,.24,.30); gloss=.2; }
  else { al=vec3(.085,.10,.115); gloss=.6; }
  float kd=clamp(dot(n,uKey)*.86+.14,0.,1.)*vC.y, sky=.5+.5*n.y;
  float edge=pow(1.-clamp(-dot(n,r),0.,1.),3.);
  // A flat side seen at a slant would catch the edge light all over and turn white.
  if(uMode==1) edge=min(edge,.08);
  vec3 L=vec3(1.62,1.54,1.45)*kd+vec3(.19,.26,.31)*(.4+.8*sky)*vC.x;
  vec3 c=al*L;
  c+=mix(vec3(.50,.68,.75),vec3(.42,1.02,1.14),uDark)*pow(clamp(dot(n,uRim),0.,1.),1.6)*(.2+1.6*edge)*vC.x*1.25;
  c+=vec3(.35,.42,.55)*pow(clamp(dot(n,uRim2),0.,1.),2.)*edge*.6*vC.x;
  c+=vec3(1.,.97,.92)*pow(clamp(dot(n,normalize(uKey-r)),0.,1.),hard)*vC.y*gloss;
  c*=.95; c=(c*(2.51*c+.03))/(c*(2.43*c+.59)+.14);
  o=vec4(pow(clamp(c,0.,1.),vec3(1./2.2)),1.)*uAlpha;
}`

interface Mesh { vao: WebGLVertexArrayObject; count: number }

/** A point of a soft part's mesh; the shader melts it into its neighbours. */
const soft = (u: number, v: number) => {
  const a = u * TAU, z = v * 2 - 1, lat = z * Math.PI / 2
  // Height is kept evenly spaced for limbs, so eggs get theirs from sin/cos of it.
  return [Math.cos(a) * Math.cos(lat) / 2, Math.sin(a) * Math.cos(lat) / 2, z / 2, Math.cos(a), Math.sin(a), 0]
}

/** A mesh from a grid: `at(u, v)` gives position and normal (six numbers). */
function grid(nu: number, nv: number, at: (u: number, v: number) => number[]): { data: number[]; index: number[] } {
  const data: number[] = [], index: number[] = []
  for (let y = 0; y <= nv; y++) for (let x = 0; x <= nu; x++) {
    data.push(...at(x / nu, y / nv))
    if (x < nu && y < nv) { const i = y * (nu + 1) + x; index.push(i, i + 1, i + nu + 1, i + 1, i + nu + 2, i + nu + 1) }
  }
  return { data, index }
}
const TAU = Math.PI * 2
const shapes = {
  // A ball of size 1; the normal carries the unit circle for limbs.
  body: () => grid(18, 14, soft),
  bodyNear: () => grid(26, 20, soft),
  // The same for fingers, too small to need as many points.
  small: () => grid(8, 8, soft),
  ball: () => grid(28, 18, (u, v) => {
    const a = u * TAU, lat = (v - 0.5) * Math.PI, n = [Math.cos(a) * Math.cos(lat), Math.sin(a) * Math.cos(lat), Math.sin(lat)]
    return [...n.map((x) => x / 2), ...n]
  }),
  // Straight sides, slightly rounded rims, flat ends.
  tube: () => {
    const line: [number, number, number, number][] = [[0, -1, 0, -1], [0.88, -1, 0, -1], [0.97, -0.985, 0.7, -0.7], [1, -0.94, 1, 0]]
    const rows = [...line, ...Array.from({ length: 7 }, (_, i) => [1, -0.7 + i * 1.4 / 6, 1, 0] as [number, number, number, number]), ...line.map(([r, z, a, b]) => [r, -z, a, -b] as [number, number, number, number]).reverse()]
    return grid(26, rows.length - 1, (u, v) => {
      const [r, z, nr, nz] = rows[Math.round(v * (rows.length - 1))], a = u * TAU
      return [Math.cos(a) * r / 2, Math.sin(a) * r / 2, z / 2, Math.cos(a) * nr, Math.sin(a) * nr, nz]
    })
  },
  // The shader builds the ring: a point of the big circle, and where round the tube.
  ring: () => grid(30, 10, (u, v) => {
    const a = u * TAU, b = v * TAU
    return [Math.cos(a) / 2, Math.sin(a) / 2, Math.sin(b) / 2, 0, 0, Math.cos(b)]
  }),
  box: () => {
    const out = { data: [] as number[], index: [] as number[] }
    for (let f = 0; f < 6; f++) {
      const s = f % 2 ? -1 : 1, ax = f >> 1
      const g = grid(6, 6, (u, v) => {
        // The faces' last strip bends into the edge, so edges catch the light.
        const e = (t: number) => (t === 0 ? -1 : t === 1 ? 1 : -0.94 + (t - 1 / 6) / (4 / 6) * 1.88)
        const a = e(u), b = e(v), p = [0, 0, 0], n = [0, 0, 0]
        p[ax] = s; p[(ax + 1) % 3] = a; p[(ax + 2) % 3] = b
        n[ax] = s; if (Math.abs(a) === 1) n[(ax + 1) % 3] = a; if (Math.abs(b) === 1) n[(ax + 2) % 3] = b
        return [...p.map((x) => x / 2), ...n]
      })
      const o = out.data.length / 6
      out.data.push(...g.data); out.index.push(...g.index.map((i) => i + o))
    }
    return out
  },
  floor: () => grid(32, 32, (u, v) => [u - 0.5, 0, v - 0.5, 0, 1, 0]),
}

const clamp = (x: number) => Math.min(1, Math.max(0, x))
const LOOK = { metal: 0, pad: 1, band: 2 }

export class Renderer {
  readonly canvas = document.createElement('canvas')
  private gl: WebGL2RenderingContext
  private program: WebGLProgram
  private where = new Map<string, WebGLUniformLocation | null>()
  private meshes = {} as Record<keyof typeof shapes, Mesh>
  lost = false

  constructor() {
    const gl = this.canvas.getContext('webgl2', { alpha: true, antialias: true, premultipliedAlpha: true })
    if (!gl) throw new Error('No WebGL 2 here')
    this.gl = gl
    this.canvas.addEventListener('webglcontextlost', () => { this.lost = true })
    const program = gl.createProgram()
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
      const s = gl.createShader(type)
      if (!s) throw new Error('No shader')
      gl.shaderSource(s, source); gl.compileShader(s); gl.attachShader(program, s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) ?? 'The shader does not compile')
    }
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) ?? 'The shader does not link')
    this.program = program
    for (const name of Object.keys(shapes) as (keyof typeof shapes)[]) this.meshes[name] = this.mesh(shapes[name]())
  }

  private mesh({ data, index }: { data: number[]; index: number[] }): Mesh {
    const gl = this.gl, vao = gl.createVertexArray()
    gl.bindVertexArray(vao)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW)
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0)
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12)
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(index), gl.STATIC_DRAW)
    return { vao, count: index.length }
  }
  private u(name: string) {
    if (!this.where.has(name)) this.where.set(name, this.gl.getUniformLocation(this.program, name))
    return this.where.get(name) ?? null
  }

  /** Wait for the drawing to be done, to time it. */
  finish(): void { this.gl.readPixels(0, 0, 1, 1, this.gl.RGBA, this.gl.UNSIGNED_BYTE, new Uint8Array(4)) }

  /** Draw one figure, `w` by `h` pixels, into the bottom left of the shared surface. */
  draw(w: number, h: number, parts: Parts, around: Thing[], view: View): void {
    const gl = this.gl, c = this.canvas
    if (c.width < w) c.width = w
    if (c.height < h) c.height = h
    gl.viewport(0, 0, w, h); gl.scissor(0, 0, w, h); gl.enable(gl.SCISSOR_TEST)
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    gl.useProgram(this.program)

    const { yaw, pitch, centre: at, half } = view, far = 620
    const fw: V3 = [Math.sin(yaw) * Math.cos(pitch), -Math.sin(pitch), -Math.cos(yaw) * Math.cos(pitch)]
    const rt = unit(cross(fw, view.top ?? [0, 1, 0])), up = cross(rt, fw)
    const eye: V3 = [at[0] - fw[0] * far, at[1] - fw[1] * far, at[2] - fw[2] * far]
    const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
    const f = far / half, fx = f * h / w, n = 250, z = 1100, A = (z + n) / (z - n), B = (-2 * z * n) / (z - n)
    const cam = [0, 1, 2].flatMap((i) => [rt[i] * fx, up[i] * f, fw[i] * A, fw[i]])
    cam.push(-dot(rt, eye) * fx, -dot(up, eye) * f, -dot(fw, eye) * A + B, -dot(fw, eye))
    gl.uniformMatrix4fv(this.u('uCam'), false, cam)
    // The lights stand with the viewer, so the figure is lit the same however it is turned.
    const beam = (r: number, u: number, d: number): V3 => unit([0, 1, 2].map((i) => rt[i] * r + up[i] * u + fw[i] * d) as V3)
    gl.uniform3fv(this.u('uKey'), beam(-0.62, 0.66, -0.55)); gl.uniform3fv(this.u('uRim'), beam(0.8, 0.42, 0.62)); gl.uniform3fv(this.u('uRim2'), beam(-0.85, 0.1, 0.75))
    gl.uniform3fv(this.u('uEye'), eye); gl.uniform1f(this.u('uDark'), view.dark ? 1 : 0); gl.uniform1f(this.u('uAlpha'), 1)
    gl.uniform4fv(this.u('uB'), parts.data); gl.uniform1i(this.u('uCount'), parts.count); gl.uniform1i(this.u('uShade'), parts.shade)

    const mesh = (name: keyof typeof shapes, mode: number, count = 1) => {
      gl.uniform1i(this.u('uMode'), mode); gl.bindVertexArray(this.meshes[name].vao)
      gl.drawElementsInstanced(gl.TRIANGLES, this.meshes[name].count, gl.UNSIGNED_SHORT, 0, count)
    }
    const place = (p: V3, axes: V3[], size: V3) => {
      gl.uniform3fv(this.u('uAt'), p); gl.uniform3fv(this.u('uX'), axes[0]); gl.uniform3fv(this.u('uY'), axes[1]); gl.uniform3fv(this.u('uZ'), axes[2]); gl.uniform3fv(this.u('uSize'), size)
    }
    gl.uniform1i(this.u('uFirst'), 0); mesh(view.near ? 'bodyNear' : 'body', 0, parts.big)
    gl.uniform1i(this.u('uFirst'), parts.big); mesh('small', 0, parts.count - parts.big)
    // What stands between the viewer and the body goes see-through, drawn after the rest.
    const seen = around.map((o) => {
      if (!o.stands) return { o, alpha: 1 }
      const d = sub(o.at, at), ahead = clamp((-d[0] * fw[0] - d[2] * fw[2] - 14) / 22), aside = clamp((o.stands.wide - Math.abs(dot(d, rt))) / 12)
      return { o, alpha: 1 - 0.86 * ahead * aside }
    })
    for (const { o, alpha } of seen.sort((a, b) => b.alpha - a.alpha)) {
      place(o.at, o.axes, o.size); gl.uniform1i(this.u('uLook'), LOOK[o.look]); gl.uniform1f(this.u('uAlpha'), alpha)
      gl.depthMask(alpha === 1)
      mesh(o.shape, o.shape === 'ring' ? 2 : 1); gl.depthMask(true)
    }
    const spread = 130
    place([at[0], -0.4, at[2]], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [spread, 1, spread])
    gl.uniform1f(this.u('uAlpha'), spread); gl.uniform1f(this.u('uGone'), (view.gone ?? 0) % 44); gl.uniform1f(this.u('uMarks'), view.gone === null ? 0 : 1); gl.depthMask(false)
    mesh('floor', 3); gl.depthMask(true)
  }
}

let shared: Renderer | null = null
let refused = false
/** The shared drawing surface; null where the phone can't draw in 3D. */
export function renderer(): Renderer | null {
  if (refused) return null
  if (shared && !shared.lost) return shared
  try { shared = new Renderer() } catch { refused = true; shared = null }
  return shared
}
