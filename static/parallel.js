export function parallelReader(ctx) {
 const {$,api,toast,rows,value,config,save,refresh,build,math,markdown}=ctx
 const reader=$('.reader'), left=$('#pdf-scroll'), lang=$('#target-language')
 const doc=()=>ctx.doc, active=()=>reader.classList.contains('parallel')
 const usable=()=>rows().filter(p=>p.translatable!==false)
 const pref=(key,fallback)=>localStorage.getItem('local.'+key)??fallback
 const set=(key,v)=>localStorage.setItem('local.'+key,v)
 const choice=()=>pref('view.'+doc().id,'parallel')
 const button=(title,fn)=>{const b=document.createElement('button');b.textContent=title;b.onclick=fn;return b}
 const tab=button('左右对照',()=>ctx.switchTo('parallel'))
 tab.id='parallel-tab';$('.segmented').prepend(tab)
 const ai=button('AI 助手',()=>{document.body.classList.toggle('assistant-off');if(doc())build()})
 ai.id='ai-toggle';$('.reader-toolbar').append(ai)
 document.body.classList.add('assistant-off')
 left.insertAdjacentHTML('afterend',`<div id="split-bar" role="separator" hidden></div>
 <section id="side" hidden><div id="side-tools">
 <select id="scope"><option value="auto">边读边翻</option><option value="selected">只翻选段</option><option value="page">翻当前页</option><option value="range">指定页范围</option><option value="all">全文</option></select>
 <span id="limits" hidden><input id="lo" type="number" min="1" value="1"> – <input id="hi" type="number" min="1" value="1"></span>
 <select id="ahead" title="翻完一批自动继续，直到文末"><option value="0">不预取</option><option value="1">连续预取 1 页</option><option value="2">连续预取 2 页</option></select>
 <button id="execute">翻译</button><button id="hold">暂停</button>
 <label><input type="checkbox" id="linked"> 联动</label><label><input type="checkbox" id="refs"> 参考文献</label>
 <select id="transfer"><option value="">导出 / 恢复</option><option>中文 TXT</option><option>Markdown</option><option>备份 JSON</option><option>导入 JSON</option></select>
 <input hidden type="file" id="restore-json" accept=".json"><div id="side-status" role="status"></div></div><div id="side-text"></div></section>`)
 const right=$('#side-text'), bar=$('#split-bar'), scope=$('#scope'), ahead=$('#ahead'), linked=$('#linked')
 let queue=[],running=null,paused=false,generation=0,timer,errors=new Map(),cards=new Map(),selected=null,targets=[],label='',anchor=null
 const page=()=>ctx.page
 let nextBatch=null,windowId=0
 function status(){
  if(!doc())return
  $('#hold').textContent=paused?'继续 / 重试':'暂停'
  const progress='第 '+page()+' 页 · '+(label||scope.selectedOptions[0].text)+' · 已完成 '+targets.filter(valuePresent).length+' / '+targets.length+' · 失败 '+errors.size+' · '+(paused?'已暂停':running?'翻译中':'就绪')
  $('#side-status').textContent=progress
  if(!active()&&(running||paused)){
   $('#translation-status').textContent=progress
   $('#translate-all span').textContent=paused?'继续翻译':'暂停翻译'
   $('#translate-all').disabled=false
  }
 }
 const valuePresent=p=>!!value(p)
 function reset(){
  nextBatch=null
  generation++;clearTimeout(timer);clearTimeout(scrollTimer);queue=[];targets=[];errors.clear();running?.abort();running=null;paused=false;selected=anchor=null;label='';picked=[];cards.clear();source='left';guard=0
 }
 function add(list,priority,force=false,start=true){
  for(const p of list){
   if(!p||p.translatable===false||(!force&&value(p))||running?.pid===p.id)continue
   const existing=queue.find(j=>j.p.id===p.id)
   if(existing){existing.priority=Math.min(priority,existing.priority);existing.force||=force;if(priority===0||priority===3)existing.explicit=true}
   else queue.push({p,priority,force,explicit:priority===0||priority===3})
  }
  queue.sort((a,b)=>a.priority-b.priority)
  if(start){status();pump()}
 }
 async function pump(){
  if(paused||running)return status()
  if(!queue.length&&nextBatch)nextBatch()
  if(!queue.length)return status()
  const job=queue.shift(),{p,force}=job,token=generation,book=doc(),language=lang.value
  const control=running=new AbortController();control.pid=p.id
  status()
  try{
   const windowAtStart=windowId
   const body={paragraphId:p.id,language,config:config(),force}
   if(force)job.requestId??=crypto.randomUUID()
   const headers=force?{'X-Translation-Request':job.requestId}:{}
   const send=()=>api('/api/documents/'+book.id+'/translate',{method:'POST',headers,signal:control.signal,body})
   let data
   for(let attempt=0;;attempt++){
    try{data=await send();break}
    catch(e){
     if(token!==generation)return
     if(!e.disconnected&&!/超时/.test(e.message))throw e
     if(!job.explicit&&windowAtStart!==windowId)return
     if(attempt>=(e.disconnected?2:1))throw e
     await new Promise(resolve=>setTimeout(resolve,attempt?1200:350))
     if(token!==generation||(!job.explicit&&windowAtStart!==windowId))return
     if(paused){queue.unshift(job);return}
    }
   }
   if(token!==generation||book!==doc()||language!==lang.value||data.skipped||data.sourceHash!==p.translationSourceHash)return
   const key=language+':'+p.id
   book.state.translations[key]=data.text;(book.state.translationSources??={})[key]=data.sourceHash
   errors.delete(p.id);refresh(p);paint(p)
  }catch(e){
   if(token!==generation)return
   errors.set(p.id,e.message);paint(p)
   if(e.disconnected||/连接失败|超时|API 返回/.test(e.message)){
    paused=true;clearTimeout(timer);queue.unshift(job);toast(e.message,true)
   }else if(!active())toast(e.message,true)
  }finally{if(token===generation){running=null;status();pump()}}
 }
 function auto(){
  windowId++
  nextBatch=null
  clearTimeout(timer)
  for(const job of queue)if(!job.explicit)errors.delete(job.p.id)
  queue=queue.filter(j=>j.explicit)
  if(!active()||scope.value!=='auto'||paused)return
  const c=config()
  if(!/^http:\/\/(127\.0\.0\.1|localhost):11434(?:\/v1)?\/?$/.test(c.baseUrl)||c.model!=='translategemma:12b'){
   paused=true;status();toast('自动翻译需要本机 Ollama 的 translategemma:12b。',true);return
  }
  timer=setTimeout(()=>{
   const n=page(),step=Number(ahead.value),last=step?doc().pageCount:n
   const pages=new Map()
   for(const p of usable()){
    if(p.page<n||p.page>last||ctx.existingChinese(p))continue
    if(!pages.has(p.page))pages.set(p.page,[])
    pages.get(p.page).push(p)
   }
   let cursor=n
   nextBatch=()=>{
    // Advance over cached and empty windows without moving the reading position.
    while(cursor<=last){
     const first=cursor,end=Math.min(last,first===n?n+step:first+step-1)
     targets=[];label=first===end?first+' 页':first+'–'+end+' 页'
     for(;cursor<=end;cursor++)targets.push(...(pages.get(cursor)||[]))
     const pending=targets.filter(p=>!errors.has(p.id)&&!value(p)&&running?.pid!==p.id)
     if(!pending.length)continue
     add(pending.filter(p=>p.page===n),1,false,false)
     add(pending.filter(p=>p.page!==n),2,false,false)
     break
    }
    if(cursor>last)nextBatch=null
   }
   nextBatch();status();pump()
  },400)
 }
 function manual(list,force=false,batch=false,name='选段'){
  list=list.filter(p=>!ctx.existingChinese(p))
  if(!list.length)return toast('此页无可提取正文，或尚未选中段落。')
  targets=list;label=name;paused=false;add(list,batch?3:0,force)
 }
 function limits(){
  $('#limits').hidden=scope.value!=='range';ahead.hidden=scope.value!=='auto'
  $('#execute').textContent=scope.value==='auto'?'开始':'翻译'
 }
 scope.onchange=()=>{set('scope',scope.value);limits();label='';targets=[];auto();status()}
 ahead.onchange=()=>{set('ahead',ahead.value);auto()}
 linked.onchange=()=>set('linked',linked.checked)
 function resume(){
  paused=false
  const retry=queue[0]
  if(retry&&errors.has(retry.p.id))errors.delete(retry.p.id)
  if(queue.length)pump()
  else auto()
  status()
 }
 $('#hold').onclick=()=>{if(paused)return resume();paused=true;clearTimeout(timer);status()}
 $('#execute').onclick=()=>{
  if(scope.value==='auto'){resume();return}
  if(scope.value==='selected')return manual(selection())
  let a=1,b=doc().pageCount
  if(scope.value==='page')a=b=page()
  if(scope.value==='range'){a=Number($('#lo').value);b=Number($('#hi').value)}
  if(!Number.isInteger(a)||!Number.isInteger(b)||a<1||b>doc().pageCount||b<a)return toast('请检查页码范围。',true)
  manual(usable().filter(p=>p.page>=a&&p.page<=b),false,true,a+'–'+b+' 页')
 }

 function rect(p){
  const v=ctx.views.get(p.page),vp=v?.viewport,b=p.bbox
  if(!vp||!Array.isArray(b)||b.length!==4)return null
  const [x,, ,y]=vp.viewBox
  const [x0,y0]=vp.convertToViewportPoint(x+b[0],y-b[1]),[x1,y1]=vp.convertToViewportPoint(x+b[2],y-b[3])
  const r=v.el.getBoundingClientRect()
  return {left:r.left+Math.min(x0,x1),top:r.top+Math.min(y0,y1),width:Math.abs(x1-x0),height:Math.abs(y1-y0)}
 }
 function hit(p,r){
  const b=rect(p)
  return b&&r.right>b.left&&r.left<b.left+b.width&&r.bottom>b.top&&r.top<b.top+b.height
 }
 let picked=[]
 document.addEventListener('selectionchange',()=>{
  const s=getSelection()
  if(!active()||!s.rangeCount||s.isCollapsed||!left.contains(s.anchorNode))return
  const rects=[...s.getRangeAt(0).getClientRects()].filter(r=>r.width&&r.height)
  picked=usable().filter(p=>rects.some(r=>hit(p,r)))
 })
 function selection(){return picked.length?picked:selected?[selected]:[]}
 function highlight(p){
  cards.get(selected?.id)?.classList.remove('chosen')
  selected=p;picked=[];cards.get(p?.id)?.classList.add('chosen')
 }
 let source='left',guard=0
 function align(panel,node,offset=12){
  if(node)panel.scrollTop+=node.getBoundingClientRect().top-panel.getBoundingClientRect().top-offset
 }
 async function locate(p,flash=true){
  const v=ctx.views.get(p.page)
  if(!v)return
  const token=generation
  if(!v.viewport){
   const pdfPage=await ctx.pdf.getPage(p.page)
   if(token!==generation||ctx.views.get(p.page)!==v||selected!==p)return
   v.viewport=pdfPage.getViewport({scale:v.scale})
  }
  source='right';guard=performance.now()+250
  const b=rect(p),r=v.el.getBoundingClientRect(),area=left.getBoundingClientRect()
  left.scrollTop+=(b?.top??r.top)-area.top-55
  if(b&&flash){
   if(b.left<area.left||b.left+b.width>area.right)left.scrollLeft+=b.left-area.left-25
   const m=document.createElement('div');m.className='locate-flash'
   Object.assign(m.style,{top:b.top-r.top+'px',left:b.left-r.left+'px',width:b.width+'px',height:b.height+'px'})
   v.el.append(m);setTimeout(()=>m.remove(),1300)
  }
  remember(p)
 }
 function remember(p){
  if(!p)return
  const v=ctx.views.get(p.page)?.el
  if(!v?.isConnected||!cards.has(p.id)||!v.clientHeight)return
  anchor={page:p.page,paragraphId:p.id,offset:Math.min(1,Math.max(0,(left.getBoundingClientRect().top-v.getBoundingClientRect().top)/v.clientHeight))}
  save({page:p.page,anchor})
 }
 left.addEventListener('click',e=>{
  if(!active()||!getSelection().isCollapsed||e.target.closest('a,button,.annotation-overlays,.link-overlays'))return
  const p=usable().find(p=>hit(p,{left:e.clientX,right:e.clientX,top:e.clientY,bottom:e.clientY}))
  if(p){highlight(p);source='left';align(right,cards.get(p.id));remember(p);autoAt(p.page)}
 })
 let scrollTimer
 for(const panel of [left,right]){
  const side=panel===left?'left':'right'
  for(const type of ['wheel','pointerdown','touchstart','keydown'])panel.addEventListener(type,()=>{source=side;guard=0},{passive:true})
  panel.addEventListener('scroll',()=>{
   if(!active()||!cards.size||source!==side||performance.now()<guard)return
   clearTimeout(scrollTimer)
   scrollTimer=setTimeout(()=>{
    if(!active()||!cards.size||source!==side)return
    const top=panel.getBoundingClientRect().top+45
    if(panel===right){
     const p=usable().find(p=>cards.get(p.id)?.getBoundingClientRect().bottom>top)
     if(p&&linked.checked){highlight(p);locate(p,false);autoAt(p.page)}
    }else{
     const n=[...ctx.views].find(([,v])=>v.el.getBoundingClientRect().bottom>top)?.[0]||page()
     const p=usable().filter(p=>p.page===n).sort((a,b)=>Math.abs((rect(a)?.top??Infinity)-top)-Math.abs((rect(b)?.top??Infinity)-top))[0]
     if(p){highlight(p);remember(p)}
     if(linked.checked)align(right,cards.get(p?.id)||$('#leaf-'+n))
     autoAt(n)
    }
   },220)
  })
 }
 let lastPage
 function autoAt(n){if(lastPage!==n){lastPage=n;auto()}status()}
 function paint(p,initial=false){
  const el=cards.get(p.id);if(!el)return
  const focus=initial?null:[...right.querySelectorAll('article')].find(a=>a.getBoundingClientRect().bottom>right.getBoundingClientRect().top)
  const y=focus?.getBoundingClientRect().top
  const text=value(p),content=document.createElement(text?'div':'small')
  content.textContent=text||(p.translationSource||p.text).slice(0,180)
  if(text||p.inlineClips||p.structured)math(content,text||p.translationSource,p.inlineMath,p.inlineClips)
  el.replaceChildren(content)
  if(errors.has(p.id)){const err=document.createElement('strong');err.textContent=errors.get(p.id);el.append(err)}
  if(!ctx.existingChinese(p))el.append(button(text?'重译':'翻译此段',e=>{e.stopPropagation();manual([p],!!text)}))
  el.append(button('定位原文',()=>{}))
  if(focus&&focus!==el){
   const change=focus.getBoundingClientRect().top-y
   if(change){guard=performance.now()+100;right.scrollTop+=change}
  }
 }
 function render(){
  right.replaceChildren();cards.clear()
  const list=usable()
  for(let n=1;n<=doc().pageCount;n++){
   const h=document.createElement('h3');h.id='leaf-'+n;h.textContent='第 '+n+' 页';right.append(h)
   const group=list.filter(p=>p.page===n)
   if(!group.length)h.append(' · 此页无可提取正文')
   for(const p of group){
    const a=document.createElement('article');a.dataset.pid=p.id
    a.onclick=()=>{if(getSelection().isCollapsed){highlight(p);locate(p);autoAt(p.page)}}
    cards.set(p.id,a);right.append(a)
   }
  }
  for(const p of list)paint(p,true)
 }

 async function resize(){
  const p=selected
  await build()
  if(active()&&p){locate(p,false);align(right,cards.get(p.id))}
 }
 bar.onpointerdown=e=>{bar.setPointerCapture(e.pointerId);reader.style.userSelect='none'}
 bar.onpointermove=e=>{
  if(!bar.hasPointerCapture(e.pointerId))return
  const r=reader.getBoundingClientRect(),w=Math.max(28,Math.min(75,100*(e.clientX-r.left)/r.width))+'%'
  reader.style.setProperty('--split',w);set('split',w)
 }
 bar.onlostpointercapture=()=>{reader.style.userSelect='';resize()}
 function show(view,persist=true){
  const split=view==='parallel'
  if(persist&&doc())set('view.'+doc().id,view)
  reader.classList.toggle('parallel',split);bar.hidden=$('#side').hidden=!split
  tab.classList.toggle('active',split)
  if(!split){windowId++;nextBatch=null;clearTimeout(timer);clearTimeout(scrollTimer);queue=queue.filter(j=>j.explicit);return}
  $('#pdf-tab').classList.remove('active')
  reader.style.setProperty('--split',pref('split','55%'))
  scope.value=pref('scope','auto');ahead.value=pref('ahead','2');linked.checked=pref('linked','true')==='true'
  $('#refs').checked=!!doc().state.includeReferences
  limits();render();lastPage=page();status()
 }
 function restore(a){
  if(!active())return
  const p=usable().find(p=>p.id===a?.paragraphId)
  if(p){highlight(p);locate(p,false)}
  else if(a&&ctx.views.has(a.page)){
   const v=ctx.views.get(a.page).el
   align(left,v,-v.clientHeight*a.offset)
  }
  align(right,cards.get(p?.id)||$('#leaf-'+(a?.page||page())))
  auto()
 }
 $('#refs').onchange=async()=>{
  const id=doc().id
  reset();await save({includeReferences:$('#refs').checked})
  const updated=await api('/api/documents/'+id)
  if(doc()?.id===id){Object.assign(doc(),updated);show('parallel');restore(updated.state.anchor)}
 }
 const path=()=>'/api/documents/'+doc().id+'/recovery?language='+encodeURIComponent(lang.value)
 function download(data,ext){
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([data],{type:'text/plain;charset=utf-8'}))
  a.download=doc().id+'.zh.'+ext;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
 }
 $('#transfer').onchange=async e=>{
  const i=e.target.selectedIndex;e.target.selectedIndex=0
  try{
   if(i===1){
    let out=''
    for(let n=1;n<=doc().pageCount;n++){
     const ps=usable().filter(p=>p.page===n)
     out+='第 '+n+' 页\n\n'+(ps.length?ps.map(p=>value(p)||'【此段未译】').join('\n\n'):'【此页无可提取正文】')+'\n\n'
    }
    download(out,'txt')
   }
   if(i===2)markdown()
   if(i===3){await ctx.saved;const data=await api(path());if(anchor)data.anchor=anchor;download(JSON.stringify(data,null,2),'json')}
   if(i===4)$('#restore-json').click()
  }catch(e){toast(e.message,true)}
 }
 $('#restore-json').onchange=async e=>{
  const file=e.target.files[0];e.target.value=''
  if(!file)return
  const id=doc().id
  try{
   const data=JSON.parse(await file.text())
   if(doc()?.id!==id)return
   reset()
   const result=await api(path(),{method:'POST',body:data})
   const updated=await api('/api/documents/'+id)
   if(doc()?.id!==id)return
   Object.assign(doc(),updated);show('parallel');paused=true;restore(result.anchor);status()
   toast('已恢复 '+result.imported+' 段，跳过冲突 '+result.conflicts+' 段')
  }catch(e){toast(e.message+' 请确认已打开匹配的原始 PDF。',true)}
 }
 return {active,show,choice,reset,restore,resize,manual,auto,
  jump(n){
   source='left';guard=0;highlight(null);anchor=null
   if(linked.checked)align(right,$('#leaf-'+n))
   autoAt(n)
  },
  batch(list,name){
   if(paused&&queue.length){paused=false;pump();return}
   if(running){paused=true;status();return}
   manual(list,false,true,name)
  },
  get busy(){return !!running&&!paused}}
}
