const workerNames = {codex:'Codex · ChatGPT', claude:'Claude Code', gemini:'Gemini CLI', agy:'Antigravity CLI'};

function createTeamRoom(api, toast) {
  const el = key => document.getElementById('crew-' + key);
  const post = (path, body) => api('/rudra/api/' + path, {method:'POST', body});
  let profiles, selected = 0, active = false, rotation = 0, timer, frame;
  let paused = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let runs = [], loaded = false, refreshing = false;
  const canvas = el('orbit'), ctx = canvas.getContext('2d');
  const points = Array.from({length: 1350}, (_, i) => {
    const y = 1 - (i + .5) / 675, r = Math.sqrt(1-y*y);
    return [r*Math.cos(i*2.39996), y, r*Math.sin(i*2.39996)];
  });
  let targets = [], drag;
  function paint(time) {
    if (!active) return;
    frame = requestAnimationFrame(paint);
    if (!profiles) return;
    const w=canvas.clientWidth, h=canvas.clientHeight, scale=Math.min(devicePixelRatio,2);
    if (!w || !h) return;
    if (canvas.width!==Math.round(w*scale) || canvas.height!==Math.round(h*scale)) {
      canvas.width=Math.round(w*scale);
      canvas.height=Math.round(h*scale);
    }
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.clearRect(0,0,w,h);
    const radius=Math.min(w*.32,h*.37), cx=w/2, cy=h*.54;
    if (!paused && !drag) rotation += .0018;
    const cos=Math.cos(rotation), sin=Math.sin(rotation);
    function project([x,y,z]) {
      const depth=z*cos-x*sin, s=radius/(1-depth*.15);
      return {x:cx+(x*cos+z*sin)*s,y:cy+y*s,z:depth};
    }
    ctx.fillStyle='#56eaff';
    points.forEach((v,i)=>{
      const p=project(v);
      ctx.globalAlpha=(.44+.32*p.z)*(.79+.21*Math.sin(i+time*.002));
      const size=1.6+.7*p.z;
      ctx.fillRect(p.x,p.y,size,size);
    });
    ctx.globalAlpha=1;
    targets=profiles.agents.map((agent,i)=>{
      const angle=i*Math.PI*2/profiles.agents.length + rotation*.24;
      const z=Math.sin(angle*2+rotation)*.5;
      return {x:cx+Math.cos(angle)*radius*1.12,y:cy+Math.sin(angle)*radius*.95,z,agent,i};
    });
    ctx.strokeStyle='#56cdff55';
    for (const p of targets) {
      ctx.beginPath();ctx.moveTo(p.x,p.y);ctx.lineTo(cx,cy);ctx.stroke();
      const next=targets[(p.i+2)%targets.length];
      ctx.beginPath();ctx.moveTo(p.x,p.y);ctx.lineTo(next.x,next.y);ctx.stroke();
    }
    for (const p of [...targets,{x:cx,y:cy,i:-1,agent:{name:'YOU'}}]) {
      const busy=runs.some(r=>r.role===p.agent.id && r.status==='running');
      const color=busy?'#48ffc2':p.i===selected?'#ffd18a':p.i===-1?'#ffffff':'#56dcff';
      const size=p.i===selected||p.i===-1?9:5+p.z*2;
      ctx.shadowBlur=18;ctx.shadowColor=color;ctx.fillStyle=color;
      ctx.beginPath();ctx.arc(p.x,p.y,size,0,Math.PI*2);ctx.fill();ctx.shadowBlur=0;
      ctx.strokeStyle=color;ctx.beginPath();ctx.arc(p.x,p.y,size+5+(busy?3*Math.sin(time*.004):0),0,Math.PI*2);ctx.stroke();
      ctx.font='600 11px system-ui';ctx.textAlign='center';
      const label=p.agent.name.slice(0,16), width=ctx.measureText(label).width+14;
      const x=Math.max(width/2,Math.min(w-width/2,p.x));
      ctx.fillStyle='#041120ec';ctx.fillRect(x-width/2,p.y+15,width,19);
      ctx.fillStyle=color;ctx.fillText(label,x,p.y+28);
    }
  }
  canvas.onpointerdown=e=>{drag={x:e.clientX,angle:rotation};canvas.setPointerCapture(e.pointerId);};
  canvas.onpointermove=e=>{if(drag) rotation=drag.angle+(e.clientX-drag.x)*.009;};
  canvas.onpointercancel=()=>{drag=null;};
  canvas.onpointerup=e=>{
    if(drag && Math.abs(e.clientX-drag.x)<6) {
      const hit=targets.find(p=>Math.hypot(p.x-e.offsetX,p.y-e.offsetY)<23);
      if(hit) select(hit.i);
    }
    drag=null;
  };
  function pauseLabel(){ el('pause').textContent=paused?'Rotate':'Pause rotation'; }
  el('pause').onclick=()=>{paused=!paused;pauseLabel();};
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
    selected=index;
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
    signature=next;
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
      if(data.workspaces.some(w=>w.id===value)) project.value=value;
      allRuns=data.runs;
      filter();
      el('count').textContent=data.active+' ACTIVE / '+data.slots+' SLOTS';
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
    loadProfiles().catch(report);
    refresh();
    timer=setInterval(()=>refresh(),2000);
    frame=requestAnimationFrame(paint);
  }};
}
