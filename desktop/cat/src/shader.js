/* sm() and tri() below are from Inigo Quilez's articles (iquilezles.org/articles/smin, iquilezles.org/articles/distfunctions2d),
   shortened, under the MIT License:

   Copyright (c) Inigo Quilez

   Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation
   files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy,
   modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
   Software is furnished to do so, subject to the following conditions: The above copyright notice and this permission notice
   shall be included in all copies or substantial portions of the Software.

   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
   WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
   COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
   OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE. */
const NT = 18;
const VS = `#version 300 es
in vec2 p;out vec2 uv;void main(){uv=p*.5+.5;gl_Position=vec4(p,0,1);}`;
/* first pass: one flat body with his marks, which part it is, how deep it lies, and the pool of shade under him */
const FS = `#version 300 es
precision highp float;
in vec2 uv;layout(location=0) out vec4 o0;layout(location=1) out vec4 o1;
uniform vec2 span,aim;uniform float px,elev,ledge,wave,lit,glow;uniform vec4 SH[3];uniform vec3 pos;
uniform vec4 R,M,C,N,H0,H1,S,J;uniform mat3 EM[2];uniform vec3 EP[2];uniform vec2 EB[2];uniform vec4 EA[3];uniform float EK;uniform vec4 LA[4],LB[4],LC[4],LD[4],LE[4],T[${NT}];uniform vec4 far;
uniform mat3 HM;uniform vec3 HP,side,base,back,mark,ear,ear2,toe;uniform int kind;uniform float bands,hide,MV[10],BV;uniform vec3 TV;uniform vec4 YY[7],LQ[4],TQ[3];uniform float lng,rad;uniform vec2 SQ;uniform float HS;
float sm(float a,float b,float k){float h=max(k-abs(a-b),0.)/k;return min(a,b)-h*h*k*.25;}
float cone(vec3 p,vec4 a,vec4 b){vec3 d=b.xyz-a.xyz,q=p-a.xyz;float h=clamp(dot(q,d)/max(dot(d,d),1e-6),0.,1.);return length(q-d*h)-mix(a.w,b.w,h);}
float tri(vec2 p,vec2 a,vec2 b,vec2 c){vec2 e0=b-a,e1=c-b,e2=a-c,v0=p-a,v1=p-b,v2=p-c;
  vec2 q0=v0-e0*clamp(dot(v0,e0)/dot(e0,e0),0.,1.),q1=v1-e1*clamp(dot(v1,e1)/dot(e1,e1),0.,1.),q2=v2-e2*clamp(dot(v2,e2)/dot(e2,e2),0.,1.);
  float s=sign(e0.x*e2.y-e0.y*e2.x);vec2 d=min(min(vec2(dot(q0,q0),s*(v0.x*e0.y-v0.y*e0.x)),vec2(dot(q1,q1),s*(v1.x*e1.y-v1.y*e1.x))),vec2(dot(q2,q2),s*(v2.x*e2.y-v2.y*e2.x)));return -sqrt(d.x)*sign(d.y);}
vec3 earP(vec3 p,int s){return (p-EP[s])*EM[s];}
float leaf(vec3 q){float y=clamp(q.y/.17,0.,1.);return tri(vec2(q.z,q.y),vec2(-.064,-.05),vec2(.074,-.085),vec2(.012,.104))-.006*sin(y*3.1416);}
/* a soft leaf: broad root, full outer edge, round tip. EB bends it, most at the tip */
float earD(vec3 p,int s){vec3 q=earP(p,s);float l=length(q-vec3(0.,.045,0.));if(l>.34)return l-.23;float h=EA[0].y,t=clamp(q.y/h,0.,1.12);q.x-=EB[s].x*t*t;q.z-=EB[s].y*t*t;q.y+=dot(EB[s],EB[s])*t*3.;t=clamp(q.y/h,0.,1.);
  float W=EA[0].w+(EA[0].z-EA[0].w)*(1.-pow(t,EA[1].z)),y=q.y-clamp(q.y,0.,h);vec2 c=vec2(EA[1].y*t,mix(EA[0].x,EA[1].x,t));
  float d=length(vec3((q.x-c.x)*mix(1.05,1.5,t),q.z-c.y,y))-W;return d*.62;}
/* one plain shape: broad and full at the cheeks, a little flat between the ears, a small rise for the muzzle that only the side view shows */
/* ears in the head's own frame, scaled with it */
float headS(vec3 q){vec3 p=HP+HM*(q*HS);float e=min(earD(p,0),earD(p,1))/HS;q.z=abs(q.z);
  float h=length(vec3(q.x*.98+.010,q.y*1.05,max(q.z-.046,0.)))-.120;                       // skull
  h=sm(h,length((q-vec3(.020,-.036,.064))*vec3(1.,1.10,1.))-.092,.080);                      // cheeks
  h=sm(h,length(vec3(max(abs(q.x-.090)-.020,0.),(q.y+.056)*1.10,max(q.z-.022,0.)))-.046,.060); // muzzle
  return sm(h,e,mix(min(EK*.42,.026),EK,smoothstep(.070,.135,q.z)));}
float headD(vec3 p){vec3 q=(p-HP)*HM;float l=length(q);if(l>.52)return l-.32;return headS(q/HS)*HS;}
float tailD(vec3 p){float d=9.;for(int k=0;k<3;k++){float f=length(p-TQ[k].xyz)-TQ[k].w;if(f>.13){d=min(d,f);continue;}int a=k*6,b=min(a+6,${NT - 1});for(int i=a;i<b;i++)d=min(d,cone(p,T[i],T[i+1]));}return d;}
/* four toes at the end of a paw, the two middle ones a little ahead */
vec2 toes(vec3 p,int i){vec3 f=LE[i].xyz-LD[i].xyz;float l=length(f);if(l<.012)return vec2(9.);f/=l;vec3 s=normalize(vec3(-f.z,0.,f.x)),u=cross(s,f),q=p-LE[i].xyz;vec3 v=vec3(dot(q,f),dot(q,u),abs(dot(q,s)));
  float z=i<2?1.06:.96,y=i<2?-.0105:-.0140;const float K=.74;v/=K;vec3 a=v-vec3(.004,y,.0100*z),b=v-vec3(-.011,y-.001,.0275*z);a.x-=clamp(a.x,-.014,.010);b.x-=clamp(b.x,-.014,.010);return vec2(length(a)-.0175*z-.002,length(b)-.0165*z-.001)*K;}
/* the nearest point of a soft curve a-b-c, and how far along it lies */
float bow(vec3 p,vec3 a,vec3 b,vec3 c,out float t){vec3 m=(a+2.*b+c)*.25,d=m-a,e=c-m;float h=clamp(dot(p-a,d)/max(dot(d,d),1e-6),0.,1.),k=clamp(dot(p-m,e)/max(dot(e,e),1e-6),0.,1.);vec3 q=p-a-d*h,r=p-m-e*k;t=dot(q,q)<dot(r,r)?h*.5:.5+k*.5;
  vec3 u=b-a,w=a-2.*b+c;for(int i=0;i<2;i++){q=a-p+(2.*u+w*t)*t;d=u+w*t;float g=dot(d,d);t=clamp(t-dot(q,d)/max(2.*g+dot(q,w),g),0.,1.);}return length(a-p+(2.*u+w*t)*t);}
/* a leg is one tapering curve from the hip to the paw: no joint shows as a knob */
float legD(vec3 p,int i){float f=length(p-LQ[i].xyz)-LQ[i].w;if(f>.09)return f;vec3 m=mix(LB[i].xyz,LC[i].xyz,.5);float t,u,a=bow(p,LA[i].xyz,LB[i].xyz,m,t),b=bow(p,m,LC[i].xyz,LD[i].xyz,u);
  float r1=LC[i].w+(LA[i].w-LC[i].w)*pow(1.-t*.55,LB[i].w),r2=LC[i].w+(LA[i].w-LC[i].w)*pow(.45-u*.45,LB[i].w);
  float d=sm(min(a-r1,b-r2),cone(p,LD[i],LE[i]),.030);if(hide<.5||d>.07)return d;vec2 q=toes(p,i);return sm(d,min(q.x,q.y),.010);}
float trunk(vec3 p){if(lng>.01){float d=9.;for(int i=0;i<6;i++)d=sm(d,cone(p,YY[i],YY[i+1]),.05);return sm(d,cone(p,C,N),.13);}
  float t,d=bow(p,R.xyz,M.xyz,C.xyz,t);d-=mix(mix(R.w,M.w,t),mix(M.w,C.w,t),t);return sm(d,cone(p,C,N),.13);}
float map(vec3 p){float t=trunk(p),b=9.;for(int i=0;i<4;i++)b=min(b,sm(t,legD(p,i),.060));
  b=min(b,sm(t,tailD(p),.090));return sm(b,headD(p),.075);}
float e;float on(float d){return smoothstep(e,-e,d);}
float hash(vec2 p){return fract(p.x*.618034+p.y*.754878+p.x*p.y*.569840);}
/* every mark set by hand: along the body, round the body, size, turn. a ring that never quite closes, or a plain dot */
const int NM=10;
const vec4 MK[NM]=vec4[NM](vec4(-.07,.74,.048,.9),vec4(.245,.66,.050,3.6),vec4(.555,.70,.046,5.6),vec4(.84,.72,.036,2.2),
  vec4(.085,1.42,.0215,0.),vec4(.395,1.46,.0240,0.),vec4(.69,1.44,.0205,0.),vec4(-.16,1.56,.0170,0.),
  vec4(.245,1.98,.0150,0.),vec4(.545,2.0,.0165,0.));
vec4 coat(vec3 p){
  e=px*.8;vec3 c=base;float dh=headD(p),dt=tailD(p),dl=9.;int li=0;for(int i=0;i<4;i++){float d=legD(p,i);if(d<dl){dl=d;li=i;}}float db=trunk(p);
  if(dh-.022<db&&dh<dl&&dh<dt){vec3 q=(p-HP)*HM;float az=abs(q.z);
    if(EA[2].x>.5&&q.y>.0)for(int s=0;s<2;s++){float de=earD(p,s);if(de>(EA[2].x>3.5?.060:.030))continue;vec3 v=earP(p,s);float h=EA[0].y,t=clamp(v.y/h,0.,1.12);v.x-=EB[s].x*t*t;v.z-=EB[s].y*t*t;v.y+=dot(EB[s],EB[s])*t*3.;t=clamp(v.y/h,0.,1.);
      float W=EA[0].w+(EA[0].z-EA[0].w)*(1.-pow(t,EA[1].z)),t0=EA[2].z,o=EA[2].x>3.5?0.:max((t0+.30-t)/.30,0.),w=(W-EA[2].y)*sqrt(max(1.-o*o,0.)),k=v.z-mix(EA[0].x-.010,EA[1].x-.003,t),D=abs(k)-w,f=max(e,EA[2].w);
      if(v.x<EA[1].y*t||w<=0.)continue;float r=clamp(k/max(w,.004),-1.,1.);vec3 z=ear;
      // tufts: the fur at the foot of the ear ends in three points, the longest on the inner side
      if(EA[2].x>3.5){float b=t0+.25-max(max(.055*(1.-abs(r-.60)/.34),.085*(1.-abs(r-.10)/.34)),.25*pow(max(1.-abs(r+.50)/(r<-.50?.60:.80),0.),1.25));c=mix(c,z,smoothstep(e,-e,max(D,(b-t)*h*.8)));continue;}
      if(EA[2].x>1.5&&EA[2].x<2.5)z=mix(ear2,ear,smoothstep(-.75,.95,r*.75+(t-.45)*.9));
      if(EA[2].x>2.5)z=mix(ear2,ear,on(-(k-w*(.42-.75*t))));
      c=mix(c,z,smoothstep(f,-f,D)*smoothstep(.030,.016,de)*(EA[2].x>2.5?1.:smoothstep(t0+.02,t0+.34,t)));}
    // three strokes on the brow, the middle one longer
    if(q.x>.01){vec2 k=vec2(az,q.y);float a=.0;float u0=clamp((k.y-.046)/.048,0.,1.);a=max(a,on(length(k-vec2(0.,.046+.048*u0))-mix(.0025,.0078,u0)));vec2 f=vec2(.034,.090),g=vec2(.027,.056),h=g-f;float t=clamp(dot(k-f,h)/dot(h,h),0.,1.);a=max(a,on(length(k-f-h*t)-mix(.0072,.0022,t)));c=mix(c,mark,a*lit*BV);}
    return vec4(c,1.);}
  if(dt<dl&&dt<db){float best=9.,u=0.;for(int i=0;i<${NT - 1};i++){vec3 d=T[i+1].xyz-T[i].xyz,q=p-T[i].xyz;float h=clamp(dot(q,d)/dot(d,d),0.,1.);float m=length(q-d*h);if(m<best){best=m;u=(float(i)+h)/${NT - 1}.;}}
    vec3 tv=TV-vec3(lessThan(TV,vec3(.02)));float g=min(min(abs(u-.52)-.013*tv.x,abs(u-.645)-.019*tv.y),abs(u-.785)-.026*tv.z);return vec4(mix(c,mark,smoothstep(e*2.,-e*2.,g)*lit*mix(1.,.30+.70*smoothstep(-.2,.9,sin(wave+u*4.)),glow)),.03);}
  c=mix(base,back,far[li]*smoothstep(.0,.03,db-dl));if(hide>.5){vec2 t=toes(p,li);if(min(t.x,t.y)<.010){vec3 f=normalize(LE[li].xyz-LD[li].xyz);float z=abs(dot(p-LE[li].xyz,normalize(vec3(-f.z,0.,f.x)))),g=min(abs(t.x-t.y)*.62,t.x<t.y?z:9.);c=mix(c,toe,on(g-.0022)*smoothstep(.010,.004,min(t.x,t.y)));}}
  float lg=.2*smoothstep(.0,.045,db-dl);if(dl<db-.05||(li<2&&dl<db-.004))return vec4(c,lg);
  vec3 ax=C.xyz-R.xyz;float L=length(ax);ax/=L;vec3 q=p-R.xyz;float s=dot(q,ax);if(lng>.01){float f=clamp(s/L,0.,1.)*6.;int i=int(min(f,5.));q-=(mix(YY[i].xyz,YY[i+1].xyz,f-float(i))-R.xyz-ax*clamp(s,0.,L))*lng;}vec3 upv=normalize(cross(ax,side));
  float sg=dot(q,side),a=atan(sg,dot(q,upv)),aa=abs(a);vec2 uvb=vec2(s/L+(sg>0.?.0:.045),aa);
  if(kind<2){for(int i=0;i<NM;i++){vec4 m=MK[i];float mv=MV[i];if(mv<.02)continue;vec2 v=vec2((uvb.x-m.x)*L*.80,(uvb.y-m.y)*.100)*1.22/clamp(L/.46,.60,1.);float l=length(v);l/=mv;v/=mv;if(l>.07)continue;float an=atan(v.y,v.x)-m.w,w;
      if(m.z>.03){float r=l/(1.+.10*sin(an*2.+m.w)+.05*sin(an*3.-m.w)),g1=abs(sin((an)*1.5))*r;w=on(max(abs(r-m.z*.74)-m.z*(.17+.07*sin(an+m.w*2.)),m.z*.13-g1));}else w=on(length(v/vec2(1.25,.85))-m.z);
      c=mix(c,mark,w*lit*mix(1.,.30+.70*smoothstep(-.2,.9,sin(wave-m.x*3.2)),glow));}}
  else{vec2 g=vec2(s*1.0,a*.112)/.052;g.x+=mod(floor(g.y+.5),2.)*.5;vec2 id=floor(g+.5),v=(g-id)*.052;float up=clamp(1.-abs(id.y*.052/.112)/2.5,0.,1.),r=.0235*pow(up,.7)*(.72+.28*sin(wave-id.x*.9+hash(id)*1.5));c=mix(c,mark,on(length(v)-r)*step(.006,r)*lit);}
  {vec3 n=normalize(N.xyz-C.xyz);vec3 w=p-C.xyz;float h=dot(w,n)/length(N.xyz-C.xyz);float f=abs(dot(w,side));float ph=smoothstep(.02,-.02,dot(w,upv));for(int k=0;k<2;k++){float y=(h-(k==0?.30:-.10))*.16-(sqrt(f*f+.0011)-.033)*(.50+float(k)*.06);float t=clamp(f/(k==0?.085:.070),0.,1.);c=mix(c,mark,on(max(abs(y)-.0115*sqrt(1.-t*t),f-.085))*lit*0.*step(dot(w,ax),1.)*step(0.,dot(w,vec3(ax.x,0.,ax.z)))*step(0.,dl-db));}}
  return vec4(c,0.);}
void main(){
  vec2 s=(uv-.5)*span;float ce=cos(elev),se=sin(elev);
  vec3 up=vec3(0,ce,-se),rd=vec3(0,-se,-ce),ro=vec3(aim.x,aim.y,0)+vec3(1,0,0)*s.x+up*s.y-pos;ro+=rd*(-2.-dot(ro,rd));
  o0=vec4(base,0);o1=vec4(0,0,0,0);
  vec3 cc=cross(vec3(0,.45,0)-ro,rd);bool inb=dot(cc,cc)<rad;
  vec3 K=vec3(SQ.x,SQ.y,SQ.x),r2=ro/K,q2=rd/K;float ln=length(q2);q2/=ln;float md=9.;bool hit=false;float t=.9*ln,bt=t;
  if(inb)for(int i=0;i<130;i++){float d=map(r2+q2*t);if(d<md){md=d;bt=t;}if(d<.0010){hit=true;break;}t+=d<.06?max(d*.66,.0024):d*.92;if(t>3.5*ln)break;}
  float cov=hit?1.:smoothstep(px*1.05,0.,md);vec4 col=vec4(base,0.);if(cov>0.)col=coat(r2+q2*(hit?t:bt));
  float paw=0.;if(hide>.5&&cov>0.){vec3 q=ro+rd*(hit?t:bt);vec3 k0=q-LD[0].xyz,k1=q-LD[1].xyz;k0.y=max(k0.y,0.)+min(k0.y+.030,0.);k1.y=max(k1.y,0.)+min(k1.y+.030,0.);if((LD[0].y>.0&&length(k0)<.047)||(LD[1].y>.0&&length(k1)<.047))paw=.4;else cov*=smoothstep(0.,px*1.2,(q.y+pos.y)*ce-(q.z+pos.z)*se+ledge*se);}
  float dep=clamp(((hit?t:bt)/ln-1.0)/2.,0.,1.),sh=0.;
  vec3 g=ro-rd*(ro.y/rd.y);vec3 gc=g-vec3(0,0,0);
  if(!hit&&hide<.5&&dot(gc,gc)<1.4&&g.z+pos.z<ledge){vec2 A=SH[0].xy,B=SH[2].xy,D=B-A,q=g.xz/SQ.x-(A+B)*.5;float l=length(D);D=l>.02?D/l:vec2(1.,0.);vec2 e2=vec2(l*.5+SH[1].z*1.25,SH[1].z),k=vec2(dot(q,D),dot(q,vec2(-D.y,D.x)))/e2;float d=(length(k)-1.)*e2.y;sh=smoothstep(px,-px,d);}
  o0=vec4(col.rgb,cov);o1=vec4(floor(dep*255.)/255.,fract(dep*255.),sh,max(col.a*(col.a>.5?step(.5,cov):1.),paw));}`;
