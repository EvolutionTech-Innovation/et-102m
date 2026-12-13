/* Read-only I2RT YAM v1 display. A view change never sends a controller command. */
(() => {
 'use strict';
 const by=id=>document.getElementById('yf-'+id), panel=document.getElementById('follower');
 if(!panel)return;
 const t=(en,zh)=>document.documentElement.lang.startsWith('zh')?zh:en;
 const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
 const flags=['J1','J2','J3','J4','J5','J6','GRIP'];
 const titles=[['Base','底座'],['Shoulder','肩部'],['Elbow','肘部'],['Wrist 1','腕部 1'],['Wrist 2','腕部 2'],['Wrist 3','腕部 3'],['Opening','夹爪开度']];
 const sides=['left','right'], samples={};
 let selected='right',manual=false, link=null, priorId=null, activeSide=null, returningAt=-Infinity;
 let chosen=-1,scene=null, drawId=0, disabled=false, gripFraction=null;
 const rows=[],pins=[],lines=[],dots=[];
 function button(id, idx){
   const b=document.createElement('button');b.type='button';b.onclick=()=>{chosen=chosen===idx?-1:idx;refresh()};
   by(id).append(b);return b;
 }
 function vectorTag(tag){
   const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
   by('leaders').append(el);return el
 }
 flags.forEach((k,i)=>{
   const r=button('rows',i);r.innerHTML='<i>'+k+'</i><span></span><b>—</b>';rows.push(r);
   const p=button('pins',i);p.textContent=k;pins.push(p);lines.push(vectorTag('line'));dots.push(vectorTag('circle'));
 });
 function makeScene(){
   const host=by('scene'),canvas=by('canvas'),ctx=canvas.getContext('2d');
   const frames=window.ET_YAM.frames, assets=new Map();
   let angle=0,zoom=1,drag=null,currentFrame=null;
   function load(key){
     if(assets.has(key))return assets.get(key);
     const img=new Image();
     assets.set(key,img);
     img.onload=schedule;
     img.src='data:image/webp;base64,'+frames[key][0];
     return img;
   }
   function render(){
     const w=host.clientWidth,h=host.clientHeight;
     if(!w||!h)return;
     const n=((Math.round(angle/30)%12)+12)%12;
     const poseIndex=panel.dataset.state==='demo'?Math.round(Number(by('demo').value)/50):0;
     const key=poseIndex+'-'+String(n).padStart(2,'0');
     const target=load(key);
     if(target.complete&&target.naturalWidth)currentFrame=key;
     if(!currentFrame)return;
     const img=load(currentFrame);
     const ratio=Math.min(devicePixelRatio||1,2);
     if(canvas.width!==Math.round(w*ratio)||canvas.height!==Math.round(h*ratio)){
       canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);
     }
     ctx.setTransform(ratio,0,0,ratio,0,0);
     ctx.clearRect(0,0,w,h);
     const scale=Math.min(w/img.width,h/img.height)*zoom*1.05;
     const iw=img.width*scale, ih=img.height*scale;
     const left=(w-iw)/2, top=(h-ih)/2;
     ctx.drawImage(img,left,top,iw,ih);
     const occupied=[],spots=frames[currentFrame][1].map(([x,y])=>[left+x*iw/1000,top+y*ih/1000]);
     for(const [i,[x,y]] of spots.entries()){
       const a=pins[i],line=lines[i],dot=dots[i];
       const visible=x>=0&&x<=w&&y>=0&&y<=h;
       a.hidden=!visible;
       dot.style.display=line.style.display=visible?'':'none';
       if(!visible)continue;
       const bearing=[2.66,3.50,3.95,-1.06,-.63,.15,.73][i];
       const arrows=[0,.65,-.65,1.3,-1.3,2.1,-2.1,Math.PI];
       const positions=[];
       for(const size of [49,78,105,135]){
         for(const turn of arrows){
           const phase=bearing+turn;
           positions.push([clamp(x+size*Math.cos(phase),29,w-29),clamp(y+size*Math.sin(phase),15,h-15)]);
         }
       }
       const [X,Y]=positions.find(([u,v])=>(v>43||u>228)
         && occupied.every(([a,b])=>Math.abs(a-u)>52||Math.abs(b-v)>29)
         && spots.every(([a,b])=>Math.abs(a-u)>24||Math.abs(b-v)>16))||positions[0];
       occupied.push([X,Y]);
       a.style.left=X+'px';a.style.top=Y+'px';
       for(const [k,n] of Object.entries({x1:x,y1:y,x2:X,y2:Y}))line.setAttribute(k,n);
       dot.setAttribute('cx',x);dot.setAttribute('cy',y);dot.setAttribute('r',chosen===i?6:3);
     }
   }
   function zoomBy(k){zoom=clamp(zoom*k,.65,2.6);schedule();}
   function reset(){angle=0;zoom=1;chosen=-1;refresh();}
   by('in').onclick=()=>zoomBy(1.16);
   by('out').onclick=()=>zoomBy(1/1.16);
   by('reset').onclick=reset;
   host.addEventListener('dblclick',e=>{if(e.target===canvas)reset();});
   host.addEventListener('pointerdown',e=>{
     if(e.target!==canvas||e.button!==0)return;
     host.setPointerCapture(e.pointerId);
     drag={id:e.pointerId,x:e.clientX,angle};
   });
   host.addEventListener('pointermove',e=>{
     if(drag?.id!==e.pointerId)return;
     angle=drag.angle-(e.clientX-drag.x)*.55;
     schedule();
   });
   for(const key of ['lostpointercapture','pointerup','pointercancel'])host.addEventListener(key,()=>{drag=null;});
   host.addEventListener('wheel',e=>{
     if(e.ctrlKey)return;
     e.preventDefault();zoomBy(Math.exp(clamp(-e.deltaY*.0015,-.3,.3)));
   },{passive:false});
   host.addEventListener('keydown',e=>{
     const action={ArrowLeft:()=>angle-=30,ArrowRight:()=>angle+=30,'+':()=>zoomBy(1.16),'-':()=>zoomBy(1/1.16),Home:reset}[e.key];
     if(action){action();e.preventDefault();schedule();}
   });
   return render;
 }
 let current=null;
 function schedule(){
   if(drawId||disabled||!panel.offsetWidth||!current)return;
   drawId=requestAnimationFrame(()=>{
     drawId=0;
     try{
       if(!scene)scene=makeScene();
       scene(current);
     }catch(e){
       disabled=true;by('scene').textContent=t('3D view unavailable','三维视图不可用');console.error(e)
     }
   })
 }
 function preview(){
   const q=window.ET_YAM.pose.slice(),v=+by('demo').value/100;
   q[0]+=.83*v;q[1]+=.48*v;q[2]-=.26*v;q[3]+=.39*v;q[4]+=.45*v;q[5]=.75-.65*v;
   q[6]=q[7]=.0475*clamp(gripFraction??(.62-.38*v),0,1);
   return q
 }
 function refresh(){
   const rec=samples[selected], live=rec&&rec.valid&&performance.now()-rec.changed<2000&&
      Date.now()/1000-rec.at<2&&Date.now()/1000-rec.at>=-.3;
   const inUse=!!link?.active&&['run','restart','trial'].includes(link.action);
   const parking=inUse&&['parking','return_wait'].includes(link.state);
   const awaiting=parking&&!live&&performance.now()-returningAt<2000&&!rec?.parking;
   const draft=!rec&&!inUse;
   const mode=live?'live':draft?'demo':'stale';
   panel.dataset.state=mode;
   by('preview').hidden=!draft;
   by('sides').hidden=draft;
   by('version').hidden=!draft;
   by('time').textContent=rec?new Date(rec.at*1000).toLocaleTimeString([], {hour12:false}):'';
   by('mode').textContent=live&&parking&&link.state==='return_wait'?t('Return paused · feedback','回位暂停 · 实机反馈'):live&&parking?t('Return feedback','回位反馈'):
      live?t('Feedback snapshot','实机反馈快照'):draft?t('Example pose','示例姿态'):
      awaiting?t('Awaiting feedback','等待读数'):
      rec?t('Last reading · paused','上次读数 · 已暂停更新'):t('No feedback','暂无实机反馈');
   by('legend').textContent=live?t('Measured joint positions. The image is a guide only.','显示实测关节值，图示仅用于定位。'):
      draft?t('Drag to change views. The slider shows example poses.','拖动切换视角，滑块切换示例姿态。'):
      awaiting?t('Waiting for a new measurement during return.','正在等待回位过程中的新读数。'):
      rec?t('Feedback stopped. The last pose may differ from the arm.','反馈已中断。保留的姿态可能与实机不同。'):
          t('No current reading on this side.','所选侧暂时没有有效读数。');
   by('scene').style.visibility=!rec&&!draft?'hidden':'';
   by('tools').hidden=!rec&&!draft;
   current=rec?rec.q:draft?preview():null;
   for(const b of by('sides').children)b.setAttribute('aria-pressed',b.value===selected);
   for(let i=0;i<7;i++){
     const title=t(...titles[i]);
     rows[i].children[1].textContent=title;
     rows[i].children[2].textContent=(!live&&!draft)?'—':i===6?(100*current[i]/.0475).toFixed(1)+'%':(current[i]*180/Math.PI).toFixed(1)+'°';
     pins[i].title=title;
     for(const b of [pins[i],rows[i]])b.setAttribute('aria-pressed',i===chosen);
   }
   if(!link?.active&&mode==='stale')by('legend').textContent=t('Session ended. Readings are historical.','会话已结束，图示仅用于定位关节。');
   schedule();
 }
 function update(info, snapshot, ok, paired){
   const parking=['parking','return_wait'].includes(info?.state)&&['run','restart','trial'].includes(info.action);
   if(parking&&(link?.state!==info.state||info.id!==priorId))returningAt=performance.now();
   if(info?.id!==priorId){
     priorId=info?.id;manual=false;if(sides.includes(info?.side))selected=info.side;
     for(const s of sides)delete samples[s]
   }
   link=info;
   const good=ok&&info?.active&&info.id&&(info.state==='running'||parking)&&['run','restart','trial'].includes(info.action)&&
     snapshot?.mode===(info.action==='trial'?'trial':'start')&&snapshot.state===info.state&&
     Number.isFinite(info.started)&&Number.isFinite(snapshot.timestamp)&&snapshot.timestamp>=info.started&&
     Math.abs(Date.now()/1000-snapshot.timestamp)<2;
   activeSide=null;
   for(const s of sides){
     const row=snapshot?.sides?.[s], y=row?.yam, old=samples[s];
     const repaint=old?.valid&&old.frame===snapshot;
     if(old)old.valid=false;
     const v=y?.position;
     if(!good||(sides.includes(info.side)&&s!==info.side)||(info.side==='auto'&&paired?.length&&!paired.includes(s))||
        row?.state!==info.state||!Array.isArray(v)||v.length!==7||!v.every(Number.isFinite)||
        !Number.isSafeInteger(y.sequence)||y.sequence<0||!Number.isFinite(y.monotonic_ns)||
        y.monotonic_ns<0||v.slice(0,6).some(x=>Math.abs(x)>Math.PI*4)||v[6]<-.1||v[6]>1.1)continue;
     if(old&&(y.sequence<old.seq||y.monotonic_ns<old.stamp||snapshot.timestamp<old.at||
        ((y.sequence===old.seq)!==(y.monotonic_ns===old.stamp))))continue;
     // During return require an advancing motor sample, even with a fresh HTTP timestamp.
     // Repainting the same validated snapshot must never extend its lifetime.
     if(parking&&old&&y.sequence===old.seq){
        old.valid=old.parking&&repaint;
        if(old.valid&&(activeSide===null||selected===s))activeSide=s;
        continue;
     }
     const g=clamp(v[6],0,1)*.0475;
     samples[s]={q:[...v.slice(0,6),g,g],at:snapshot.timestamp,seq:y.sequence,stamp:y.monotonic_ns,valid:!parking||!!old,parking,frame:snapshot,
        changed:old?.seq===y.sequence?old.changed:performance.now()};
     if(samples[s].valid&&(activeSide===null||selected===s))activeSide=s
   }
   if(!manual&&activeSide)selected=activeSide;
   refresh()
 }
 for(const b of by('sides').children)b.onclick=()=>{manual=true;selected=b.value;gripFraction=null;refresh()};
 by('demo').oninput=()=>{gripFraction=null;refresh()};
 const grip=document.getElementById('grip');
 if(grip)grip.addEventListener('input',()=>{
    if(panel.dataset.state!=='demo'||grip.disabled)return;
    const v=parseFloat(document.getElementById('yp').textContent)/100;
    if(Number.isFinite(v)){gripFraction=v;selected=document.getElementById('ysel').value;refresh()}
 });
 new ResizeObserver(()=>{if(panel.offsetWidth)refresh()}).observe(panel);
 new MutationObserver(refresh).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
 setInterval(()=>{if(panel.dataset.state==='live'&&panel.offsetWidth){
    const rec=samples[selected];if(!rec||performance.now()-rec.changed>=2000||Date.now()/1000-rec.at>=2||Date.now()/1000-rec.at<-.3)refresh()
 }},250);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
 window.ETFollower={update};
 refresh()
})();
