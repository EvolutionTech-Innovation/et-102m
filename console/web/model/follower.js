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
   const T=window.YTHREE, model=window.ET_YAM, canvas=by('canvas'), host=by('scene');
   const world=new T.Scene(), root=new T.Group(), cam=new T.OrthographicCamera(-1,1,1,-1,.01,12);
   let renderer=null, graphics=null;
   try{
     graphics=canvas.getContext('webgl2',{antialias:true,alpha:true});
     if(graphics)renderer=new T.WebGLRenderer({canvas,context:graphics,antialias:true,alpha:true});
   }catch(e){if(graphics)throw e}
   const nodes=[], meshes=[], axes=[];
   const vector=a=>new T.Vector3().fromArray(a);
   const data=(s,A)=>new A(Uint8Array.from(atob(s),ch=>ch.charCodeAt(0)).buffer);
   const palette=[0x464f59,0x687380,0xb9c4cd,0xaebbc7,0x626f7e,0x8795a5,0x536170,0x8f9ca7,0x8f9ca7];
   root.rotation.x=-Math.PI/2;
   world.add(root);
   for(const [i,b] of model.bodies.entries()){
     const g=new T.BufferGeometry();
     const v=Float32Array.from(data(b.v,Int16Array),x=>x*model.scale);
     g.setAttribute('position',new T.BufferAttribute(v,3));
     g.setIndex(new T.BufferAttribute(data(b.i,Uint16Array),1));
     g.computeVertexNormals();g.computeBoundingBox();
     const mat=new T.MeshPhongMaterial({color:palette[i],specular:0x222a33,shininess:42,side:T.DoubleSide});
     const mesh=new T.Mesh(g,mat), obj=new T.Group();
     nodes.push(obj);meshes.push(mesh);axes.push(b.joint?vector(b.joint.axis):null);
     obj.add(mesh);(b.parent<0?root:nodes[b.parent]).add(obj);
   }
   world.add(new T.HemisphereLight(0xf8fcff,0xa1a7b2,1.30));
   for(const [x,y,z,power] of [[-2,4,3,2.05],[3,1,-2,2.2],[1,-2,2,.33]]){
     const light=new T.DirectionalLight(0xffffff,power);light.position.set(x,y,z);world.add(light)
   }
   const tip=new T.Object3D();tip.position.fromArray(model.grasp);nodes[6].add(tip);
   const labels=[...nodes.slice(1,7),tip];
   let yaw=.48,pitch=.27,zoom=1,pointer=null;
   function pose(q){
     for(const [i,b] of model.bodies.entries()){
       const obj=nodes[i],j=b.joint;
       obj.position.fromArray(b.pos);obj.quaternion.fromArray(b.quat).normalize();
       if(j){
         const u=q[j.index]-j.ref;
         if(j.type==='hinge')obj.quaternion.multiply(new T.Quaternion().setFromAxisAngle(axes[i],u));
         else obj.position.addScaledVector(axes[i].clone().applyQuaternion(obj.quaternion),u);
       }
       const hit=chosen===6?i>=7:chosen>=0&&i===chosen+1;
       meshes[i].material.emissive.setHex(hit?0x09608c:0);
     }
     world.updateMatrixWorld(true);
   }
   function layout(w,h){
     const occupied=[], scales=w<450?0.8:1;
     const prefs=[2.66,3.50,3.95,-1.06,-.63,.15,.73];
     for(const [i,node] of labels.entries()){
       const ndc=node.getWorldPosition(new T.Vector3()).project(cam);
       const x=(ndc.x+1)*w*.5, y=(1-ndc.y)*h*.5;
       const a=pins[i], line=lines[i], dot=dots[i];
       const visible=x>=0&&x<=w&&y>=0&&y<=h;
       a.hidden=!visible;dot.style.display=line.style.display=visible?'':'none';
       if(!visible)continue;
       const dx=(i===6?30:20)*scales,dy=13*scales;
       let X,Y,found=false;
       for(const len of [48,77,103,134]){
         for(const shift of [0,.48,-.48,.95,-.95,1.5,-1.5,2.1,-2.1,Math.PI]){
           const ang=prefs[i]+shift;
           X=clamp(x+Math.cos(ang)*len*scales,dx+5,w-dx-5);
           Y=clamp(y+Math.sin(ang)*len*scales,dy+6,h-dy-6);
           if(Y<39&&X<228||Y>h-56&&X>w-155||Math.hypot(X-x,Y-y)<22)continue;
           if(occupied.every(p=>Math.abs(X-p[0])>p[2]+dx+4||Math.abs(Y-p[1])>2*dy+4)){found=true;break}
         }
         if(found)break;
       }
       occupied.push([X,Y,dx]);a.style.left=X+'px';a.style.top=Y+'px';
       for(const [k,n] of Object.entries({x1:x,y1:y,x2:X,y2:Y}))line.setAttribute(k,n);
       dot.setAttribute('cx',x);dot.setAttribute('cy',y);dot.setAttribute('r',chosen===i?5:3);
     }
   }
   function render(q){
     const w=host.clientWidth,h=host.clientHeight;if(!w||!h)return;
     pose(q);
     const box=new T.Box3().setFromObject(root);
     const center=box.getCenter(new T.Vector3());
     const dir=new T.Vector3(Math.sin(yaw)*Math.cos(pitch),Math.sin(pitch),Math.cos(yaw)*Math.cos(pitch));
     cam.position.copy(center).addScaledVector(dir,3);
     cam.lookAt(center);cam.updateMatrixWorld(true);
     const projected=new T.Box3();
     for(const m of meshes){
       const view=new T.Matrix4().multiplyMatrices(cam.matrixWorldInverse,m.matrixWorld);
       const pt=new T.Vector3(),array=m.geometry.attributes.position;
       for(let k=0;k<array.count;k++)projected.expandByPoint(pt.fromBufferAttribute(array,k).applyMatrix4(view));
     }
     const c=projected.getCenter(new T.Vector3()),size=projected.getSize(new T.Vector3());
     const half=.5*Math.max(size.y/.79,size.x*h/(w*.78),.05)/zoom;
     cam.top=c.y+half;cam.bottom=c.y-half;cam.left=c.x-half*w/h;cam.right=c.x+half*w/h;
     cam.updateProjectionMatrix();
     const ratio=Math.min(window.devicePixelRatio||1,renderer?1.8:1,1550/w);
     const W=Math.round(w*ratio),H=Math.round(h*ratio);
     if(renderer){
       if(canvas.width!==W||canvas.height!==H)renderer.setSize(W,H,false);
       renderer.render(world,cam);
     }else{
       if(canvas.width!==W||canvas.height!==H){canvas.width=W;canvas.height=H}
       window.drawYamSoftware(canvas,meshes,cam);
     }
     const bottom=nodes[0].getWorldPosition(new T.Vector3()).project(cam);
     host.style.setProperty('--foot-x', (bottom.x+1)*50+'%');
     host.style.setProperty('--foot-y', (1-bottom.y)*50+'%');
     layout(w,h);
   }
   const zoomBy=k=>{zoom=clamp(zoom*k,.6,2.7);schedule()};
   by('in').onclick=()=>zoomBy(1.16);by('out').onclick=()=>zoomBy(1/1.16);
   const reset=()=>{yaw=.48;pitch=.27;zoom=1;chosen=-1;refresh()};
   by('reset').onclick=reset;
   host.addEventListener('dblclick',e=>{if(e.target===canvas)reset()});
   host.addEventListener('pointerdown',e=>{
     if(e.target!==canvas||e.button!==0)return;
     host.setPointerCapture(e.pointerId);pointer={x:e.clientX,y:e.clientY,id:e.pointerId};
   });
   host.addEventListener('pointermove',e=>{
     if(pointer?.id!==e.pointerId)return;
     yaw-=(e.clientX-pointer.x)*.009;pitch=clamp(pitch+(e.clientY-pointer.y)*.008,-1.45,1.45);
     pointer.x=e.clientX;pointer.y=e.clientY;schedule()
   });
   for(const key of ['lostpointercapture','pointerup','pointercancel'])host.addEventListener(key,()=>{pointer=null});
   host.addEventListener('wheel',e=>{if(e.ctrlKey)return;e.preventDefault();zoomBy(Math.exp(clamp(-e.deltaY*.0015,-.3,.3)))},{passive:false});
   host.addEventListener('keydown',e=>{
     const action={ArrowLeft:()=>yaw-=.15,ArrowRight:()=>yaw+=.15,ArrowUp:()=>pitch=clamp(pitch+.1,-1.45,1.45),
       ArrowDown:()=>pitch=clamp(pitch-.1,-1.45,1.45),'+':()=>zoomBy(1.16),'-':()=>zoomBy(1/1.16),Home:reset}[e.key];
     if(action){action();e.preventDefault();schedule()}
   });
   return render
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
   const parking=inUse&&link.state==='parking'&&link.action!=='trial';
   const awaiting=parking&&!live&&performance.now()-returningAt<2000&&!rec?.parking;
   const draft=!rec&&!inUse;
   const mode=live?'live':draft?'demo':'stale';
   panel.dataset.state=mode;
   by('preview').hidden=!draft;
   by('sides').hidden=draft;
   by('version').hidden=!draft;
   by('time').textContent=rec?new Date(rec.at*1000).toLocaleTimeString([], {hour12:false}):'';
   by('mode').textContent=live&&parking?t('Return feedback','回位反馈'):
      live?t('Feedback snapshot','实机反馈快照'):draft?t('Example pose','示例姿态'):
      awaiting?t('Awaiting feedback','等待读数'):
      rec?t('Last pose · paused','上次姿态 · 已暂停更新'):t('No feedback','暂无实机反馈');
   by('legend').textContent=live?t('Measured joints and grip. Updates about every 0.65 s.','实测关节与夹爪开度，约每 0.65 秒刷新。'):
      draft?t('Drag to rotate. The preview sends no commands.','拖动可旋转。预览不会驱动机械臂。'):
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
   if(!link?.active&&mode==='stale')by('legend').textContent=t('Session ended. This pose is historical.','会话已结束。显示的是历史姿态。');
   schedule();
 }
 function update(info, snapshot, ok, paired){
   const parking=info?.state==='parking'&&['run','restart'].includes(info.action);
   if(parking&&(link?.state!=='parking'||info.id!==priorId))returningAt=performance.now();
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
