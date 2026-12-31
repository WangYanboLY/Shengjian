'use strict';
const $=id=>document.getElementById(id), q=s=>document.querySelector(s);
let token=location.hash.slice(1);
try{if(token)sessionStorage.setItem('session',token);else token=sessionStorage.getItem('session')}catch{}
if(location.hash)history.replaceState(null,'','/');
const paths={
  wave:'M3 9v6M7 5v14M12 2v20M17 6v12M21 9v6',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M9 9a3 3 0 1 1 4 2.83c-1 .5-1 1.2-1 2.1 M12 17h.01',
  sliders:'M4 5h5m4 0h7M4 12h10m4 0h2M4 19h2m4 0h10M9 3v4m9 3v4M7 17v4',
  close:'M6 6l12 12M6 18 18 6',x:'M6 6l12 12M6 18 18 6',minus:'M5 12h14',plus:'M5 12h14M12 5v14',
  pen:'M15 5l4 4M3 21l5-1L21 7a1.7 1.7 0 0 0 0-2l-2-2a1.6 1.6 0 0 0-2 0L4 16zM13 21h8',
  high:'M3 20h9M6 16l4-6 8-8 4 4-8 8-6 4zm4-6 4 4',
  play:'M7 4l12 8-12 8z',pause:'M6 4h4v16H6zM14 4h4v16h-4z',
  down:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',up:'M12 16V3M7 8l5-5 5 5M4 16v5h16v-5',
  lines:'M4 5h16M4 11h10M4 17h6M15 15l3 3 3-3M18 9v9'
};
function icon(el,key,title){
  if(title!==undefined)el.textContent=title;
  const old=el.querySelector('svg');if(old)old.remove();
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const path=document.createElementNS(svg.namespaceURI,'path');
  svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
  path.setAttribute('d',paths[key]);svg.append(path);el.prepend(svg);
}
document.querySelectorAll('[data-icon]').forEach(el=>icon(el,el.dataset.icon));
const mac=navigator.platform.toLowerCase().includes('mac'),audio=$('audio'),draft=$('draft');
const example='我刚才又想了一下，这件事其实挺简单的。咱们【明天下午】在书店门口见｜你看行吗？';
const homeNote='关闭前请导出需要保留的音频。朗读稿不会保存。';
let cfg,voice,persona,rate=1,job=null,timer=null,opened=0,files=[],sampleToken=0;
let take=null,recent=null,earlier=null,swapping=false,last='',samples=[];
let memory='',isEditing=false,pendingConfig=false,editTicket=0;
const show=(id,yes)=>$(id).hidden=!yes;
const text=(id,s)=>$(id).textContent=s;
function msg(s,bad=false){text('notice',s||homeNote);$('notice').classList.toggle('danger',bad)}
function fault(e){
  const diag=Array.from(document.querySelectorAll('dialog[open] .error')).at(-1);
  const value=e.message||String(e);
  if(diag)diag.textContent=value;
  else if(!$('onboarding').hidden)text('firstError',value);
  else msg(value,true);
}
function action(id,fn){
  $(id).addEventListener('click',async ev=>{try{await fn(ev)}catch(e){fault(e)}});
}
async function request(path,data,blob=false,signal){
  const headers={'X-Shengjian':token||''};
  const opts={headers,method:data===undefined?'GET':'POST',cache:'no-store',credentials:'omit',redirect:'error',signal};
  if(data!==undefined){
    headers['Content-Type']=data instanceof Blob?'application/octet-stream':'application/json';
    opts.body=data instanceof Blob?data:JSON.stringify(data);
  }
  let r;
  try{r=await fetch('/'+path,opts)}catch{throw Error('与本机声笺的连接已断开。请退出后重新打开。')}
  if(!r.ok){const body=await r.json().catch(()=>({}));throw Error(body.error||'本机会话已失效。请关掉这个窗口并重新打开声笺。')}
  return blob?r.blob():r.json();
}
function openPanel(id){
  const dialog=$(id);const err=dialog.querySelector('.error');if(err)err.textContent='';
  if(!dialog.open)dialog.showModal();
}
function shut(id){if($(id).open)$(id).close()}
document.querySelectorAll('.close').forEach(el=>el.addEventListener('click',()=>el.closest('dialog').close()));
function confirmAction(title,body){
  return new Promise(resolve=>{
    text('confirmTitle',title);text('confirmBody',body);
    const d=$('confirmDialog');d.returnValue='';d.addEventListener('close',()=>resolve(d.returnValue==='yes'),{once:true});
    $('yes').onclick=()=>d.close('yes');openPanel('confirmDialog');
  });
}
const stamp=n=>Math.floor((n||0)/60)+':'+String(Math.floor((n||0)%60)).padStart(2,'0');
function barIcon(el,values){
  for(const n of values){const i=document.createElement('i');i.style.height=n+'px';el.append(i)}
}
const motif=q('.motif');
barIcon(motif,[5,10,17,8,25,35,24,13,29,50,40,17,23,44,67,81,59,37,20,34,55,40,21,31,17,13,22,12,7,5]);
[...motif.children].forEach((e,i)=>{e.style.opacity=String(.28+.72*Math.sin(Math.PI*i/29));if(i===17)e.style.background='#f3ac74'});
function refs(el,auto,preferred){
  el.replaceChildren();
  if(auto)el.add(new Option('随稿件自动选择','auto'));
  voice.refs.forEach((r,i)=>{
    const name=(r.key==='casual'?'日常':r.key==='bright'?'讲述':(r.question?'问句':'片段')+' '+(i+1));
    el.add(new Option(name+(r.seconds?' · '+r.seconds.toFixed(1)+' 秒':''),r.key));
  });
  if([...el.options].some(o=>o.value===preferred))el.value=preferred;
}
function refreshStyles(){
  const group=$('choices');const old=group.scrollTop;group.replaceChildren();
  const shapes=[[5,11,18,10,15,7,4],[5,8,12,15,12,8,5],[8,15,6,14,7,16,7],[6,17,9,6,18,14,9]];
  cfg.personas.forEach((p,i)=>{
    const b=document.createElement('button'),icon=document.createElement('div'),label=document.createElement('span');
    b.className='choice';b.setAttribute('aria-pressed',String(persona.id===p.id));
    b.title=p.name+' · '+p.speed.toFixed(2)+'×';icon.className='bars';barIcon(icon,shapes[i%4]);label.textContent=p.name;
    b.append(icon,label);group.append(b);
    b.onclick=async()=>{persona=p;rate=p.speed;refreshStyles();update();try{await persist()}catch(e){fault(e)}};
  });
  group.scrollTop=old;
  const selected=group.querySelector('[aria-pressed=true]');
  if(selected&&selected.offsetTop+selected.clientHeight>group.scrollTop+group.clientHeight+group.offsetTop)
    group.scrollTop+=selected.getBoundingClientRect().bottom-group.getBoundingClientRect().bottom+2;
}
async function persist(){
  await request('select',{personas:cfg.personas,speaker:voice?.id||'',active:persona.id});
}
const details=()=>({speaker:voice?.id||'',style:{...persona,speed:rate},text:draft.value.trim()});
function update(){
  const len=Array.from(draft.value.replace(/[\s【】｜‖]/gu,'')).length;
  text('count',len.toLocaleString()+' 字');
  const valid=/[\p{L}\p{N}]/u.test(draft.value);
  const have=!!voice;
  $('speak').disabled=!valid||!have||!!job||swapping||isEditing;
  $('clear').disabled=!draft.value;
  $('rewriteOpen').disabled=!valid;
  $('stress').disabled=draft.selectionStart===draft.selectionEnd;
  $('suggest').disabled=!valid;
  const current=JSON.stringify(details());
  icon($('speak'),'wave',last===current&&take?'重新生成':'生成语音');
  const old=!!take&&take.id===earlier?.id;
  const speaker=take&&cfg.voices.find(v=>v.id===take.speaker);
  text('take',!take?'试听':old?'上一版':earlier?'最新版':last===current?'合成结果':'上次生成');
  text('takeNote',take?[speaker?.name,take.name,take.rate?take.rate.toFixed(2)+'×':'',last!==current&&!old?'稿件或设置已变':''].filter(Boolean).join(' · '):'生成后可拖动波形试听');
  $('takeNote').title=$('takeNote').textContent;
  show('swap',!!earlier);$('swap').disabled=!!job||swapping;
  text('swap',old?'听最新版':'听上一版');
  $('export').disabled=$('toggle').disabled=q('#wave input').disabled=!take||!!job||swapping;
  text('speed',rate.toFixed(2)+'×');
  $('slower').disabled=rate<=.78;$('faster').disabled=rate>=1.3;
  if(have&&persona){
    text('short','短停 '+(voice.profile.short*persona.gap).toFixed(2)+'s');
    text('long','长停 '+(voice.profile.long*persona.gap).toFixed(2)+'s');
  }
}
function render(state){
  cfg=state;
  voice=cfg.voices.find(v=>v.id===cfg.selected)||cfg.voices[0];
  persona=cfg.personas.find(p=>p.id===cfg.active)||cfg.personas[0];rate=persona.speed;
  const setup=!cfg.ready, welcome=setup||!voice;
  show('workspace',!welcome);show('onboarding',welcome);
  const platform=cfg.backend==='mlx'?'Apple 芯片':'CPU';
  text('location',setup?'首次准备':'语音仅在本机 · '+platform);
  text('credits','语音合成使用 '+(cfg.backend==='mlx'?'Qwen3-TTS 和 MLX Audio':'ZipVoice 和 sherpa-onnx')+'。语音识别使用 FunAudioLLM 的 SenseVoiceSmall。语调调节使用 Praat。多音字、数字和词界可能有偏差。');
  text('shortcut',mac?'⌘ ↩  生成    ·    ⌘ S  导出':'Ctrl ↵  生成    ·    Ctrl S  导出');
  if(welcome){
    text('welcomeTag',setup?'第一步 · 本机准备':'第二步 · 添加声音');
    text('welcomeTitle',setup?'从一段录音开始':'让声笺听一听你的声音');
    text('welcomeBody',setup?'准备好约十分钟的中文独白。声笺会从中选取干净的原声，测量你的语速和停顿，生成四种可调的说话方式。':'选择一份长录音或多条短录音。软件会自动转写、挑选参考和分析语气。你的录音始终留在这台电脑。');
    show('installAction',setup);show('addAction',!setup);
    const gb=(cfg.download/1e9).toFixed(1);
    text('space','首次从公开源下载约 '+gb+' GB，支持续传。以后可离线朗读。');
  }else{
    const sel=$('voice');sel.replaceChildren();
    cfg.voices.forEach(v=>sel.add(new Option(v.name,v.id)));sel.value=voice.id;
    refreshStyles();update();draw();
  }
}
function progress(st){
  const secs=(Date.now()-opened)/1000;
  const t=st.message||'正在本机准备';
  text('message',t);text('elapsed','已用 '+stamp(secs));
  text('detail',st.detail||'取消会保留上次的音频。合成速度取决于本机性能和文字长度。');
  text('firstMessage',t);text('firstDetail',(st.detail||'')+'   ·   '+stamp(secs));
  document.querySelectorAll('progress').forEach(x=>x.value=st.fraction||0);
}
function running(active){
  const welcome=!$('onboarding').hidden;
  show('busy',active);show('playing',!active);
  show('firstJob',active&&welcome);
  if(welcome){show('installAction',!active&&!cfg.ready);show('addAction',!active&&cfg.ready)}
  for(const el of document.querySelectorAll('.desk'))el.inert=active;
  update();
}
async function poll(){
  if(!job)return;
  try{
    const st=await request('job');
    if(!job)return;
    if(st.running){progress(st);timer=setTimeout(poll,st.kind==='enroll'?900:400);return}
    job=null;running(false);
    if(st.error)throw Error(st.error);
    if(st.audio){await loadTake(st.audio);recent=st.audio;earlier=st.previous;last=JSON.stringify(details());msg();update()}
    else{render(await request('state'));msg('已在本机准备好声音。可在“管理”中试听原声。')}
  }catch(e){job=null;running(false);fault(e)}
}
async function start(kind,body){
  audio.pause();opened=Date.now();text('firstError','');msg();
  job={kind};running(true);progress({});
  try{const data=await request(kind,body);job.id=data.id;await poll()}
  catch(e){job=null;running(false);throw e}
}
for(const id of ['cancel','cancelInitial'])action(id,async()=>{
  if(!job)return;
  if(job.upload)job.aborted=true;
  await request('cancel',{});
});
action('install',()=>start('install',{}));
action('speak',()=>start('say',{...details(),reuse:!!last&&last!==JSON.stringify(details())}));
$('voice').onchange=async e=>{
  voice=cfg.voices.find(v=>v.id===e.target.value);update();audio.pause();try{await persist()}catch(ex){fault(ex)}
};
action('helpOpen',()=>openPanel('helpDialog'));
for(const id of ['begin','add'])action(id,()=>{
  files=[];$('files').value='';$('consent').checked=false;
  $('voiceName').value='我的声音'+(cfg.voices.length?' '+(cfg.voices.length+1):'');
  fileView();openPanel('importDialog');
});
function fileView(){
  const size=files.reduce((n,f)=>n+f.size,0);
  text('filenames',files.length?files.length+' 个文件，合计 '+(size/1e6).toFixed(1)+' MB':'点按或把录音拖到这里');
  $('importGo').disabled=!files.length||!$('consent').checked||!$('voiceName').value.trim();
}
action('drop',()=>$('files').click());
$('files').onchange=e=>{files=Array.from(e.target.files);fileView()};
$('consent').onchange=$('voiceName').oninput=fileView;
const drop=$('drop');
for(const type of ['dragenter','dragover','dragleave','drop'])drop.addEventListener(type,e=>{
  e.preventDefault();drop.classList.toggle('hover',type==='dragenter'||type==='dragover');
  if(type==='drop'){files=Array.from(e.dataTransfer.files);fileView()}
});
window.addEventListener('dragover',e=>e.preventDefault());window.addEventListener('drop',e=>e.preventDefault());
action('importGo',async()=>{
  const ok=$('consent').checked;if(!ok||!files.length)return;
  const name=$('voiceName').value.trim();shut('importDialog');text('firstError','');
  audio.pause();job={upload:true};opened=Date.now();running(true);
  try{
    progress({message:'正在本机读取录音'});
    const {tag}=await request('upload',{name,count:files.length,consent:ok,quiet:$('quiet').checked});
    for(let i=0;i<files.length;i++){
      if(job.aborted)throw Error('已取消导入。');
      progress({message:'正在读取第 '+(i+1)+' / '+files.length+' 条录音',fraction:i/files.length*.04});
      await request('source/'+tag,files[i]);
    }
    if(job.aborted)throw Error('已取消导入。');
    await start('enroll',{tag});
  }catch(e){job=null;running(false);await request('cancel',{}).catch(()=>{});throw e}
  finally{files=[];$('files').value=''}
});
function sync(){
  const bg=$('backdrop'),str=draft.value;bg.replaceChildren();let at=0;
  for(const m of str.matchAll(/【[^【】\n]+】|[｜‖]/gu)){
    bg.append(str.slice(at,m.index));
    const n=document.createElement('mark');n.textContent=m[0];if(m[0].length===1)n.className='break';
    bg.append(n);at=m.index+m[0].length;
  }
  bg.append(str.slice(at)+'\n');bg.scrollTop=draft.scrollTop;
  if(cfg)update();
}
draft.oninput=sync;
draft.onscroll=()=>{$('backdrop').scrollTop=draft.scrollTop};
draft.oncompositionstart=()=>{isEditing=true;update()};
draft.oncompositionend=()=>{isEditing=false;sync()};
for(const name of ['select','keyup','mouseup'])draft.addEventListener(name,()=>{$('stress').disabled=draft.selectionStart===draft.selectionEnd});
function insert(s,a=0,b=draft.value.length,select=0){
  const next=draft.value.slice(0,a)+s+draft.value.slice(b);
  if(next.length>16000)throw Error('请分段处理超过 16000 字的稿件。');
  draft.focus();draft.setSelectionRange(a,b);
  if(!document.execCommand('insertText',false,s)||draft.value!==next)draft.value=next;
  draft.setSelectionRange(select?a+(select===1?1:0):a+s.length,a+s.length-(select===1?1:0));
  sync();
}
action('fill',()=>insert(example));action('clear',()=>insert(''));
action('stress',()=>{
  const v=draft.value,a=draft.selectionStart,b=draft.selectionEnd,x=v.slice(a,b);
  if(!x)return;
  if(v[a-1]==='【'&&v[b]==='】')return insert(x,a-1,b+1,2);
  if(x.includes('【')||x.includes('】'))return insert(x.replace(/[【】]/gu,''),a,b,2);
  if(/[｜‖\n]/u.test(x))throw Error('请在同一段内选中一个词。');
  if(v.slice(0,a).lastIndexOf('【')>v.slice(0,a).lastIndexOf('】'))throw Error('这个词已有重读标记。');
  insert('【'+x+'】',a,b,1);
});
for(const [id,ch] of [['short','｜'],['long','‖']])action(id,()=>{
  const v=draft.value;let i=draft.selectionEnd;
  if(v.slice(0,i).lastIndexOf('【')>v.slice(0,i).lastIndexOf('】')&&v.indexOf('】',i)>=i)i=v.indexOf('】',i)+1;
  let a=i,b=i;while(a&&'｜‖'.includes(v[a-1]))a--;while(b<v.length&&'｜‖'.includes(v[b]))b++;
  insert(ch,a,b);
});
action('suggest',async()=>{
  const raw=draft.value;const result=await request('suggest',{speaker:voice.id,text:raw});
  if(draft.value!==raw)return;
  if(result.count){insert(result.text);msg('已建议 '+result.count+' 处停顿。可直接编辑或撤销。')}
  else msg('没有找到足够明确的新停顿，原稿已保留。');
});
for(const [id,n] of [['slower',-1],['faster',1]])action(id,()=>{rate=Math.max(.78,Math.min(1.30,Math.round((rate+n*.05)*100)/100));update()});

