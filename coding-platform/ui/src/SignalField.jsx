import { useEffect, useRef } from 'react'

// The app's one WebGL piece: a slow light field with relay "packets" running along faint lanes.
// Rendered at half resolution and capped at 30 fps (this is a CPU-first laptop), paused when the tab is hidden,
// a single still frame under prefers-reduced-motion, and a CSS gradient when WebGL is refused.
const VERT = 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}'
const FRAG = `precision mediump float;
uniform vec2 r;uniform float t;uniform vec2 m;uniform float busy;
float h(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
 return mix(mix(h(i),h(i+vec2(1.,0.)),f.x),mix(h(i+vec2(0.,1.)),h(i+vec2(1.,1.)),f.x),f.y);}
float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<4;i++){v+=a*n(p);p*=2.03;a*=.5;}return v;}
void main(){
 vec2 uv=gl_FragCoord.xy/r;vec2 p=(gl_FragCoord.xy-.5*r)/r.y;float T=t*.035;
 vec2 q=vec2(fbm(p*1.3+T),fbm(p*1.3-T+3.1));
 float f=fbm(p*1.7+q*1.7+vec2(T*1.4,-T));
 vec3 brass=vec3(.91,.63,.28),teal=vec3(.22,.80,.66),blue=vec3(.20,.42,.80);
 vec3 col=vec3(.035,.045,.062);
 col+=brass*smoothstep(.30,.85,f)*.62*(1.1-uv.y*.7);
 col+=teal*smoothstep(.35,.85,q.x)*.30*(.3+uv.y);
 col+=blue*smoothstep(.35,.85,q.y)*.26;
 vec2 mp=(m-.5*r)/r.y;float d=length(p-mp);col+=brass*.13*exp(-d*d*4.);
 vec2 g=fract(gl_FragCoord.xy/(11.))-.5;col+=vec3(.55,.62,.75)*smoothstep(.10,.0,length(g))*.075*(.35+f);
 float lh=44.;float lane=floor(gl_FragCoord.y/lh);float ly=fract(gl_FragCoord.y/lh);
 float line=smoothstep(.02,0.,abs(ly-.5));
 float sp=.025+.05*h(vec2(lane,1.));float x=fract(uv.x*.6-t*sp+h(vec2(lane,7.)));
 float on=step(.62,h(vec2(lane,3.)));
 float pk=smoothstep(.05,0.,abs(x-.5))*on;float tail=smoothstep(.0,.25,x)*(1.-smoothstep(.49,.5,x))*on*.25;
 col+=mix(teal,brass,h(vec2(lane,5.)))*line*(pk+tail)*(.55+.6*busy);
 col+=vec3(.45,.55,.7)*line*.012;
 col+=brass*.16*smoothstep(.9,.0,length((uv-vec2(.85,.08))*vec2(1.,1.6)));
 col+=teal*.10*smoothstep(.8,.0,length((uv-vec2(.05,.95))*vec2(1.2,1.)));
 col*=1.-.42*pow(length(uv-vec2(.5,.45)),1.6);
 gl_FragColor=vec4(col,1.);
}`

export default function SignalField({ still = false }) {
  const ref = useRef(null)
  useEffect(() => {
    const cv = ref.current
    const gl = cv.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'low-power' })
    if (!gl) { cv.classList.add('nogl'); return }
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s }
    const pr = gl.createProgram()
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FRAG)); gl.linkProgram(pr)
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) { cv.classList.add('nogl'); return }
    gl.useProgram(pr)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
    const loc = gl.getAttribLocation(pr, 'a'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0)
    const u = (k) => gl.getUniformLocation(pr, k)
    const ur = u('r'), ut = u('t'), um = u('m'), ub = u('busy')
    const scale = 0.5
    let w = 0, h = 0, raf = 0, last = 0, busy = 0, busyTarget = 0
    const mouse = { x: 0, y: 0, tx: 0, ty: 0 }
    const size = () => {
      w = Math.max(1, Math.floor(innerWidth * scale)); h = Math.max(1, Math.floor(innerHeight * scale))
      cv.width = w; cv.height = h; gl.viewport(0, 0, w, h)
      mouse.x = mouse.tx = w * 0.7; mouse.y = mouse.ty = h * 0.65
    }
    const draw = (ms) => {
      mouse.x += (mouse.tx - mouse.x) * 0.06; mouse.y += (mouse.ty - mouse.y) * 0.06
      busy += (busyTarget - busy) * 0.05
      gl.uniform2f(ur, w, h); gl.uniform1f(ut, ms / 1000); gl.uniform2f(um, mouse.x, mouse.y); gl.uniform1f(ub, busy)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    }
    const loop = (ms) => {
      raf = requestAnimationFrame(loop)
      if (document.hidden || ms - last < 33) return
      last = ms; draw(ms)
    }
    const onMove = (e) => { mouse.tx = e.clientX * scale; mouse.ty = (innerHeight - e.clientY) * scale }
    const onBusy = (e) => { busyTarget = e.detail ? 1 : 0 }
    size(); addEventListener('resize', size); addEventListener('pointermove', onMove); addEventListener('kd-busy', onBusy)
    if (still) draw(8000); else raf = requestAnimationFrame(loop)
    cv.classList.add('ready')
    return () => {
      cancelAnimationFrame(raf); removeEventListener('resize', size); removeEventListener('pointermove', onMove); removeEventListener('kd-busy', onBusy)
      gl.getExtension('WEBGL_lose_context')?.loseContext()
    }
  }, [still])
  return <canvas ref={ref} className="gl-field" aria-hidden="true" />
}

export const signalBusy = (on) => window.dispatchEvent(new CustomEvent('kd-busy', { detail: !!on }))
