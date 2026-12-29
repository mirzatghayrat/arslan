/**
 * The field of light behind a call: one cloud of points that takes the shape of what the call is doing. Drawn by the
 * graphics chip. The numbers are those of the mock the owner approved on 2026-12-24.
 */
const VERTEX = `precision highp float;
attribute vec4 a;uniform float t,k,A,B,ls,lu,asp,px,sc,up,blue,sky,den,lw;uniform vec4 rc;uniform vec2 og,mo;varying vec4 c;float sz;
const float T=6.2831853;float h(float x){return fract(sin(x*12.9898)*43758.5453);}
vec4 sh(float s){float x,y,z,w,b;sz=1.;
 if(s<.5){sz=.7;return vec4(og+(a.yz-.5)*.03,0.,.7);}
 if(s<1.5){z=mix(-5.5,1.7,pow(a.z,.72));x=(a.y-.5)*(3.2+(1.9-z)*1.35);float d=length(vec2(x*.8,z+.35));
  w=.075*sin(x*1.5+t*.55)*sin(z*1.7-t*.45)+.04*sin(x*3.1-t*.7+z*2.1);float v=lu*.23*sin(d*7.5-t*8.5)*exp(-d*.5);
  y=-.44-.030*x*x+w+v;b=.24+5.5*max(0.,w)+4.5*max(0.,v)+.75*smoothstep(-2.6,-5.5,z);b*=smoothstep(1.,.62,abs(a.y-.5)*2.);sz=1.05+3.2*max(0.,v);return vec4(x*sc,(y+up)*1.,z,b);}
 if(s<2.5){y=1.-2.*a.z;float q=sqrt(1.-y*y),g=T*a.y+t*.22;vec3 n=vec3(cos(g)*q,y,sin(g)*q);
  if(a.w<.74){float d=ls*(.075*sin(n.x*2.7+t*2.6+n.y*1.3)+.07*sin(n.y*3.4-t*2.1+n.z*2.)+.045*sin(n.x*6.1-n.y*4.3+t*4.4)+.022*sin(n.z*13.+t*7.));float R=.50+.012*sin(t*1.3)+d;b=.2+.95*pow(1.-abs(n.z),1.7)+2.2*max(0.,d);sz=.95+3.*max(0.,d);return vec4(n*R*sc+vec3(0.,up,0.),b);}
  float f=fract(t*.24+floor(h(a.w)*4.)/4.);b=(1.-f)*(1.-f)*(.14+.9*ls)*pow(1.-abs(n.z),2.);return vec4(n*(.54+f*1.25)*sc+vec3(0.,up,0.),b);}
 if(s<3.5){float g;if(a.w<.58){float R=.60+1.15*pow(a.z,1.5);g=T*a.y-(t*.30+.34*sin(t*.38))/pow(R,1.5);x=cos(g)*R;z=sin(g)*R;y=(h(a.x+a.w)-.5)*.035;float Y=y*.98+z*-.13;b=(.30+1.1*pow(1.-a.z,1.4))*(1.-.6*cos(g));b*=.66+.34*sin(R*30.+g);sz=1.15;if(z<0.&&length(vec2(x,Y))<.47)b=0.;return vec4(vec3(x,Y,z)*sc+vec3(0.,up,0.),b);}
  g=T*a.y;if(a.w<.76){float R=.47+.018*(a.z-.5)*(a.z-.5)*4.;b=.95-.3*cos(g+t*.22);return vec4(vec3(cos(g)*R,sin(g)*R,0.)*sc+vec3(0.,up,0.),b);}
  float R=.51+.25*a.z*a.z;b=(.55*(1.-a.z)+.08)*(1.-.4*cos(g))*(sin(g)>0.?1.:.42);b*=.7+.3*sin(R*90.-t*.5);return vec4(vec3(cos(g)*R,sin(g)*R,-.05)*sc+vec3(0.,up,0.),b);}
 if(s<4.5){float g=floor(h(a.w*7.3)*2.9999)-1.,br=sin(t*1.5-(g+1.)*1.05),R=.098*(1.+.085*br);vec3 o=vec3(g*.42,.016*sin(t*.8+g*1.7),0.);
  if(a.w<.40){y=1.-2.*a.z;float q=sqrt(1.-y*y),G=T*a.y+t*(.42+.07*g);vec3 n=vec3(cos(G)*q,y,sin(G)*q);n=vec3(n.x*.94-n.y*.34,n.x*.34+n.y*.94,n.z);b=(n.z<0.?.06:.20+.42*n.z)+.95*pow(1.-abs(n.z),2.2);b*=(.72+.28*br)*(.7+.3*sin(n.y*21.+sin(n.x*6.+t*.5)*1.6));sz=.74;return vec4((n*R+o)*sc+vec3(0.,up,0.),b);}
  if(a.w<.80){float f=a.y,q=R*.985+.25*f*f+.01*br,G=T*a.z+t*.34/(.5+f*2.);b=.5*pow(1.-f,2.6)*(.62+.38*br);sz=.8;return vec4((o+vec3(cos(G)*q,sin(G)*q*.96,0.))*sc+vec3(0.,up,0.),b);}
  x=(fract(a.y+t*.022)-.5)*1.9;y=.05*sin(x*5.2-t*.55)+(a.z-.5)*(.10+.05*sin(x*3.+t*.4));b=.24*(1.-abs(x)/.95)*(.5+.5*sin(t*.9+a.w*60.));sz=.75;return vec4(vec3(x,y,-.1)*sc+vec3(0.,up,0.),b);}
 if(s<5.5){x=(a.y-.5)*3.4;w=.011*sin(x*3.1+t*.75)+.006*sin(x*6.7-t*.5);b=pow(max(0.,1.-abs(x)/1.7),1.4)*(.34+.5*pow(.5+.5*sin(x*1.5-t*.9),4.));float o=a.w>.8?pow(a.z,3.)*.10*sin(h(a.y*31.)*6.28+t*.5):(a.z-.5)*.008;if(a.w>.8)b*=.45;return vec4(x*sc,w+o+up,0.,b);}
 if(s<6.5){float l=floor(a.x*1700.),m=fract(a.x*1700.);float g=T*h(l+1.),R=.22+2.3*h(l+7.);z=mix(-10.,2.7,fract(h(l+3.)+t*.95))-m*.75;b=(1.-m)*.9*smoothstep(-10.,-3.,z);return vec4(cos(g)*R,sin(g)*R+up*.6,z,b);}
 vec2 H=rc.zw;float P=4.*(H.x+H.y),q=a.y*P;vec2 p=q<2.*H.x?vec2(q-H.x,H.y):q<2.*H.x+2.*H.y?vec2(H.x,H.y-(q-2.*H.x)):q<4.*H.x+2.*H.y?vec2(H.x-(q-2.*H.x-2.*H.y),-H.y):vec2(-H.x,-H.y+(q-4.*H.x-2.*H.y));
 float r=.048;vec2 I=clamp(p,-(H-r),H-r),D=normalize(p-I+1e-5);float o=pow(a.z,7.)*(.16+.5*ls+.3*lu)*(1.+.28*sin(t*1.1+a.w*12.))+.004;p=I+D*(r+o);
 float f=pow(.5+.5*cos(T*(a.y*2.-t*.22)),5.);b=mix(.2+.75*f+.5*(ls+lu),.46+.54*pow(.5+.5*sin(T*a.y*2.-t*1.05),1.5),blue)*(1.-.75*pow(a.z,3.));sz=.95;return vec4(p+rc.xy,0.,b);}
void main(){vec4 P=sh(A);float s0=sz;vec4 Q=sh(B);float e=clamp(k*1.55-a.w*.55,0.,1.);e=e*e*(3.-2.*e);vec4 p=mix(P,Q,e);float s=mix(s0,sz,e);p.xyz+=(vec3(h(a.x*91.),h(a.x*57.),h(a.x*23.))-.5)*e*(1.-e)*1.5;
 if(a.x>.94){float tw=.5+.5*sin(t*(.4+a.w)+a.w*40.);p=vec4((a.y-.5)*9.,(a.z-.5)*4.6,-2.,(.12+.3*tw*a.w)*sky);s=.8;}
 float sN=mix(A,B,step(.5,e)),fr=step(6.5,sN);vec2 m=mo*(1.-fr);p.x+=m.x*p.z*.10;p.y+=m.y*p.z*.06;
 float S=3./max(.18,3.-p.z);vec2 n=vec2(p.x/asp,p.y)*S;float low=mix(smoothstep(-.62,-.12,n.y),1.,max(1.-lw,max(fr,step(B,.5)*e+step(A,.5)*(1.-e))));low*=step(h(a.x*313.7+a.y),den);
 gl_Position=vec4(n,0.,1.);gl_PointSize=px*s*(.55+.45*S)*2.5;
 vec3 q=mix(vec3(.74,.86,1.),vec3(1.,.95,.88),a.w);c=vec4(mix(q,vec3(.40,.63,1.),blue*(1.-step(.94,a.x))),clamp(p.w,0.,1.)*low);}`;
