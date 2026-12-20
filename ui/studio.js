function setupStudio(api, switchView) {
  const get=id=>document.getElementById(id);
  const reduce=matchMedia('(prefers-reduced-motion: reduce)');
  const stage=get('sky'), ctx=stage.getContext('2d'), draw=createVortex();
  let apps=[], last=-1000, elapsed=0, phase=0, dirty=true, px=0, py=0;
  for(const id of ['team-jump','open-orbit','orbit-readout']) get(id).onclick=()=>switchView('team');
  const stars=Array.from({length:460},()=>[Math.random(),Math.random(),Math.random()]);
  function inventory(data){
    apps=data.apps;
    get('orbit-readout').textContent=apps.length+(data.partial?' apps · Partial scan ↗':' apps in orbit ↗');
    dirty=true;
  }
  api('/rudra/api/team/apps').then(inventory).catch(()=>{});
  document.addEventListener('orbitInventory',e=>inventory(e.detail));
  stage.onpointermove=e=>{
    px=e.offsetX/stage.clientWidth-.7;
    py=e.offsetY/stage.clientHeight-.5;
  };
  stage.onpointerleave=()=>{px=py=0;};
  new ResizeObserver(()=>dirty=true).observe(stage);
  function render(t){
    requestAnimationFrame(render);
    if(document.hidden || !stage.clientWidth || (reduce.matches&&!dirty) || t-last<42)return;
    const dt=reduce.matches?0:Math.min(.08,(t-last)/1000);
    elapsed+=dt;last=t;dirty=false;
    const w=stage.clientWidth,h=stage.clientHeight,k=Math.min(2,devicePixelRatio);
    if(stage.width!==Math.round(w*k)||stage.height!==Math.round(h*k)){
      stage.width=Math.round(w*k);stage.height=Math.round(h*k);
    }
    ctx.setTransform(k,0,0,k,0,0);ctx.clearRect(0,0,w,h);
    const mobile=w<570, x=w*(mobile?.69:.745),y=h*(mobile?.32:.5),r=Math.min(h*(mobile?.28:.436),w*.23);
    ctx.fillStyle='#cedfff';
    for(const [a,b,c] of stars){
      ctx.globalAlpha=c*.8;ctx.fillRect(a*w,b*h,c*1.6,c*1.6);
    }
    ctx.globalAlpha=1;
    ctx.save();ctx.translate(x,y);ctx.rotate(-.21);
    for(let i=0;i<5;i++){
      const rx=r*(1.32+i*.41),ry=r*(.48+i*.13);
      ctx.beginPath();ctx.ellipse(0,0,rx,ry,0,0,Math.PI*2);
      ctx.strokeStyle=i%2?'#9895ff44':'#7598ff33';ctx.stroke();
      for(let n=0;n<4;n++){
        const a=elapsed*.05+i*1.13+n*1.57;
        ctx.beginPath();ctx.arc(rx*Math.cos(a),ry*Math.sin(a),n?1:2,0,Math.PI*2);
        ctx.fillStyle=n?'#b7b9ff':'#84ebff';ctx.fill();
      }
    }
    ctx.restore();
    phase+=(px-phase)*.06;
    draw(ctx,x,y,r,elapsed*.045+phase*.6,.32+py*.2,elapsed,apps);
  }
  requestAnimationFrame(render);
  const groups={
    hub:['Devices','Schedules','Workspaces'],models:['Planner','Custom providers','Presets','Catalog','FreeLLMAPI','Local','Vault'],
    safety:['Limits','Consent','App notes'],voice:['Transcription','Speech models','MCP server'],
    doctor:['Health','Brain logs','Eye logs','Configuration']
  };
  for(const [key,names] of Object.entries(groups)){
    const section=get('view-'+key), panels=[...section.querySelectorAll('.panel')];
    const nav=document.createElement('nav');
    nav.className='section-nav';nav.ariaLabel='Jump to section';
    panels.forEach((panel,i)=>{
      const title=panel.querySelector('.panel-title');
      if(!title)return;
      const b=document.createElement('button');
      b.textContent=names[i]||title.textContent.trim();
      b.onclick=()=>{
        panel.scrollIntoView({block:'start',behavior:reduce.matches?'instant':'smooth'});
        panel.tabIndex=-1;panel.focus({preventScroll:true});
        if(!reduce.matches)panel.animate([{borderColor:'#bab6ff'},{borderColor:'#343653'}],{duration:950});
      };
      nav.append(b);
    });
    section.prepend(nav);
  }
  const logo=document.querySelector('.brand-orb-wrap');
  logo.innerHTML='<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2.4"><g transform="translate(24 24)">'+[0,60,120].map(a=>'<ellipse rx="21" ry="8" transform="rotate('+a+')"/>').join('')+'<circle r="4" fill="white" stroke="none"/></g></svg>';
  return {_resize(){dirty=true;},setState(state){
    get('hero-state-label').textContent=({ready:'Brain ready',running:'Executing task',offline:'Brain on standby',external:'External brain',booting:'Starting services',consent:'Waiting for approval',error:'Check diagnostics',geo:'Rudra EYE live'})[state]||state;
    get('hero-state-label').dataset.status=state;
  }};
}