const wave=q('#wave canvas'),seek=q('#wave input');
function draw(){
  const w=wave.clientWidth,h=wave.clientHeight;if(!w||!h)return;
  const d=devicePixelRatio||1;
  wave.width=Math.round(w*d);wave.height=Math.round(h*d);
  const ctx=wave.getContext('2d');ctx.scale(d,d);
  const n=Math.max(4,Math.min(320,Math.floor(w/4.7))),step=w/n;
  for(let i=0;i<n;i++){
    const fraction=i/n, value=samples[Math.floor(fraction*samples.length)]||0;
    const high=Math.max(3,value*(h-2));
    ctx.fillStyle=samples.length?(fraction<Number(seek.value)/1000?'#5545b9':'#b7afe5'):'#dddded';
    ctx.beginPath();ctx.roundRect(i*step+.9,(h-high)/2,Math.max(1,step-1.8),high,2);ctx.fill()
  }
}
new ResizeObserver(draw).observe(wave);
function timing(){
  text('clock',stamp(audio.currentTime)+' / '+stamp(audio.duration));
  seek.value=Math.round(audio.currentTime/Math.max(.1,audio.duration||0)*1000);draw();
}
audio.addEventListener('timeupdate',timing);audio.addEventListener('loadedmetadata',timing);
for(const name of ['play','pause','ended'])audio.addEventListener(name,()=>{
  const off=audio.paused||audio.ended;icon($('toggle'),off?'play':'pause');
  $('toggle').setAttribute('aria-label',off?'播放':'暂停');
});
seek.oninput=()=>{if(take)audio.currentTime=Number(seek.value)/1000*audio.duration;draw()};
async function loadTake(meta){
  const blob=await request('audio/'+meta.id,undefined,true);
  const data=await blob.arrayBuffer();
  const pcm=new Int16Array(data,44);
  samples=Array.from({length:360},(_,i)=>{
    const from=Math.floor(pcm.length*i/360),to=Math.floor(pcm.length*(i+1)/360);
    let energy=0;for(let j=from;j<to;j++)energy+=(pcm[j]/32768)**2;
    return Math.min(1,1.8*Math.pow(energy/Math.max(1,to-from),.25));
  });
  if(audio.src)URL.revokeObjectURL(audio.src);
  audio.src=URL.createObjectURL(blob);audio.load();
  take=meta;seek.value=0;timing();
}
action('swap',async()=>{
  if(!earlier||swapping||job)return;
  const other=take.id===earlier.id?recent:earlier;
  swapping=true;audio.pause();update();
  try{
    await loadTake(other);
    msg('现在试听和导出的是'+(other.id===earlier.id?'上一版':'最新版')+'。朗读稿和设置保持不变。');
    if(!$('voiceDialog').open)await audio.play().catch(()=>{});
  }finally{swapping=false;update()}
});
action('toggle',async()=>{if(!take)return;if(audio.paused){$('raw').pause();await audio.play()}else audio.pause()});
action('export',async()=>{
  if(!take)return;
  const name='声笺-'+(earlier?(take.id===earlier.id?'上一版-':'最新版-'):'')+new Date().toISOString().slice(0,19).replace(/[T:]/gu,'-')+'.wav';
  if(window.webkit?.messageHandlers?.saveAudio){
    window.webkit.messageHandlers.saveAudio.postMessage({id:take.id,name});
  }else{
    const a=document.createElement('a');a.href=audio.src;a.download=name;document.body.append(a);a.click();a.remove();
  }
});
window.exportStatus=(ok)=>msg(ok?'音频已导出。':'文件保存失败，请检查位置和权限。',!ok);
window.addEventListener('keydown',e=>{
  if(!(e.ctrlKey||e.metaKey)||e.isComposing||q('dialog[open]'))return;
  if(e.key==='Enter'){e.preventDefault();if(!$('workspace').hidden)$('speak').click()}
  if(e.key.toLowerCase()==='s'){e.preventDefault();$('export').click()}
  if(e.key.toLowerCase()==='p'){e.preventDefault();$('toggle').click()}
});
const limits=[
  ['speed','语速',.78,1.3,.01,'×'],['pitch','整体音高',-2.4,2.4,.1,' 半音'],
  ['expression','语调起伏',.78,1.24,.01,'×'],['gap','停顿长度',.72,1.38,.01,'×'],['focus','重读力度',.65,1.35,.01,'×']
];
for(const [key,caption,lo,hi,step,unit] of limits){
  const row=document.createElement('label'),el=document.createElement('input'),out=document.createElement('output');
  el.type='range';el.id='adjust-'+key;el.min=lo;el.max=hi;el.step=step;
  el.oninput=()=>out.value=Number(el.value).toFixed(step===.1?1:2)+unit;
  row.append(caption,el,out);$('ranges').append(row);
}
function putStyle(p){
  $('personaName').value=p.name;$('personaNote').value=p.note;
  refs($('anchor'),true,p.ref);
  for(const [key] of limits){const el=$('adjust-'+key);el.value=p[key];el.oninput()}
}
action('tune',()=>{
  const preset=cfg.defaults.find(d=>d.id===persona.id);
  show('resetStyle',!!preset);show('removeStyle',!preset);
  putStyle({...persona,speed:rate});openPanel('tuneDialog');
});
action('resetStyle',()=>putStyle(cfg.defaults.find(d=>d.id===persona.id)||cfg.defaults[0]));
async function saveStyle(add){
  const values=Object.fromEntries(limits.map(([key])=>[key,Number($('adjust-'+key).value)]));
  let name=$('personaName').value.trim();
  if(!name)throw Error('给这个人格起个名字。');
  if(add&&name===persona.name)name=(name.slice(0,16)+' · 副本');
  if(cfg.personas.some(d=>d.name===name&&(add||d.id!==persona.id)))throw Error('这个名字已在使用。请换一个。');
  const p={name,id:add?'p'+crypto.randomUUID().replaceAll('-',''):persona.id,...values,
           ref:$('anchor').value,note:$('personaNote').value};
  const items=add?[...cfg.personas,p]:cfg.personas.map(d=>d.id===p.id?p:d);
  await request('select',{speaker:voice.id,active:p.id,personas:items});
  cfg.personas=items;persona=p;rate=p.speed;shut('tuneDialog');refreshStyles();update();
  msg('已保存“'+name+'”。切换人格不需要重新录音。');
}
action('newStyle',()=>saveStyle(true));action('styleSave',()=>saveStyle(false));
action('removeStyle',async()=>{
  if(!await confirmAction('删除这个人格？','会删除“'+persona.name+'”的设置，录音和其他人格都保留。'))return;
  cfg.personas=cfg.personas.filter(d=>d.id!==persona.id);persona=cfg.personas[0];rate=persona.speed;
  await persist();shut('tuneDialog');refreshStyles();update();
});
async function listen(){
  const key=++sampleToken;
  const data={speaker:voice.id,ref:$('refPick').value};
  $('raw').pause();$('voiceSave').disabled=true;$('refText').value='';
  const [blob,trans]=await Promise.all([request('sample',data,true),request('transcript',data)]);
  if(key!==sampleToken)return;
  if($('raw').src)URL.revokeObjectURL($('raw').src);
  $('raw').src=URL.createObjectURL(blob);$('raw').load();
  $('refText').value=trans.text;$('voiceSave').disabled=false;
}
$('refPick').onchange=()=>listen().catch(fault);
$('voiceDialog').onclose=()=>{
  sampleToken++;$('raw').pause();$('refText').value='';
  if($('raw').src){URL.revokeObjectURL($('raw').src);$('raw').removeAttribute('src')}
};
action('voiceOpen',async()=>{
  audio.pause();$('manageName').value=voice.name;show('removeVoice',voice.removable);
  const p=voice.profile, stats=$('stats');stats.replaceChildren();
  const total=p.total_seconds;
  for(const [k,v] of [['选用口述',total>90?Math.round(total/60)+' 分钟':Math.round(total)+' 秒'],['参考片段',(p.reference_count||voice.refs.length)+' 段'],['每秒约',Number(p.char_rate).toFixed(1)+' 字']]){
    const e=document.createElement('span'),b=document.createElement('b');b.textContent=v;e.append(b,k);stats.append(e)
  }
  const chosen=take&&take.speaker===voice.id?take.references[0]:persona.ref;
  refs($('refPick'),false,chosen);openPanel('voiceDialog');await listen();
});
action('voiceSave',async()=>{
  const result=await request('voice',{speaker:voice.id,ref:$('refPick').value,
                   name:$('manageName').value.trim(),text:$('refText').value.trim()});
  shut('voiceDialog');render(result);last='';update();msg('已更新本机声音。');
});
action('removeVoice',async()=>{
  if(!await confirmAction('移除这套声音？','将删除本机保留的参考片段、转写和节奏统计。你导入的原文件和已导出的 WAV 不受影响。'))return;
  const result=await request('voice',{remove:true,confirm:voice.id,speaker:voice.id});
  recent=result.audio;earlier=result.previous;
  if(take?.speaker===voice.id){
    audio.pause();URL.revokeObjectURL(audio.src);audio.removeAttribute('src');audio.load();take=null;last='';samples=[];timing();
    if(recent)await loadTake(recent)
  }
  shut('voiceDialog');render(result);
});
const fields=()=>({address:$('address').value.trim(),model:$('model').value.trim(),
                   key:$('key').value.trim(),remember:$('remember').checked});