/* second pass: where one limb crosses another a thin line, and then the face, drawn flat on the picture itself so that it is always crisp */
const FS2 = `#version 300 es
precision highp float;in vec2 uv;out vec4 o;uniform sampler2D a,b;uniform vec2 tx,res;uniform float line,unit,shade,cut;uniform vec3 crease,edge,pool,eye,pupil,skin,nose,tongue,wire,lash;
uniform vec4 EC[2],EI[2];uniform vec4 look,lids,ES;uniform vec4 NC,NI;uniform float mouth,lick;uniform vec2 lap;uniform vec4 WA[4],WB[4];uniform float cutY;uniform vec4 LI[2];uniform vec4 EY;uniform vec4 PU[2];uniform vec3 eye2;uniform vec4 beam;uniform float ring;uniform vec4 HL;uniform vec3 light;
float dep(vec2 p){vec4 v=texture(b,p);return v.r+v.g/255.;}
float seg(vec2 p,vec2 q,vec2 r){vec2 d=r-q,k=p-q;return length(k-d*clamp(dot(k,d)/max(dot(d,d),1e-5),0.,1.));}
void main(){vec4 c=texture(a,uv),b0=texture(b,uv);float cv=c.a,al=cv;vec3 col=c.rgb;vec2 f=uv*res;
  if(line>.4)for(int r=1;r<=2;r++)for(int i=0;i<32;i++){float t=float(i)*.19635;vec2 q=uv+vec2(cos(t),sin(t))*tx*line*float(r)*.5;float pw=texture(b,q).a;al=max(al,texture(a,q).a*(f.y>cutY||(pw>.3&&pw<.5)?1.:0.));}
  float d=dep(uv),m=0.;if(cv>.99){for(int i=0;i<12;i++){float t=float(i)*.5236;vec2 q=uv+vec2(cos(t),sin(t))*tx*max(.8,unit*.0045);if(texture(a,q).a>.99)m=max(m,d-dep(q)-(b0.a>.9&&texture(b,q).a>.9?.030:0.));}}
  col=mix(col,crease,smoothstep(.020,.030,m)*cut);
  if(beam.w>0.){vec4 HB=HL;float hd_=length((f-HB.xy))/max(HB.z,1.),tl_=length(f-HB.xy)/max(unit,1.);vec2 L=beam.xy*unit*tx*beam.z*mix(HB.w,1.,smoothstep(.95,1.5,hd_));float tk=0.;for(int i=1;i<=9;i++)tk+=texture(a,uv-L*float(i)*.3).a*.3;float r=(1.-texture(a,uv+L*clamp((tk-.12)/1.9,0.,1.)).a)*step(.02,cv);
    // no light on the ground side: it comes from above and behind
    float tg=0.;for(int i=0;i<5;i++){float v=texture(b,uv-L*(float(i)*.5)).a;tg=max(tg,v<.3?v:0.);}
    // what is above him in the way of the light keeps it off his belly and from under his tail; between the ears it always falls
    float oc=0.;if(b0.a<.9&&r>.1&&(b0.a<.01||b0.a>.05)){vec2 D=beam.xy*unit*tx;for(int i=0;i<24;i++){float k=.040+float(i)*.0145;vec4 bb=texture(b,uv+D*k);oc+=(bb.a>.9?0.:texture(a,uv+D*k).a)*mix(.20,.04,smoothstep(.08,.22,k));}}
    col=mix(col,light,smoothstep(.25,.75,r)*beam.w*(1.-smoothstep(.05,.17,tg))*(1.-smoothstep(.15,.75,oc)));}
  if(line>.4)col=mix(edge,col,cv);
  // the whiskers stand clear of the head
  for(int i=0;i<4;i++){vec4 A=WA[i],B=WB[i];if(B.z<=0.)continue;float w=max(.7,unit*.0036),k=0.;vec2 q0=A.xy;for(int j=1;j<=8;j++){float t=float(j)/8.;vec2 q1=mix(mix(A.xy,A.zw,t),mix(A.zw,B.xy,t),t);float ww=w*(1.15-t*.75);k=max(k,smoothstep(ww+.6,ww-.6,seg(f,q0,q1)));q0=q1;}
    k*=B.z*(1.-cv)*step(cutY,f.y);col=mix(col,wire,k);al=max(al,k);}
  float hm=b0.a>.5?1.:0.;
  if(hm>0.){
    for(int i=0;i<2;i++){vec4 E=EC[i];if(E.z<=.02)continue;vec2 q=f-E.xy;vec2 v=vec2(dot(q,EI[i].xy),dot(q,EI[i].zw));float px=max(length(EI[i].xy),length(EI[i].zw))*.75,D=length(v);if(D>1.6)continue;float s=E.w;
      float U=1.-(1.-lids.x)*(1.-LI[i].x);if(U<.88){float open=smoothstep(px,-px,D-1.),tl=LI[i].y;float top=1.-2.*U+tl*v.x*s+.20*(1.-v.x*v.x)*smoothstep(0.,.3,U)*(1.-min(abs(tl)*2.,1.)),lo=max(lids.z,LI[i].z),bot=-1.+2.*lo*(1.-.45*v.x*v.x);
        float vis=open*smoothstep(-px,px,top-v.y)*smoothstep(-px,px,v.y-bot);
        vec3 I_=i==0?eye2:eye,k=I_;vec2 g=look.xy*(1.-look.z);float ps=clamp(look.z/.52*ES.w,.12,.90);g*=(1.-ps)/max(1.-look.z,.05);vec2 vv=(v-g)*vec2(ES.x,1.);if(EY.x<.5)k=mix(k,pupil,smoothstep(px,-px,length(vv)-ps));
        else{vec4 P=PU[i];vec2 c=vec2(clamp(look.x*(1.-P.x)-s*P.w,-.94+P.x,.94-P.x),clamp(look.y*(1.-P.y*.8),-.94+P.y*.9,.94-P.y*.9)),w=abs(v-c)/P.xy;w=max(w,vec2(1e-3));float F=pow(pow(w.x,P.z)+pow(w.y,P.z),1./P.z);vec2 G=pow(w/F,vec2(P.z-1.))/P.xy;float d=(F-1.)/max(length(G),.2);k=mix(k,pupil,smoothstep(px,-px,d)*EY.w*(1.-EY.y));
          k=mix(k,I_,smoothstep(px,-px,length(v-c-vec2(.34,.40)*P.xy)-min(P.x,P.y)*ES.y)*step(.01,ES.y));
          if(EY.y>.01){float r=length(v),a=atan(v.y,v.x)/6.2832,q=abs(fract(r*1.55-a*s+EY.z)-.5)/1.55;k=mix(k,pupil,smoothstep(px,-px,q-.105)*EY.y);}}
        k=mix(k,I_,smoothstep(px,-px,length(v-g-vec2(.36,.38)*ps)-ps*ES.y)*step(.01,ES.y)*step(EY.x,.5));
        float rim=smoothstep(px,-px,D-1.-ES.z)*step(.001,ES.z);col=mix(col,pupil,rim*step(0.,lash.r));
        col=mix(col,pupil,smoothstep(px,-px,D-1.17)*ring);col=mix(col,k,vis);
      }else{float u=clamp(v.x/.86,-1.,1.),y=v.y-(lids.w>.5?1.:-1.)*(.34*(1.-u*u)-.12);col=mix(col,lids.w>.5||true?lash.g>.5?pupil:eye:eye,smoothstep(px,-px,abs(y)-.13)*smoothstep(px,-px,abs(v.x)-.86));}
    }
    if(NC.z>.05){vec2 q=f-NC.xy;vec2 v=vec2(dot(q,NI.xy),dot(q,NI.zw));float px=max(length(NI.xy),length(NI.zw))*.75;
      if(mouth>.04){float op=smoothstep(.35,.95,mouth);vec2 r=mix(vec2(1.55+.45*mouth,2.*mouth),vec2(2.7,2.9)*(1.+.9*max(0.,mouth-1.1)),op),n=(v+vec2(0.,mix(1.5+1.55*mouth,2.5+1.3*max(0.,mouth-1.1),op)))/r;n.x*=1.-.22*n.y;float qx=px/min(r.x,r.y),in_=smoothstep(qx,-qx,length(n)-1.);vec3 k=mix(pupil,tongue,.34*op);k=mix(k,tongue,smoothstep(qx,-qx,length((n+vec2(0.,.72))/vec2(.66,.62))-1.));
        float t=max(abs(abs(n.x)-.50)-.19*clamp((n.y-.10)/.55,0.,1.),.10-n.y);k=mix(k,eye,smoothstep(qx,-qx,t)*smoothstep(.45,.8,mouth));col=mix(col,k,in_);}
      if(lick>.02){vec2 w=v-vec2(lap.x,-1.35-.85*lick+lap.y);w.x+=lap.x*w.y*.35;w/=1.+.85*min(1.,length(lap));col=mix(col,tongue,smoothstep(px,-px,(length(w/vec2(.72,.25+.95*lick))-1.)*.6));}
      vec2 w=vec2(abs(v.x),v.y);float s1=dot(w-vec2(.42,.14),vec2(.80,-.60)),s2=w.y-.14,h1=max(.6-abs(s1-s2),0.),t=max(s1,s2)+h1*h1*.42-.46;col=mix(col,nose,smoothstep(px,-px,t));}
  }
  float sh=b0.b*shade;vec3 P=pool;
  o=vec4(col*al+P*sh*(1.-al),al+sh*(1.-al));}`;