const FRAGMENT = `precision mediump float;varying vec4 c;void main(){float d=length(gl_PointCoord-.5),a=c.a*smoothstep(.5,.12,d);gl_FragColor=vec4(c.rgb*a,a);}`;

/** The shapes the cloud knows; `card` lies around whatever waits for him on the screen. */
export const SHAPE = { origin: 0, listen: 1, say: 2, work: 3, wait: 4, mute: 5, connect: 6, card: 7 } as const;
export type Shape = (typeof SHAPE)[keyof typeof SHAPE];

export interface Scene {
  shape: Shape;
  /** How loud he and Arslan are now, 0 to 1. */
  his: number;
  its: number;
  waiting: boolean;
  /** Where the cloud comes from, and the card it lies around, in the window's pixels. */
  from: DOMRect | null;
  card: DOMRect | null;
}

const POINTS = 26_000;
const UNIFORMS = ['t', 'k', 'A', 'B', 'ls', 'lu', 'asp', 'px', 'sc', 'up', 'blue', 'sky', 'den', 'lw', 'rc', 'og', 'mo'] as const;

/** Draws until the returned function is called. Nothing where there is no WebGL: the words say it all. */
export function drawField(into: HTMLElement, look: { small: boolean; still: boolean }, scene: () => Scene): () => void {
  const canvas = document.createElement('canvas');
  canvas.style.cssText = 'display:block;width:100%;height:100%';
  const g = canvas.getContext('webgl', { premultipliedAlpha: true, antialias: false });
  if (!g) return () => {};
  const program = g.createProgram()!;
  for (const [kind, source] of [[g.VERTEX_SHADER, VERTEX], [g.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = g.createShader(kind)!;
    g.shaderSource(shader, source);
    g.compileShader(shader);
    g.attachShader(program, shader);
  }
  g.linkProgram(program);
  if (!g.getProgramParameter(program, g.LINK_STATUS)) {
    console.error('[call] the field cannot be drawn', g.getProgramInfoLog(program));
    return () => {};
  }
  g.useProgram(program);
  into.append(canvas);
  const points = new Float32Array(POINTS * 4);
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < POINTS; i++) points.set([(i + 0.5) / POINTS, (i * 0.7548776662) % 1, (i * 0.569840291) % 1, random()], i * 4);
  g.bindBuffer(g.ARRAY_BUFFER, g.createBuffer());
  g.bufferData(g.ARRAY_BUFFER, points, g.STATIC_DRAW);
  const at = g.getAttribLocation(program, 'a');
  g.enableVertexAttribArray(at);
  g.vertexAttribPointer(at, 4, g.FLOAT, false, 0, 0);
  g.enable(g.BLEND);
  g.blendFunc(g.ONE, g.ONE_MINUS_SRC_ALPHA);
  const u = Object.fromEntries(UNIFORMS.map((n) => [n, g.getUniformLocation(program, n)])) as Record<(typeof UNIFORMS)[number], WebGLUniformLocation>;

  let A: number = look.small ? SHAPE.listen : SHAPE.origin, B: number = A, k = 1, clock = 0, last = 0;
  let ls = 0, lu = 0, blue = 0, sky = 0, size = 1.36, px = 0, py = 0;
  const pointer = [0, 0];
  let rect: number[] | null = null;
  const onMove = (e: PointerEvent) => { pointer[0] = e.clientX / innerWidth * 2 - 1; pointer[1] = 1 - e.clientY / innerHeight * 2; };
  addEventListener('pointermove', onMove);
  let frame = requestAnimationFrame(function draw(ms) {
    frame = requestAnimationFrame(draw);
    const dt = Math.min(0.05, (ms - last) / 1000);
    last = ms;
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const dp = Math.min(2, devicePixelRatio || 1), W = Math.round(box.width * dp), H = Math.round(box.height * dp);
    if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    const now = scene(), to = now.shape;
    if (to !== B && k >= 1) { A = B; B = to; k = 0; }
    const speed = to !== B ? 3.2 : A === SHAPE.origin ? 1.9 : B === SHAPE.work || A === SHAPE.work ? 0.62 : 1.15;
    k = look.still ? 1 : Math.min(1, k + dt * speed);
    clock += dt;
    const near = (rate: number) => Math.min(1, dt * rate), asp = box.width / box.height;
    const place = (x: number, y: number) => [((x - box.x) / box.width * 2 - 1) * asp, 1 - (y - box.y) / box.height * 2];
    const middle = (r: DOMRect) => place(r.x + r.width / 2, r.y + r.height / 2);
    const want = now.card
      ? [...middle(now.card), now.card.width / box.width * asp + 0.012, now.card.height / box.height + 0.012] : rect ?? [0, 0, 0.8, 0.4];
    const was = rect ?? want;
    rect = want.map((w, i) => was[i]! + (w - was[i]!) * (1 - Math.exp(-dt * 9)));
    ls += (now.its - ls) * near(16);
    lu += (now.his - lu) * near(9);
    blue += ((now.waiting ? 1 : 0) - blue) * near(6);
    size += ((B === SHAPE.wait ? 2.1 : 1.36) - size) * near(5);
    sky += (1 - sky) * near(3);
    px += (pointer[0]! - px) * near(3);
    py += (pointer[1]! - py) * near(3);
    g.viewport(0, 0, W, H);
    g.clearColor(0, 0, 0, 0);
    g.clear(g.COLOR_BUFFER_BIT);
    const values = {
      t: look.still ? 3 : clock % 3600, k, A, B, ls: look.still ? 0 : ls, lu: look.still ? 0 : lu, asp, blue, sky,
      px: look.small ? dp * 0.62 : H / 900 + dp * 0.25, sc: look.small ? size : Math.min(1, asp / 1.25) * 0.94,
      up: look.small ? 0.01 : 0.27, den: look.small ? 0.3 : 1, lw: look.small ? 0 : 1,
    };
    for (const [n, v] of Object.entries(values)) g.uniform1f(u[n as keyof typeof values], v);
    g.uniform4fv(u.rc, rect);
    g.uniform2fv(u.og, now.from ? middle(now.from) : [0, -1]);
    g.uniform2f(u.mo, look.still ? 0 : px, look.still ? 0 : py);
    g.drawArrays(g.POINTS, 0, POINTS);
  });
  return () => {
    cancelAnimationFrame(frame);
    removeEventListener('pointermove', onMove);
    canvas.remove();
    g.getExtension('WEBGL_lose_context')?.loseContext();
  };
}