function config(){
  const old=cfg.api;
  $('address').value=old.address||'';$('model').value=old.model||'';
  $('key').value='';$('key').placeholder=old.remember?'已保存，留空沿用当前地址的密钥':memory?'仅本次会话有效':'本地免鉴权服务可留空';
  $('remember').checked=!!old.remember;
  text('rememberLabel',mac?'将此接口的密钥保存在本机钥匙串':'用当前 Windows 账户加密保存密钥');
  openPanel('configDialog');
}
action('apiOpen',()=>{pendingConfig=false;config()});
$('configDialog').onclose=()=>{$('key').value=''};
$('address').oninput=()=>{
  if($('address').value.trim()!==cfg.api.address){
    $('key').value='';$('key').placeholder='新地址请重新填写密钥';$('remember').checked=false
  }
};
action('apiSave',async()=>{
  const data=fields(),original=cfg.api,prior=memory;
  cfg.api=await request('settings',data);
  memory=data.remember?'':(data.key||(original.address===data.address?prior:''));
  shut('configDialog');
  if(pendingConfig){pendingConfig=false;openEdit()}
  else msg('已保存接口设置。生成语音仍在本机完成。');
});
action('forget',async()=>{
  cfg.api=await request('forget',{});memory='';pendingConfig=false;shut('configDialog');msg('已清除改稿接口设置和保存的密钥。')
});
function openEdit(){
  if(!cfg.api.address||!cfg.api.model){pendingConfig=true;config();return}
  $('original').value=draft.value;$('revised').value='';$('note').value=persona.note;
  text('editInfo','当前人格为“'+persona.name+'”，文字将发送给 '+cfg.api.address+'，模型为 '+cfg.api.model+'。');
  $('doEdit').disabled=false;text('doEdit','发送文字并改稿');inspect();openPanel('editDialog')
}
action('rewriteOpen',openEdit);
function validate(original,revised){
  const normalize=s=>s.normalize('NFKC').replace(/[【】｜‖]/gu,'');
  const list=(s,re)=>(normalize(s).match(re)||[]).sort().join(' ');
  const tests=[['数字、日期或金额',/[+-]?\d+(?:[.:,/–-]\d+)*%?|[零〇一二三四五六七八九十百千万亿两]+(?=年月|年|周|天|月|日|点|分|元|万|次|人|小时|分钟|号|岁|个|倍|公里|米|秒)/gu],
      ['英文名称或链接',/https?:\/\/[a-z0-9.!%#?&:;_~+=/-]+|[A-Za-z][A-Za-z0-9_.+/-]*/giu],
      ['日期、否定或限定',/今天|明天|昨天|前天|后天|本周|下周|下个月|星期[一二三四五六日天]|周[一二三四五六日天]|不|无|未|否|没|禁止|可能|大约|至少|至多|仅限|除非/gu]];
  return tests.filter(([name,re])=>list(original,re)!==list(revised,re)).map(a=>a[0]);
}
function inspect(){
  const s=$('revised').value.trim();
  $('accept').disabled=!s||$('doEdit').disabled;
  if(!s){text('difference','');return []}
  const warnings=validate($('original').value,s);
  text('difference',warnings.length?'请核对“'+warnings.join('”“')+'”。这些内容有变化。':'请再核对人名、事实和原意。自动比对可能漏掉语义变化。');
  $('difference').classList.toggle('danger',warnings.length>0);return warnings;
}
$('editDialog').onclose=()=>{editTicket++;$('original').value='';$('revised').value='';$('note').value=''};
$('revised').oninput=inspect;
action('doEdit',async()=>{
  if($('revised').value&&!await confirmAction('重新改稿？','新结果会替换右侧的预览。原稿仍然保留。'))return;
  const ticket=++editTicket;
  $('doEdit').disabled=true;$('accept').disabled=true;text('doEdit','正在改稿…');q('#editDialog .error').textContent='';
  try{
    const edited=await request('rewrite',{text:$('original').value,note:$('note').value,
      address:cfg.api.address,model:cfg.api.model,key:memory,useSaved:!!cfg.api.remember});
    if(ticket===editTicket)$('revised').value=edited.text;
  }catch(e){if(ticket===editTicket)fault(e)}
  finally{if(ticket===editTicket){$('doEdit').disabled=false;text('doEdit','发送文字并改稿');inspect()}}
});
action('accept',async()=>{
  const warnings=inspect();
  if(warnings.length&&!await confirmAction('已核对这些改动？',warnings.join('、')+'与原稿存在差异。确认事实和意思没有改变后再采用。'))return;
  const revision=$('revised').value.trim();
  if(!revision||revision.length>16000)throw Error('请确认改稿长度在 16000 字以内。');
  if($('original').value!==draft.value)throw Error('原稿有变动。请保留原稿后重试。');
  shut('editDialog');insert(revision);msg('已采用改稿。可以撤销，或点击生成语音。');
});
async function boot(){
  const state=await request('state');draft.value=example;render(state);sync();
  if(state.audio){recent=state.audio;earlier=state.previous;await loadTake(recent);update()}
  if(state.job.running){job=state.job;opened=Date.now();running(true);await poll()}
  setInterval(()=>request('ping').catch(()=>{}),35000);
  // A refresh sends a new authenticated request and renews the local session.
  window.addEventListener('pagehide',e=>{
    if(e.persisted||!token)return;
    fetch('/leaving',{method:'POST',headers:{'Content-Type':'application/json','X-Shengjian':token},
          body:'{}',redirect:'error',credentials:'omit',keepalive:true}).catch(()=>{});
  });
}
boot().catch(e=>{show('onboarding',true);show('installAction',false);text('welcomeTitle','未能连接声笺');fault(e)});
