// Coordinates are in CSS pixels. The caller owns the clock and the device scale.
function createVortex() {
  const {sin,cos,sqrt,PI} = Math;
  let seed=5209;
  const rand=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296);
  const palette=['#49fbed','#69caff','#8e8aff','#bc79ff','#cef7ff'];
  const dust=[];
  // Differential winding and varying ribbon widths leave dark channels between arms.
  for(let arm=0;arm<6;arm++) {
    for(let thread=0;thread<13;thread++) {
      const phase=rand()*6.28, spread=(rand()-.5)*.32, shell=.93+rand()*.08;
      const hue=thread===0?4:[0,1,2,3,2,1][arm];
      for(let i=0;i<137;i++) {
        const t=(i+rand())/137, lat=.16+2.89*t;
        const a=arm*PI/3+4.6*lat+.4*sin(lat*2)+spread+
          .074*sin(phase+lat*6)+(rand()-.5)*(thread<8?.058:.55);
        const r=shell+(rand()-.5)*(thread<8?.017:.18);
        dust.push([cos(a)*sin(lat)*r,sin(a)*sin(lat)*r,cos(lat)*r,
          .56+rand()**3*.9,hue,rand()*6.28]);
      }
    }
  }
  for(let i=0;i<2400;i++){
    const a=rand()*6.28, z=rand()*2-1, r=(i<1600?.98:.38)+rand()*.64;
    const p=sqrt(1-z*z)*r;
    dust.push([cos(a)*p,sin(a)*p,z*r,.3+rand()**4, i%5, rand()*6.28]);
  }
  const sprites=new Map();
  function glow(color) {
    if(sprites.has(color)) return sprites.get(color);
    const s=document.createElement('canvas');s.width=s.height=48;
    const c=s.getContext('2d'),g=c.createRadialGradient(24,24,0,24,24,24);
    g.addColorStop(0,color);g.addColorStop(.22,color+'70');g.addColorStop(1,color+'00');
    c.fillStyle=g;c.fillRect(0,0,48,48);sprites.set(color,s);return s;
  }
  return function draw(ctx,cx,cy,R,yaw,pitch,seconds,apps) {
    if(!(R>0))return [];
    ctx.save();
    const u=cos(yaw),v=sin(yaw), b=cos(.07+pitch),d=sin(.07+pitch);
    const scale=Math.min(1.25,Math.max(.64,R/192));
    // Rotate about a tilted polar axis, then project with a finite focal distance.
    let x,y,z;
    function project(X,Y,Z) {
      const h=X*u-Y*v,j=X*v+Y*u,k=j*b-Z*d;
      z=j*d+Z*b;
      const f=R*.972/(1-.235*z);
      x=cx+(h*.8+k*.6)*f;y=cy+(k*.8-h*.6)*f;
    }
    const fog=ctx.createRadialGradient(cx,cy,0,cx,cy,R*1.34);
    for(const [stop,color] of [[0,'#020315'],[.49,'#081333'],[.66,'#16245a'],[.733,'#243f86'],[.745,'#4366df6a'],[.79,'#3945f021'],[1,'#421fa000']])
      fog.addColorStop(stop,color);
    ctx.fillStyle=fog;ctx.fillRect(cx-R*1.34,cy-R*1.34,R*2.68,R*2.68);
    ctx.globalCompositeOperation='lighter';
    const flare=palette.map(glow);
    for(let i=0;i<dust.length;i++){
      const p=dust[i];project(p[0],p[1],p[2]);
      const near=Math.min(1,Math.max(0,z+.13));
      const intensity=(.22+.74*near)*(.82+.18*sin(p[5]+seconds*1.25));
      const size=(p[3]+.4*near)*scale;
      ctx.globalAlpha=intensity;
      ctx.fillStyle=palette[p[4]];
      ctx.fillRect(x-size*.5,y-size*.5,size,size);
      if(i%4===0 && near>0){
        const halo=(i%29===0?16:8)*scale;
        ctx.globalAlpha=intensity*.38;
        ctx.drawImage(flare[p[4]],x-halo,y-halo,halo*2,halo*2);
      }
    }
    ctx.globalCompositeOperation='source-over';
    ctx.globalAlpha=1;
    project(0,0,b<0?-1:1);
    const shadow=ctx.createRadialGradient(x,y,0,x,y,R*.26);
    shadow.addColorStop(0,'#010213');shadow.addColorStop(.38,'#02041be6');shadow.addColorStop(1,'#03062100');
    ctx.fillStyle=shadow;ctx.fillRect(x-R*.26,y-R*.26,R*.52,R*.52);
    const points=apps.map((app,i)=>{
      const h=1-2*(i+.5)/apps.length, a=i*2.39996323;
      const p=sqrt(1-h*h);
      project(cos(a)*p,sin(a)*p,h);
      return {x,y,z,app};
    });
    const ice=glow('#85faff');
    for(const p of points){
      const near=(1+p.z)*.5, r=1.48+near*.82;
      ctx.globalAlpha=.42+near*.58;
      ctx.drawImage(ice,p.x-r*4,p.y-r*4,r*8,r*8);
      ctx.fillStyle='#53eeff';ctx.beginPath();ctx.arc(p.x,p.y,r,0,PI*2);ctx.fill();
      ctx.fillStyle='#fff';ctx.beginPath();ctx.arc(p.x-r*.1,p.y-r*.15,r*.7,0,PI*2);ctx.fill();
    }
    ctx.restore();
    return points;
  };
}
