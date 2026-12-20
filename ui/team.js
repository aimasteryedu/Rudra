const workerNames = {codex:'Codex · ChatGPT', claude:'Claude Code', gemini:'Gemini CLI', agy:'Antigravity CLI'};

function createTeamRoom(api, toast) {
  const el = key => document.getElementById('crew-' + key);
  const post = (path, body) => api('/rudra/api/' + path, {method:'POST', body});
  let profiles, selected = 0, active = false, rotation = 0, timer, frame;
  let paused = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let runs = [], loaded = false, refreshing = false;
  const canvas = el('orbit'), ctx = canvas.getContext('2d');
  const drawVortex=createVortex();
  const space=el('space'), find=el('find'), results=el('results');
  const clamp=(x,min,max)=>Math.max(min,Math.min(x,max));
  let apps=[], selectedApp, points=[], hits=[], hover, drag;
  let pitch=.25, zoom=1, elapsed=0, last=0, dirty=true;
  const mark=()=>{dirty=true;};
  new ResizeObserver(mark).observe(canvas);
  function choose(app){
    selectedApp=app;
    el('info').textContent=app?app.name+' · '+app.source:'Drag to rotate · Select a star';
    el('use').hidden=!app;
    results.hidden=true;
    find.value='';
    zoom=Math.min(zoom,1);changeZoom(0);
    mark();
  }
  async function scan(refresh=false){
    if(el('scan').disabled)return;
    el('scan').disabled=true;
    el('host').textContent='Scanning host…';
    try{
      const data=await api('/rudra/api/team/apps'+(refresh?'?refresh=1':''));
      apps=data.apps;
      document.dispatchEvent(new CustomEvent('orbitInventory',{detail:data}));
      el('host').textContent=data.platform+' host · '+apps.length+' apps'+(data.partial?' · Partial scan, retry Scan':'');
      if(selectedApp)choose(apps.find(a=>a.id===selectedApp.id));
      if(!results.hidden)search();
      mark();
    }catch(error){
      el('host').textContent=apps.length?'Scan failed · Showing last scan':'Scan unavailable';
      if(refresh)report(error);
    }finally{el('scan').disabled=false;}
  }
  el('scan').onclick=()=>scan(true);
  function search(){
    const query=find.value.trim().toLowerCase();
    results.replaceChildren();
    for(const app of apps){
      if(!app.name.toLowerCase().includes(query))continue;
      const b=document.createElement('button');
      b.type='button';b.textContent=app.name;b.title=app.source;
      b.onclick=()=>choose(app);results.append(b);
    }
    if(!results.childElementCount)results.textContent=apps.length?'No matching apps':'No apps detected on the host';
    results.hidden=false;
  }
  find.oninput=find.onfocus=find.onclick=search;
  find.onkeydown=e=>{
    if(e.key==='Enter'){e.preventDefault();results.firstElementChild?.click();}
    if(e.key==='ArrowDown'){e.preventDefault();results.firstElementChild?.focus();}
  };
  find.parentNode.addEventListener('focusout',e=>{
    if(!find.parentNode.contains(e.relatedTarget))results.hidden=true;
  });
  find.parentNode.addEventListener('keydown',e=>{
    if(e.key==='Escape'){find.focus();results.hidden=true;}
  });
  el('use').onclick=async()=>{
    if(!selectedApp)return;
    const goal=el('goal'), text=(goal.value?' ':'')+selectedApp.name+' ';
    if(goal.value.length+text.length>goal.maxLength)return toast('Task is too long','err');
    goal.value+=text;
    if(document.fullscreenElement===space)await document.exitFullscreen();
    goal.focus();goal.scrollIntoView({block:'center',behavior:paused?'instant':'smooth'});
  };
  el('expand').hidden=!document.fullscreenEnabled;
  el('expand').onclick=async()=>{
    try{
      if(document.fullscreenElement===space)await document.exitFullscreen();
      else await space.requestFullscreen();
    }catch(error){report(error);}
  };
  el('expand').innerHTML='<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M2 6V2H6M10 2H14V6M14 10V14H10M6 14H2V10"/></svg>';
  const expandIcon=el('expand').innerHTML;
  document.addEventListener('fullscreenchange',()=>{
    const open=document.fullscreenElement===space;
    el('expand').innerHTML=open?'×':expandIcon;
    el('expand').setAttribute('aria-label',open?'Exit fullscreen':'Expand globe');
  });
  function changeZoom(step){
    zoom=clamp(zoom+step,.65,1.8);
    el('minus').disabled=zoom<=.65;el('plus').disabled=zoom>=1.8;
    mark();
  }
  el('minus').onclick=()=>changeZoom(-.15);
  el('plus').onclick=()=>changeZoom(.15);
  function circle(x,y,r){
    ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);
  }
  function fit(label,max){
    if(ctx.measureText(label).width<=max)return label;
    while(label.length && ctx.measureText(label+'…').width>max) label=label.slice(0,-1);
    return label+'…';
  }
  function paint(time){
    if(!active)return;
    frame=requestAnimationFrame(paint);
    if(!profiles || document.hidden || (!dirty&&(paused||time-last<30)))return;
    const w=canvas.clientWidth,h=canvas.clientHeight,dpr=Math.min(devicePixelRatio,2);
    if(!w||!h)return;
    if(!paused&&!drag){
      const dt=last?Math.min(.08,(time-last)/1000):0;
      rotation+=dt*.045;elapsed+=dt;
    }
    last=time;dirty=false;
    if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){
      canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);
    }
    ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
    const cx=w*.5,cy=h*.5,R=Math.min(w*.34,h*.405),small=w<460;
    points=drawVortex(ctx,cx,cy,R*zoom,rotation,pitch,elapsed,apps);
    hits=[];
    const occupied=[];
    // Offset the two columns so seven people surround the sphere without crossing names.
    profiles.agents.forEach((agent,i)=>{
      const right=i%2===1, side=right?1:-1;
      const count=Math.ceil((profiles.agents.length-(right?1:0))/2);
      const t=((i>>1)+.5)/count-.5;
      const a=t*2.46+.04*Math.sin(elapsed*.3+i);
      const x=cx+side*R*.93*Math.cos(a),y=cy+R*.93*Math.sin(a);
      const busy=runs.some(r=>r.role===agent.id&&r.status==='running');
      const color=busy?'#63ffc4':i===selected?'#ffcd86':'#d8c8ff';
      ctx.font='600 '+(small?11:12)+'px system-ui';
      const label=fit(agent.name,Math.min(146,w*.245)),width=ctx.measureText(label).width+12;
      const lx=right?w-width-6:6,ly=cy+h*t*1.12;
      ctx.strokeStyle=color+'9f';ctx.lineWidth=1;
      ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+side*9,y);
      ctx.lineTo(right?lx:lx+width,ly);ctx.stroke();
      ctx.save();ctx.translate(x,y);ctx.rotate(Math.PI/4);
      ctx.fillStyle=color;ctx.shadowBlur=11;ctx.shadowColor=color;
      ctx.fillRect(-3,-3,6,6);ctx.shadowBlur=0;
      const size=(i===selected?7:5.5)+(busy?1.5*Math.sin(elapsed*3):0);
      ctx.strokeStyle=color;ctx.strokeRect(-size,-size,2*size,2*size);ctx.restore();
      ctx.fillStyle='#060c20ed';ctx.beginPath();ctx.roundRect(lx,ly-11,width,22,6);ctx.fill();
      if(selected===i){ctx.strokeStyle=color+'99';ctx.stroke();}
      ctx.fillStyle=color;ctx.textAlign='center';ctx.textBaseline='middle';
      ctx.fillText(label,lx+width/2,ly);
      hits.push({i,x,y,lx,ly,width});
      occupied.push([lx-4,ly-15,lx+width+4,ly+15],[x-11,y-11,x+11,y+11]);
    });
    const pin=points.find(p=>p.app.id===selectedApp?.id);
    const over=points.find(p=>p.app.id===hover?.id);
    let visible=0;
    ctx.font='500 '+(small?10:11)+'px system-ui';
    const spread=[];
    const stride=Math.ceil(points.length/12);
    for(let j=0;j<stride;j++)for(let i=j;i<points.length;i+=stride)spread.push(points[i]);
    for(const p of [over,pin,...spread]){
      if(!p || (over===pin&&p===pin&&visible))continue;
      const focus=p===over||p===pin;
      if(!focus&&(p.z<.38||visible>=(small?3:6)))continue;
      if(p.x<1||p.y<1||p.x>w||p.y>h)continue;
      if(p.labeled)continue;
      const label=fit(p.app.name,small?88:132),width=ctx.measureText(label).width+12;
      for(const dy of [-20,20,-42,42]){
        const x=clamp(p.x-width/2,4,w-width-4),y=p.y+dy;
        if(y<12||y>h-12||occupied.some(([l,b,r,t])=>x<r&&x+width>l&&y+10>b&&y-10<t))continue;
        ctx.strokeStyle=focus?'#acffff':'#7beaff91';
        ctx.beginPath();ctx.moveTo(p.x,p.y);ctx.lineTo(p.x,y);ctx.stroke();
        ctx.beginPath();ctx.roundRect(x,y-9,width,18,5);ctx.fillStyle='#041021ed';ctx.fill();
        if(focus)ctx.stroke();
        ctx.fillStyle=focus?'#fff':'#a8e8fb';ctx.fillText(label,x+width/2,y);
        occupied.push([x-5,y-14,x+width+5,y+14]);
        hits.push({app:p.app,lx:x,ly:y,width});visible++;p.labeled=true;break;
      }
      if(focus){circle(p.x,p.y,7);ctx.strokeStyle='#89ffff';ctx.stroke();}
      if(visible>=(small?3:6))break;
    }
  }
  function hit(e){
    const x=e.offsetX,y=e.offsetY;
    const label=hits.find(p=>Math.abs(x-p.lx-p.width/2)<p.width/2+2&&Math.abs(y-p.ly)<12);
    if(label)return label;
    let best=e.pointerType==='touch'?16:10,result;
    for(const p of points){
      const d=Math.hypot(x-p.x,y-p.y);
      if(d<best){result=p;best=d;}
    }
    return hits.find(p=>p.i!==undefined&&Math.hypot(x-p.x,y-p.y)<11)||result;
  }
  canvas.onpointerdown=e=>{
    drag={x:e.clientX,y:e.clientY,rotation,pitch,hit:hit(e),id:e.pointerId};
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove=e=>{
    if(!drag){
      const p=hit(e);hover=p?.app;canvas.style.cursor=p?'pointer':'grab';mark();return;
    }
    if(drag.id!==e.pointerId)return;
    rotation=drag.rotation+(e.clientX-drag.x)*.008;
    pitch=clamp(drag.pitch-(e.clientY-drag.y)*.008,-1.55,1.55);mark();
  };
  canvas.onpointerleave=()=>{hover=null;mark();};
  canvas.onpointercancel=()=>{drag=null;mark();};
  canvas.onpointerup=e=>{
    if(!drag||drag.id!==e.pointerId)return;
    if(Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<6){
      const p=drag.hit;
      if(p?.i!==undefined){
        select(p.i);choose(null);
        const a=profiles.agents[p.i];
        el('info').textContent=a.name+' · '+a.id+' · '+(a.isolated?'Private computer':'Shared host');
      }else choose(p?.app);
    }
    drag=null;mark();
  };
  function pauseLabel(){el('pause').textContent=paused?'Rotate':'Pause';}
  el('pause').onclick=()=>{paused=!paused;pauseLabel();mark();};
  pauseLabel();
  function options(target, fallback, value) {
    target.replaceChildren(new Option(fallback,''));
    for (const engine of profiles.engines) target.add(new Option(workerNames[engine],engine));
    if (value && !profiles.engines.includes(value)) target.add(new Option(value+' · unavailable',value));
    target.value=value;
  }
  function limits() {
    el('cpu').disabled=el('ram').disabled=el('machine').value!=='private';
  }
  el('machine').onchange=limits;
  function select(index) {
    selected=index;mark();
    const agent=profiles.agents[index];
    el('name').value=agent.name;
    options(el('engine'),'Use default',agent.engine);
    el('machine').options[1].disabled=!profiles.containers;
    el('machine').value=agent.isolated?'private':'shared';
    el('cpu').value=agent.cpu;
    el('ram').value=agent.ram;
    limits();
    el('target').options[2].textContent=agent.name;
    el('roles').replaceChildren(...profiles.agents.map((a,i)=>{
      const button=document.createElement('button');
      button.className='btn';button.textContent=a.id;
      button.setAttribute('aria-pressed',String(i===index));
      button.onclick=()=>select(i);
      return button;
    }));
  }
  async function loadProfiles(){
    profiles=await api('/rudra/api/team');
    voices();
    select(selected);
    options(el('default'),'First available',profiles.default);
    el('clients').replaceChildren();
    if(profiles.local){
      const enable=document.createElement('button');
      enable.type='button';enable.className='btn';
      enable.textContent=profiles.engines.length?'Disable local jobs':'Enable local CLI jobs';
      enable.onclick=async()=>{
        try {
          if(!profiles.engines.length && !confirm('Allow the installed CLIs to process your workspace files and send task context to selected providers?')) return;
          await post('team/enable',{enabled:!profiles.engines.length});
          await loadProfiles();await refresh();
        }catch(error){report(error);}
      };
      el('clients').append(enable);
    }
    for (const [key,label] of Object.entries(workerNames)) {
      const row=document.createElement('div'), cmd=document.createElement('code');
      cmd.textContent={codex:'codex login',claude:'claude auth login',gemini:'gemini',agy:'agy'}[key];
      row.append(label,cmd);
      if(profiles.local && profiles.clients.includes(key)){
        const sign=document.createElement('button');
        sign.type='button';sign.className='btn btn-xs';sign.textContent='Open sign-in';
        sign.onclick=()=>post('team/login',{client:key}).then(()=>el('settings').close()).catch(report);
        row.append(sign);
      }
      el('clients').append(row);
    }
  }
  function report(error){el('feedback').textContent=error.message;toast(error.message,'err');}
  el('auth').onclick=async()=>{try{await loadProfiles();el('settings').showModal();}catch(e){report(e);}};
  el('apply').onclick=async()=>{
    try{await post('team/config',{id:'default',engine:el('default').value});el('settings').close();await loadProfiles();toast('Team default saved','ok');}catch(e){report(e);}
  };
  el('profile').onsubmit=async e=>{
    e.preventDefault();
    try{
      await post('team/config',{id:profiles.agents[selected].id,name:el('name').value,engine:el('engine').value,
        isolated:el('machine').value==='private',cpu:el('cpu').value,ram:el('ram').value});
      await loadProfiles();toast('Profile saved for new tasks','ok');
    }catch(error){report(error);}
  };
  const speech=window.speechSynthesis;
  function voices(){
    const current=el('voice').value;
    el('voice').replaceChildren(new Option('Device voice',''));
    if(profiles?.speech) el('voice').add(new Option('Local neural voice','neural'));
    el('voice').disabled=el('speak').disabled=!profiles?.speech&&!speech;
    for(const voice of speech?.getVoices() || []) el('voice').add(new Option(voice.name,voice.voiceURI));
    el('voice').value=current;
  }
  voices();
  if(speech) speech.onvoiceschanged=voices;
  else el('voice').disabled=el('speak').disabled=true;
  let player, speechSequence=0;
  async function read(text){
    if(el('voice').value==='neural'){
      const sequence=++speechSequence;
      player?.pause();
      try{
        const res=await fetch('/rudra/api/team/speech',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:text.slice(0,2000)})});
        if(!res.ok) throw new Error('Local speech service unavailable');
        const blob=await res.blob();
        if(sequence!==speechSequence)return;
        if(player)URL.revokeObjectURL(player.src);
        player=new Audio(URL.createObjectURL(blob));
        await player.play();
      }catch(error){report(error);}
      return;
    }
    if (!speech) return;
    const message=new SpeechSynthesisUtterance(text.slice(0,2000));
    const voice=speech.getVoices().find(v=>v.voiceURI===el('voice').value);
    if(voice){message.voice=voice;message.lang=voice.lang;}
    speech.speak(message);
  }
  el('quiet').onclick=()=>{el('speak').checked=false;speechSequence++;player?.pause();speech?.cancel();};
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if (!Recognition) el('mic').disabled=true;
  let listening;
  el('mic').onclick=()=>{
    if(listening){listening.stop();return;}
    listening=new Recognition();
    listening.lang=navigator.language;
    listening.onresult=e=>{el('goal').value+=e.results[0][0].transcript;};
    listening.onend=()=>{listening=null;el('mic').textContent='Dictate';};
    listening.onerror=e=>report(new Error('Microphone: '+e.error));
    listening.start();el('mic').textContent='Stop';
  };
  let signature='', seen=new Set();
  function conversation(){
    const next=JSON.stringify(runs);
    if (signature===next) return;
    signature=next;mark();
    const thread=el('thread');
    const end=thread.scrollHeight-thread.scrollTop-thread.clientHeight<50;
    thread.replaceChildren();
    if(!runs.length){
      const empty=document.createElement('p');
      empty.textContent=el('project').value?'Send a task to start a conversation.':'Create a workspace or select one from the Hub.';
      thread.append(empty);
    }
    for (const run of [...runs].reverse()) {
      const row=document.createElement('article');
      const heading=document.createElement('strong'), meta=document.createElement('small');
      heading.textContent=run.agent||'Assistant';
      meta.textContent=' · '+workerNames[run.engine]+' · '+run.status;
      const task=document.createElement('p');task.textContent=run.prompt;
      row.append(heading,meta,task);
      if(run.result){
        const answer=document.createElement('p');answer.textContent=run.result;row.append(answer);
        if(speech||profiles?.speech){
          const play=document.createElement('button');play.className='btn btn-xs';play.textContent='Read aloud';
          play.onclick=()=>read(run.result);row.append(play);
        }
        if(loaded && run.status==='done' && !seen.has(run.id) && el('speak').checked) read(run.result);
        seen.add(run.id);
      }
      thread.append(row);
    }
    loaded=true;
    if(end) thread.scrollTop=thread.scrollHeight;
  }
  let allRuns=[];
  function filter(){
    runs=allRuns.filter(r=>r.workspace===el('project').value && r.kind==='task');
    conversation();
  }
  el('project').onchange=()=>{loaded=false;signature='';filter();};
  async function refresh(preferred){
    if(refreshing && !preferred) return;
    refreshing=true;
    try{
      const data=await api('/rudra/api/workspaces');
      const project=el('project'), value=preferred||project.value;
      project.replaceChildren(...data.workspaces.map(w=>new Option(w.name,w.id)));
      if(!data.workspaces.length) project.add(new Option('No workspace yet',''));
      if(data.workspaces.some(w=>w.id===value)) project.value=value;
      allRuns=data.runs;
      filter();
      el('count').textContent=data.active+' active / '+data.slots+(data.slots===1?' slot':' slots');
      el('live').textContent=data.worker_ready?'Worker available':'Worker offline';
      el('send').disabled=!data.worker_ready||!project.value;
      el('feedback').textContent=data.worker_ready?'':'Enable the workspace worker on the host and sign in to a supported CLI.';
    }catch(error){el('live').textContent='Disconnected';el('feedback').textContent=error.message;}
    finally{refreshing=false;}
  }
  el('new').onclick=async()=>{
    const name=prompt('Workspace name');
    if(!name?.trim())return;
    try{const item=await post('workspaces',{name});await refresh(item.id);}catch(error){report(error);}
  };
  el('compose').onsubmit=async e=>{
    e.preventDefault();
    const team=el('target').value;
    el('send').disabled=true;
    try{
      await post('workspaces/run',{workspace:el('project').value,team,
        role:team==='solo'?profiles.agents[selected].id:'Assistant',prompt:el('goal').value});
      el('goal').value='';
    }catch(error){report(error);}
    finally{await refresh();}
  };
  return {activate(enabled){
    active=enabled;clearInterval(timer);cancelAnimationFrame(frame);
    if(!enabled){speechSequence++;player?.pause();listening?.stop();speech?.cancel();return;}
    loaded=false;signature='';
    scan();mark();last=0;
    loadProfiles().catch(report);
    refresh();
    timer=setInterval(()=>refresh(),2000);
    frame=requestAnimationFrame(paint);
  }};
}
