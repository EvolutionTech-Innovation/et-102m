/* Only the service started on this workstation can create a session.
 * Read requests may be retried. No control request is ever replayed. */
(() => {
 let dev=null, state=null, live=null, planAction='', error='', pollTimer, busy=false, epoch=0;
 let promptKey='', failCount=0, ready=false, lastAlert='', lastDone='', readTicket=0;
 let stopPending=false, checkedAt=-Infinity, controlKey='', consumedKey='';
 const telemetry=new Map();
 let owner='', validUntil=-Infinity;
 const isRun=action=>action==='run'||action==='restart';
 const daily=()=>local&&here()&&location.hash==='#teleop';
 const jobs=()=>({
  pair:T('Pair & calibrate','配对标定'),check:T('Check input','检查主臂'),
  trial:T('Guided trial','单臂试动'),run:T('Teleoperation','遥操'),restart:T('Teleoperation','遥操')
 });
 const sideLabel=s=>s==='both'?T('Both arms','双臂'):s==='auto'?T('Auto · saved pairs','自动 · 按已有配对'):sideName(s);
 const active=()=>!!state?.active;
 const here=()=>page==='yam';
 const set=(id,visible)=>$(id).hidden=!visible;
 function tell(text){put('wfeedback',text);set('wfeedback',!!text)}
 const input=()=>$('wanswer').value;
 const chosen=()=>$('wside').value;
 let retestSide='', gripSession='';
 if(local){
  $('yamTabs').hidden=false;
  for(const a of all('nav a[href="#yam"],.go a[href="#yam"]'))a.href='#teleop';
 }
 function choosePage(){
  const tele=daily();
  $('yam').dataset.view=tele?'teleop':'pair';
  for(const id of ['teleopTab','pairTab']){
   if(tele===(id==='teleopTab'))$(id).setAttribute('aria-current','page');
   else $(id).removeAttribute('aria-current');
  }
  all('[data-job]').forEach(b=>b.hidden=tele!==isRun(b.dataset.job));
  set('wpairHelp',tele);
 }
 // Defaults are per side and scoped to this pairing form. A late plan
 // response must never discard an explicit choice or silently confirm it.
 const pairChoices=new Map();
 let modeScope='';
 function syncModeScope(){
  const saved=plan?.sides?.[chosen()];
  const scope=[planAction,chosen(),saved?.paired,saved?.button].join('/');
  if(scope===modeScope)return;
  modeScope=scope;
  $('wchange').checked=false;
  $('whold').value='';
  $('wconfirmed').checked=false;
  pairChoices.clear();
 }
 function syncPairButton(){
  if(!['pair','trial'].includes(planAction))return;
  syncModeScope();
  if(planAction!=='pair'){setupText();return}
  const side=chosen(), saved=plan?.sides?.[side];
  const preset=saved?.paired===false?'latching':saved?.button;
  const editable=!!saved&&$('wchange').checked;
  $('wbutton').disabled=!editable;
  const value=(editable?pairChoices.get(side):undefined)??(['momentary','latching','off'].includes(preset)?preset:'');
  set('wchangeRow',!!saved);
  if($('wbutton').value!==value){
   $('wbutton').value=value;
   $('wconfirmed').checked=false;
   setupText();
  }
 }
 function refreshLinks(){
  syncPairButton();
  const show=daily()&&!dev?.inspection;
  set('wconnections',show);
  if(!show)return;
  for(const row of all('#wconnections [data-link]')){
   const key=row.dataset.link,p=plan?.sides?.[key];
   const adapter=dev?.cans?.find(c=>c.channel===p?.channel);
   let status='unknown',detail='—',label='—';
   if(ready&&!failCount&&p){
    if(!p.paired)label=T('Not paired','未配对');
    else {
     detail=(p.leader_present?'USB':'USB ×')+'   /   '+(adapter?adapter.channel+(adapter.up?'':' ↓'):'CAN ×');
     if(!p.leader_present||!adapter)label=T('Check cables','检查连接');
     else if(!adapter.up)label=T('CAN down','CAN 未就绪');
     else if(p.issues?.length||p.verified===false)label=T('Check pairing','检查配对');
     else {label=T('Matched','已匹配');status='matched'}
     if(status!=='matched')status='check'
    }
   }
   row.dataset.kind=status;
   row.querySelector('span').textContent=detail;
   row.querySelector('small').textContent=label;
  }
 }
 function sessionSnapshot(){
  const mode=isRun(state?.action)?'start':state?.action;
  return live&&live.mode===mode&&Number.isFinite(state?.started)&&Number.isFinite(live.timestamp)&&
    live.timestamp>=state.started-.3?live:null;
 }
 function fresh(snap){
  return ready&&!failCount&&performance.now()-checkedAt<2200&&!!snap&&
    Date.now()/1000-snap.timestamp<2&&Date.now()/1000-snap.timestamp>=-.3;
 }
 // Validate every participating side independently of the selected 3D arm.
 // A fresh HTTP timestamp cannot make frozen or inconsistent motor feedback current.
 function checkFeedback(){
  validUntil=-Infinity;
  const snap=sessionSnapshot();
  if(!active()||(!isRun(state.action)&&state.action!=='trial')||!fresh(snap)||!['paused','running','return_wait'].includes(state.state)||
     snap.state!==state.state||snap.timestamp<state.started)return;
  if(owner!==state.id){owner=state.id;telemetry.clear()}
  const sides=Object.keys(snap.sides||{});
  const required=state.side==='auto'?(plan?.selected?.length?plan.selected:sides):
    state.side==='both'?['left','right']:[state.side];
  if(!required.length||sides.length!==required.length)return;
  let expiry=Infinity;
  for(const key of required){
   const row=snap.sides[key], y=row?.yam, v=y?.position;
   if(!['left','right'].includes(key)||row?.state!==state.state||!Array.isArray(v)||v.length!==7||
      !v.every(Number.isFinite)||v.slice(0,6).some(x=>Math.abs(x)>4*Math.PI)||v[6]<-.1||v[6]>1.1||
      !Number.isSafeInteger(y.sequence)||y.sequence<0||!Number.isFinite(y.monotonic_ns)||y.monotonic_ns<0)return;
   if(state.state==='return_wait'&&(row.return_ready!==true||!['off','unlocked'].includes(row.button)))return;
   const prev=telemetry.get(key);
   if(prev&&(snap.timestamp<prev.at||y.sequence<prev.seq||y.monotonic_ns<prev.time||
       (y.sequence===prev.seq)!==(y.monotonic_ns===prev.time)))return;
   const changed=prev?.seq===y.sequence?prev.changed:checkedAt;
   telemetry.set(key,{at:snap.timestamp,seq:y.sequence,time:y.monotonic_ns,changed});
   expiry=Math.min(expiry,changed+2000);
  }
  validUntil=expiry;
 }
 const feedbackCurrent=()=>fresh(sessionSnapshot())&&performance.now()<validUntil;
 // A motion confirmation belongs to one server offer and one supervised session.
 function offer(){
  const trial=state?.action==='trial'&&['unlock','park'].includes(state.control)&&here()&&!daily()&&['left','right'].includes(state.side);
  if(!(trial||daily()&&isRun(state?.action))||document.hidden||!active()||!state.id||state.prompt||
     !dev?.installed||dev.inspection||busy||!token||!/^[0-9a-f]{32}$/i.test(state.control_nonce||''))return '';
  const snap=sessionSnapshot(),op=state.control;
  const recovery=trial&&state.state==='paused';
  if(op==='unlock'&&!recovery)return '';
  const expected=recovery?'paused':op==='park'?(state.state==='return_wait'?'return_wait':'running'):op==='resume'?'paused':'';
  if(!expected||!feedbackCurrent()||snap.timestamp<state.started||state.state!==expected||snap.state!==expected)return '';
  if(Date.now()/1000-snap.timestamp>=.9)return '';
  const row=snap.sides?.[state.side];
  if(recovery&&(row?.trial_action!==op||row.trial_reason!=='ready'))return '';
  if(trial&&!(op==='unlock'?['locked']:['off','unlocked']).includes(row?.button))return '';
  const key=[state.id,op,state.control_nonce].join('/');
  return key===consumedKey?'':key;
 }
 function clearOffer(){
  controlKey='';
  $('wcontrolConfirm').checked=false;
 }
 function presentOffer(){
  const key=offer();
  if(controlKey!==key){clearOffer();controlKey=key}
  const interrupted=state?.action==='trial'&&state.state==='paused'&&active()&&!state.prompt;
  set('wcontrol',!!key||interrupted);
  $('wcontrolConfirm').disabled=!key;
  for(const op of ['park','resume','unlock']){
   const available=!!key&&op===state.control;
   set('w'+op,available||interrupted&&op==='park');$('w'+op).disabled=!available||!$('wcontrolConfirm').checked;
  }
  const retry=state?.state==='return_wait';
  put('wpark',retry?T('Continue return and stop','继续回位并停机'):T('Return and stop','回位并停机'));
  if(interrupted){
   const hint=!key?T('Follow is paused. Support both arms. Return requires fresh feedback and a released switch.','跟随暂停，请支撑主从臂。信号恢复稳定、悬停信号解除后才可回位。'):
    state.control==='unlock'?T('Support the leader before releasing its hold. YAM stays still. A separate confirmation is required to return.','请先支撑主臂。解除锁力只影响主臂，YAM 保持当前位置。回位需要另行确认。'):
    T('Confirm support at the starting pose, empty jaw and clear path. Return ends this trial without acceptance.','确认起点有支撑、路径与夹爪清空。回位后停机，本次试动不计入验收。');
   put('wcontrolHint',hint);
  }else if(key)put('wcontrolHint',retry?
   T('Signal restored. Motors are on. Confirm a clear path, empty jaw and support at the starting pose before continuing. No automatic restart.',
     '信号已恢复，电机仍使能。确认路径和夹爪清空、终点有支撑，再继续回位。不会自动继续。'):state.action==='trial'?
   T('Return this YAM to its starting pose, then release torque. Ensure support at the destination. Clear the path and jaw. No obstacle detection. Keep the leader still.','本侧 YAM 回到本轮起始姿态，随后卸力。确认终点有可靠支撑，清空路径和夹爪。无自动避障，保持主臂不动。'):
   state.control==='park'?
   T('Release leader hold first. Keep clear of buttons during the return. The arms return to their engagement pose with grippers unchanged, then switch off torque.','请先解除主臂悬停，回位中勿碰按键。手臂回到本轮接合姿态后停机卸力，回位时夹爪保持不动。'):
   T('Resolve the fault and realign the arms. Match the handle opening and hold button state from before the pause.','先排除故障并重新对齐主从臂。手柄开度和悬停按键状态要与暂停前一致。'));
 }
 function submitOffer(op){
  if(!controlKey||controlKey!==offer()||state.control!==op||!$('wcontrolConfirm').checked||$('w'+op).disabled){
   clearOffer();presentOffer();return;
  }
  const body={action:op,id:state.id,nonce:state.control_nonce,value:op.toUpperCase()};
  consumedKey=controlKey;clearOffer();send(body);
 }
 function promptText(key){
  const s=state?.side||'';
  return ({
   closed:T('1 / 4   Fold the arm to its reference. Close the handle.','1 / 4   主臂回折至基准姿态，手柄完全合拢。'),
   comfort:T('2 / 4   Open to your usual comfortable grip. This sets 70% opening. Too small an angle makes closing sensitive.','2 / 4   保持主臂回折，张开到日常舒适位置。这一步对应夹爪开度 70%，手柄张开过小会使捏合过于灵敏。'),
   open:T('3 / 4   Open the handle fully.','3 / 4   将手柄完全张开。'),
   reclose:T('4 / 4   Close the handle again.','4 / 4   再次完全合拢手柄。'),
   save:T('Type '+s+' to replace this side’s pairing. A new trial will be required.','输入 '+s+' 保存并替换这一侧的配对。保存后须重新试动。'),
   enable:T('RC25 adaptive following up to 1.6 rad/s. Keep both arms folded and still through startup. Begin with small movements. ','RC25 跟随上限已调高到 1.6 rad/s。启动时主从臂保持摆正静止，开始跟随后先小幅试动。')+T('Check the actual devices below. Clear all motion paths and both grippers. A trained operator must be at the physical stop. Type ENABLE to apply power and cycle the gripper(s).','逐项核对下方实际设备。现场人员守在实体急停旁，确认运动范围和夹爪清空。输入 ENABLE 后会使能电机，夹爪将自动开合。'),
   pass:T('Confirm the correct side, all directions, full grip movement, hold if fitted, and torque off. Type PASS only after verifying the physical result. Otherwise cancel.','现场确认左右、各轴方向、夹爪开合、悬停（如有）及停机卸力。全部符合才输入 PASS，否则取消。')
  })[key]||'';
 }
 function statusText(){
  if(!local)return T('Preview on this computer','离线预览');
  if(failCount)return T('Connection interrupted','连接中断');
  if(!ready)return T('Reading workstation…','正在读取工作站…');
  if(dev?.inspection)return T('Inspection only','仅检查连接');
  if(active()){
   if(state.state==='running'&&isRun(state.action)&&!feedbackCurrent())return T('Check feedback','请核实反馈');
   return ({aligning:T('Check starting pose','请核对起始姿态'),prompt:T('Waiting for you','等待现场操作'),running:T('Following','正在跟随'),stopping:T('Stopping…','正在停止…'),
    return_wait:T('Return paused · powered','回位暂停 · 仍使能'),paused:T('Following paused','跟随已暂停'),parking:T('Returning…','正在回位…'),resuming:T('Resuming…','正在恢复跟随…')})[state.state]||T('In progress','执行中')
  }
  if(!dev?.installed)return T('Installation required','需要安装');
  if(dev.busy)return T('Device in use','设备被占用');
  if(planAction)return jobs()[planAction];
  return T('Workstation connected','工作站已连接');
 }
 function switchResult(st,side){
  if(st?.action!=='check'||st.active||st.state!=='done'||failCount)return '';
  const results=[];
  for(const line of st.lines||[]){
   const match=/^ET_SWITCH (left|right) (latching|momentary) (latching|momentary|unclear)$/.exec(line);
   if(!match||side&&side!==match[1])continue;
   const [,key,mode,hint]=match;
   const prefix=sideLabel(key)+' · ';
   if(hint==='unclear'){
    results.push(prefix+T('Unclear signal. Repeat two short taps, 2 s apart.','信号不明确。请间隔 2 秒短按两次重试。'));
    continue;
   }
   const label=hint==='latching'?T('Latching','自锁式'):T('Momentary','瞬时式');
   results.push(prefix+(hint===mode?T('Signal matches ','信号符合已选的')+label:
    T('After two short taps, try ','若已短按两次，建议在单臂试动中选择')+label+T(' in Guided trial.','。')));
  }
  return results.join(' / ');
 }
 function setupText(){
  const act=planAction, pairing=act==='pair', reading=act==='check';
  if(!act)return;
  all('.pairField').forEach(e=>e.hidden=!pairing);
  set('wrenewRow',act==='trial');
  const saved=plan?.sides?.[chosen()];
  set('wretest',act==='trial'&&saved?.verified===true&&!saved?.issues?.length&&!$('wrenew').checked&&!$('whold').value);
  const mode=saved?.button;
  set('wchangeRow',!!saved&&(pairing||act==='trial'&&['latching','momentary'].includes(mode)));
  $('whold').disabled=!$('wchange').checked;
  set('wholdRow',act==='trial'&&['latching','momentary'].includes(mode));
  put('wholdSaved',mode==='latching'?T('Saved · latching','已保存 · 自锁式'):T('Saved · momentary','已保存 · 瞬时式'));
  $('whelp').href=isRun(act)?'#daily':'#pair';
  const tip=act==='trial'?switchResult(state,chosen()):'';
  put('wexplain',(tip?tip+' ':'')+({
   pair:T('New sides default to Latching. Recalibration keeps the saved mode. To replace it, check Change hold mode and choose the fitted switch. Capture four handle positions.','新配对默认自锁式，重新标定保留原设置。要更改，请勾选「修改本侧悬停模式」并按实物选择。采集四次手柄位置。'),
   check:T('Read inputs for 15 s. Check directions. If fitted, tap twice, 2 s apart. No YAM commands.','只读 15 秒。核对各轴方向。有悬停按钮时请短按两次，间隔 2 秒。不会启动 YAM。'),
   trial:T('Fold, align and support both arms. The current leader pose sets the trial reference. Begin with small movements. ENABLE cycles the gripper and revokes prior approval. PASS saves calibration. Switch mode changes only if explicitly selected.','请将主从臂摆正对齐、托稳并合拢手柄。以当前主臂姿态标定，先小幅试动。ENABLE 后夹爪全程开合，上次验收失效。PASS 后保存标定。只有勾选修改并明确选择时才更新悬停模式。'),
   restart:T('Check the selected pairs and restore their CAN links if needed. Ubuntu may ask for permission. Type ENABLE only after the checks. The grippers will cycle.','先检查所选配对，必要时尝试恢复已配对的 CAN 连接，Ubuntu 可能请求授权。检查通过后需输入 ENABLE，夹爪会自动开合。'),
   run:T('Single-side check using the accepted settings. Confirm the side before ENABLE. The gripper will cycle. No calibration changes.','沿用已验收参数试操，不改标定。请核对侧别，输入 ENABLE 后夹爪会全程开合。')
  })[act]);
  put('wsafety',pairing||reading?T('I verified the side and stopped recording and control. The arms are supported, YAM is off and the leader is powered.','已确认侧别，停止录制和遥操，手臂已支撑，从臂断电，主臂通电。'):T('I am at the physical stop. The arms are folded, handles closed, hold released, paths clear and recording stopped.','我在现场且可随时急停，已回折、手柄合拢、解除悬停，路径和夹爪已清空，已停录。'));
  put('wbegin',pairing?T('Read reference','读取基准'):reading?T('Check for 15 s','检查 15 秒'):act==='trial'?T('Calibrate & check','对齐标定并检查'):T('Check before enabling','开始使能前检查'));
  const available=!pairing||($('wusb').value&&$('wcan').value&&$('wbutton').value);
  $('wbegin').disabled=!available||!$('wconfirmed').checked||busy||!!failCount||!ready||active()||!dev?.installed||dev?.busy||dev?.inspection;
 }
 function selectMenu(id, values){
  const menu=$(id),old=menu.value;
  menu.replaceChildren();
  for(const [v,t] of values)options(menu,v,t);
  if(values.some(([v])=>v===old))menu.value=old;
 }
 function menus(reset=false){
  if(!planAction)return;
  const sides=planAction==='run'?['left','right']:isRun(planAction)?['auto','both','left','right']:planAction==='check'?['left','right','both']:['left','right'];
  if(reset){modeScope='';$('wchange').checked=false;pairChoices.clear();$('wrenew').checked=false;$('whold').value=''}
  if(reset)for(const k of ['wside','wusb','wcan','wbutton'])$(k).value='';
  selectMenu('wside',sides.map(s=>[s,sideLabel(s)]));
  syncPairButton();
  const placeholder=['',T('Choose from labels','按实物标签选择')];
  selectMenu('wusb',[placeholder,...(dev?.ports||[]).map(p=>[p.path,p.tty.split('/').pop()+' · '+p.path.split('/').pop()])]);
  selectMenu('wcan',[placeholder,...(dev?.cans||[]).map(c=>[c.serial,c.channel+' · '+c.serial+(c.up?'':' · DOWN')])]);
  setupText();
 }
 function renderSession(){
  const st=state;
  set('sessionStrip',active());
  $('wlink').href=isRun(st?.action)?'#teleop':'#yam';
  presentOffer();
  set('wprocess',!!st?.id&&!planAction&&(active()||daily()===isRun(st.action)));
  if(!st?.id||planAction)return;
  const sides=Object.keys(sessionSnapshot()?.sides||{});
  const side=st.side==='auto'&&sides.length?(sides.length===2?'both':sides[0]):st.side;
  const pr=st.prompt, key=pr?.key, name=jobs()[st.action]+' · '+sideLabel(side);
  const nextKey=pr?.nonce||'';
  if(nextKey!==promptKey){$('wanswer').value='';promptKey=nextKey}
  const saving=['save','enable','pass'].includes(key);
  const hasPower=st.action==='trial'||isRun(st.action);
  if(active()&&hasPower&&gripSession!==st.id&&['left','right'].includes(side)){
   gripSession=st.id;
   $('ysel').value=side;
   drawGrip();
  }
  const shifts=hasPower&&!pr&&['working','running','error'].includes(st.state)?Object.entries(st.leader_shift||{}):[];
  const settled=shifts.every(([,m])=>m.phase==='steady');
  const notice=shifts.map(([s,m])=>sideLabel(s)+T(' leader moved','主臂发生移动')+' · J'+m.joint+' '+T('peak change ','最大变化 ')+m.degrees.toFixed(1)+'°');
  if(notice.length)notice.push(st.state==='error'?T('Start incomplete. Check the error below.','启动未完成，请查看下方报错。'):
   st.state==='running'?T('Movement detected during startup.','以上为启动期间的变化记录。'):
   settled?T('Stable at last check. Keep still until following starts.','复核时已稳定，请保持不动，等待开始跟随。'):
   T('Keep the leader still. Checking again automatically.','请稳住主臂，系统正在自动复核。'));
  const shiftText=notice.join('\n');
  if($('wshift').textContent!==shiftText)put('wshift',shiftText);
  $('wshift').dataset.steady=String(settled&&st.state!=='error');
  set('wshift',!!shiftText);
  const snap=sessionSnapshot();
  const held=st.state==='paused'||(st.state==='running'&&['paused','gap','error'].includes(snap?.state));
  const stale=active()&&st.state==='running'&&(!fresh(snap)||snap.state!=='running'||hasPower&&!feedbackCurrent());
  const warning=held?T('Following paused. Support the arms and inspect the connection.','已暂停跟随，请托稳机械臂并排查连接。'):stale?T('Feedback interrupted. Verify the physical state now.','反馈已中断，请立即核实实机状态。'):'';
  const actual=failCount||st.state==='paused'?statusText():warning?T('Check equipment','请检查设备'):statusText();
  put('wlink',name+' · '+actual+' ↗');
  put('wtitle',name);put('wclock',pr?Math.max(0,Math.ceil(pr.expires-Date.now()/1000))+' s':'');
  const ended=st.state==='done'&&st.parked&&st.unverified_return?
   T('Returned. Verify torque off. Trial incomplete, calibration was not saved.','已回位，请核实卸力。试动未验收，未保存标定。'):
   st.state==='done'&&st.parked===true?
   T('Return completed. Check the final position and verify that motor torque is off.','已回到本轮接合姿态，请现场核对位置并确认电机已卸力。'):
   st.state==='error'?T('Controller stopped reporting normal progress. Verify power and inspect the log before retrying.','控制程序报错。再次操作前，请核实电源状态并查看日志。'):st.state==='cancelled'?T('Cancelled. Check the equipment before returning to work.','已取消，请核实设备状态。'):st.action==='pair'?T('Pairing saved. Check input, then run a guided trial.','配对已保存，接下来请检查主臂，再做单臂试动。'):st.action==='check'?T('Input check finished. Review the results in Diagnostics.','读取结束，请在诊断中复核结果。'):st.action==='trial'?T('Trial completed. Check the approved pairing below.','试动结束，请核对下方验收状态。'):T('Session ended. Verify torque is off.','会话已结束，请现场确认已经卸力。');
  const waiting=st.state==='return_wait';
  const reasons=Object.values(snap?.sides||{}).map(d=>d.return_reason);
  const waitText=(controlKey?T('Feedback restored. A fresh confirmation is required.','反馈已恢复，需重新确认。'):!fresh(snap)?T('Feedback stale. Check support and power on site.','反馈过期，现场核实支撑和供电。'):
    reasons.includes('button')?T('Hold signal detected. Check the switch and release it.','检测到悬停信号，请核对按键并解除悬停。'):
    T('Leader signal interrupted. Check the connection.','主臂信号中断，请检查连接。'))+
    T(' Return paused. Motors remain on. Direct stop releases torque.',' 回位暂停，电机仍使能。直接停机会卸力。');
  const underway=waiting?waitText:st.state==='parking'?T('Returning to the engagement pose. Keep clear and leave the hold button untouched.','正在回到本轮接合姿态，请远离运动范围，勿碰悬停按键。'):st.state==='resuming'?T('Waiting for confirmation from the controller. Stay clear.','等待控制器确认恢复，请远离运动范围。'):st.state==='stopping'?T('Waiting for shutdown. Support the arms.','等待停机，请支撑机械臂。'):st.state==='running'?(st.action==='trial'?T('Test each axis separately, then close, open and close the grip. Test hold twice if fitted. For acceptance, release hold and verify parked first. Confirm support and a clear path before Return and stop.','逐个试动各轴，夹爪完成合、开、合。有悬停时测试两次锁定和解锁。验收前请解除悬停并确认显示“已回折”。清空路径、确认终点支撑后选回位并停机。'):T('Closing this tab keeps the arms active. Stop now skips the return motion.','关闭页面不会停机。直接停止会跳过回位。')):st.action==='check'?T('Support the leader. If fitted, briefly tap the hold button twice, 2 s apart.','托稳主臂。有悬停按钮时请短按两次，间隔 2 秒。'):(st.action==='trial'||st.action==='restart'||st.action==='run')?T('Waiting for engagement. Keep the leader steady and the handle closed. Small shifts are rechecked automatically. Wait for Following before moving.','等待接合。请稳住主臂、合拢手柄，轻微偏移会自动复核。显示跟随后再操作。'):T('Waiting for the controller. Keep clear.','等待控制器反馈，请保持距离。');
  const reason=snap?.sides?.[st.side]?.trial_reason;
  const trialPaused=st.state==='paused'&&st.action==='trial';
  const align=trialPaused?(!fresh(snap)?T('Waiting for fresh status.','等待最新反馈。'):({
    button:T('Hold signal is active. Support the leader and check the switch.','悬停信号仍有效。请支撑主臂，核对按钮状态。'),
    tracking:T('Follower position differs from the held target. Verify support.','从臂偏离保持位置，请核实支撑。'),
    steady:T('Keep the leader still while readings settle.','请稳住主臂，正在复核连续回包。'),
    ready:T('Feedback restored. Following stays paused. Motors may still be powered.','已连续收到回包。跟随仍暂停，电机可能仍在出力。')
  })[reason]||T('Leader feedback lost. Following is paused. Verify support and power. Return requires fresh input and confirmation.','主臂反馈中断，跟随暂停。请核实支撑和供电，回包稳定后需重新确认回位。')):st.state==='paused'&&isRun(st.action)&&!controlKey?
     T('Support the arms and check the connection. Realign the arms and restore the previous handle opening and hold button state. Resume appears after alignment is verified.',
       '请托稳机械臂、排查连接，重新对齐主从臂。将手柄开度和悬停按键恢复到暂停前的状态。控制器确认对齐后才会显示恢复按钮。'):'';
  const checking=active()&&st.state==='aligning'&&hasPower&&!failCount;
  const alignment=hasPower&&!failCount&&(checking||st.state==='error')?st.alignment:null;
  const follower=alignment?.reason==='follower';
  const hot=follower&&alignment.peak_temp>=50;
  const instruction=follower?(hot?T(
   'Allow the YAM to cool below 50°C. Check highlighted follower joints against the folded pose.',
   '请等 YAM 降到 50°C 以下，并核对高亮从臂关节的回折姿态。'):alignment.learning?T(
   'Support the YAM in its standard folded pose. Highlighted joints are outside the initial calibration range.',
   '请托稳从臂，按标准姿态回折。高亮关节超出首次标定范围。'):T(
   'Return the highlighted YAM joints to the saved pose. After replacing hardware, pair this side again.',
   '请托稳从臂，将高亮关节调回已标定姿态。更换硬件后请重新配对本侧。')):alignment?.reason==='follower_steady'?T(
   'Support the YAM and hold still. Checking again automatically.',
   '请托稳从臂并保持不动，系统正在自动复测。'):alignment?.reason==='follower_feedback'?T(
   'Waiting for disabled YAM feedback. Check YAM power, CAN, and whether another controller is active.',
   '正在等待从臂卸力状态反馈。请检查 YAM 电源、CAN 连接及其他遥操程序。'):alignment?.reason==='feedback'?T(
   'Waiting for fresh leader feedback. Check the leader connection. Follower remains off.',
   '正在等待主臂回包。请检查主臂连接。从臂保持未使能。'):alignment?.reason==='steady'?T(
   'Hold the leader still and release the hold button. Follower remains off.',
   '请托稳主臂并松开悬停按钮。从臂保持未使能。'):T(
   'Return the highlighted joints to their paired angles. Close the handle and hold still. Follower remains off.',
   st.action==='trial'?'请摆正主从臂，合拢手柄、解除悬停并保持稳定。':'请将高亮关节调回配对角度，合拢手柄并保持稳定。从臂保持未使能。');
  const retry=pr?.retry;
  const retryText=retry?T(retry.en,retry.zh)+' ':'';
  put('wstep',!active()?(switchResult(st)||ended):pr?retryText+promptText(key):checking?(alignment?.side?sideLabel(alignment.side)+' · ':'')+instruction:align||warning||underway);
  const rows=alignment?.rows||[];
  set('walign',!!rows.length);
  $('walignRows').replaceChildren(...rows.map((row,i)=>{
   const tr=document.createElement('tr');
   tr.dataset.outside=String(row.outside);
   const joint=document.createElement('th');
   joint.scope='row';
   joint.textContent='J'+(i+1)+' · ID '+(i+(follower?1:0));
   tr.append(joint);
   const delta=(row.delta>0?'+':'')+row.delta.toFixed(2)+'°';
   for(const value of [row.actual.toFixed(2)+'°',row.target.toFixed(2)+'°',row.outside?delta+' · '+T('Outside range','超范围'):delta]){
    const cell=document.createElement('td');
    cell.textContent=value;
    tr.append(cell);
   }
   return tr
  }));
  const lines=st.lines||[], last=lines.filter(x=>/\/dev\/serial\//.test(x)&&x.length<210);
  const message=trialPaused?T('Input interrupted. Follow is paused. Direct stop releases torque.','输入曾中断，跟随已暂停。直接停止会卸力。'):st.error?.startsWith('Targets frozen.')?
   T('Targets frozen. Realign before resuming or stop now.','从臂目标位置已保持。请重新对齐后恢复跟随，或直接停止。'):
   st.error==='Return unconfirmed. Verify arm position and power on site.'?
    T(st.error,'回位未得到确认，请现场核实手臂位置与供电。'):st.error;
  const detail=follower?T('YAM peak temperature ','YAM 从臂最高温度 ')+alignment.peak_temp+'°C':alignment?.close?
   T('Handle is open. Close it fully.','手柄未合拢，请完全合拢。'):'';
  if(key==='enable')for(const line of lines){
   const row=/^ET_ENTRY (left|right) (.+)$/.exec(line);
   if(row)last.push(sideLabel(row[1])+T(' · This start only, leader / YAM (°) ',' · 本轮起点，主臂 / YAM (°) ')+row[2]);
  }
  const leaderLine=lines.find(x=>x.startsWith('Leader trial reference (degrees) '));
  if(key==='enable'&&leaderLine)last.push(leaderLine.replace('Leader trial reference (degrees)',T('Leader J1–J6 (°)','主臂 J1–J6 实测基准（°）')));
  const refLine=lines.find(x=>x.startsWith('YAM folded reference (degrees) '));
  if(key==='enable'&&refLine)last.push(refLine.replace('YAM folded reference (degrees)',T('YAM reference (°)','本侧 YAM 回折基准（°）')));
  const cause=st.state==='error'||hot?[...lines].reverse().find(x=>/YAM (temperature|folded pose|thermal guard) \//.test(x)):'';
  const fault=st.state==='error'?Object.entries(snap?.sides||{}).filter(([,d])=>d.error).map(([k,d])=>sideLabel(k)+' · '+d.error).join(' / '):'';
  put('wphysical',key==='enable'?last.join('\n'):[detail,cause,fault,message].filter(Boolean).join('\n'));
  const samples=Object.entries(fresh(snap)?snap.sides||{}:{}).map(([s,d])=>{
   let t=sideLabel(s)+' · '+T('samples ','读取 ')+(d.samples||0);
   if(Array.isArray(d.button_history)&&d.button_history.length)t+='   ID 7 '+d.button_history.join(' → ')+'°'+(st.action==='check'?T(' · signal only',' · 仅读信号'):' · '+(d.button==='locked'?T('Hold','悬停'):d.button==='unlocked'?T('Released','已释放'):T('Pending','待确认')));
   if(d.missing_counts?.[7])t+=T(' · ID 7 missed replies (total) ',' · ID 7 累计缺包 ')+d.missing_counts[7];
   if(d.startup_settled)t+=T(' · leader settled after retry ',' · 主臂已自动等稳 ')+d.startup_settled;
   if(d.return_skipped)t+=T(' · delayed return steps skipped ',' · 回位延迟跳帧 ')+d.return_skipped;
   if(d.switch_recovered)t+=T(' · switch rechecked ',' · 悬停信号复核恢复 ')+d.switch_recovered;
   if(d.leader_bad_reads)t+=T(' · rejected leader reads ',' · 主臂异常读取 ')+d.leader_bad_reads;
   if(Number.isInteger(d.last_duplicate_id))t+=T(' · last duplicate ID ',' · 最近重复回包 ID ')+d.last_duplicate_id;
   if(d.missing?.length)t+=T(' · missing now ',' · 当前缺失 ')+d.missing.join(', ');
   if(Array.isArray(d.limited_axes)&&d.limited_axes.length)t+='   '+T('At limit ','到达行程边界 ')+d.limited_axes.map(i=>'J'+(i+1)).join(', ');
   const recoveries=(d.recovered||0)+(d.startup_recoveries||0);
   if(recoveries)t+=T(' · auto-recovered ',' · 自动恢复 ')+recoveries;
   if(st.state==='running'&&d.state==='running'){
    const lag=(d.lag_deg||[]).map(Math.abs), peak=Math.max(...lag);
    if(peak>=1&&Number.isFinite(d.rate_rad_s))t+=T(' · command rate cap ',' · 指令速率上限 ')+d.rate_rad_s.toFixed(2)+' rad/s';
    if(peak>=1)t+=T(' · command lag J',' · 指令滞后 J')+(lag.indexOf(peak)+1)+' '+peak.toFixed(1)+'°';
    if(Number.isFinite(d.angles_deg?.[6]))t+=T(' · handle ',' · 手柄 ')+d.angles_deg[6].toFixed(1)+'°';
    if(Number.isFinite(d.command?.[6])&&Number.isFinite(d.yam?.position?.[6]))
     t+=T(' · jaw command / feedback ',' · 夹爪指令 / 反馈 ')+Math.round(100*d.command[6])+'% / '+Math.round(100*d.yam.position[6])+'%';
   }
   if(waiting&&!d.return_ready&&d.return_reason)t+=d.return_reason==='button'?T(' · hold signal',' · 悬停信号'):T(' · lost feedback',' · 反馈中断');
   if(st.action==='trial'&&st.state==='paused')return t;
   if(d.tested)t+='   '+T('axes ','已测轴 ')+d.tested.join(', ')+'   '+T('grip ','夹爪 ')+d.hand_phase+'/3   '+T('hold ','锁定 ')+d.lock_cycles+'   '+(d.parked?T('parked','已回折'):T('away','未回折'));
   if(st.action==='trial'&&st.state==='running'&&Array.isArray(d.tested)){
    const missing=[1,2,3,4,5,6].filter(i=>!d.tested.includes(i));
    const next=!d.hand_phase?T('Start folded with jaw closed','先回折并合拢手柄'):
     missing.length?T('Check J','待测 J')+missing.join(',')+T(' · one at a time, 3° or more, others under 2°',' · 单轴至少 3°，其余小于 2°'):
     d.hand_phase<3?(d.hand_phase===1?T('Open fully','完全张开'):T('Close fully','完全合拢')):
     d.button!=='off'&&d.lock_cycles<2?T('Complete two hold cycles','完成两次锁定与解除'):
     !d.parked?T('Return to folded pose before acceptance','验收前先回折并合拢手柄'):T('Checks complete. Confirm support before return','已完成检查，确认支撑后再回位');
    t+=' · '+next;
   }
   return t
  });
  put('wevidence',active()&&!pr?samples.join(isRun(st.action)?'   /   ':'\n'):'');
  const blocking=busy||!!failCount||!ready||!!dev?.inspection||!!pr&&Date.now()/1000>=pr.expires;
  set('wreply',!!pr); set('wanswer',saving);set('wcancel',false);
  set('wstop',active()&&st.state!=='stopping');
  set('wdiag',!pr&&st.action!=='pair'&&!!snap);
  put('wreply',key==='enable'?T('Enable on site','现场使能'):key==='save'?T('Save pairing','保存配对'):key==='pass'?T('Accept trial','验收通过'):T('Capture position','采集当前位置'));
  const stopName=pr||!hasPower?T('Cancel','取消'):T('Stop now · no return','直接停机 · 不回位');
  set('wfall',active()&&hasPower&&!pr);
  put('wstop',stopName);put('wquick',stopName);
  $('wanswer').placeholder=key==='save'?st.side:key==='pass'?'PASS':key==='enable'?'ENABLE':'';
  $('wreply').disabled=blocking||!pr||(saving&&input()!==$('wanswer').placeholder);
  $('wanswer').disabled=blocking;
  $('wstop').disabled=$('wquick').disabled=stopPending||st.state==='stopping';
  $('wcancel').disabled=busy||st.state==='stopping';
  const log=lines.join('\n');if($('wlog').textContent!==log){put('wlog',log);$('wlog').scrollTop=$('wlog').scrollHeight}
 }
 function paint(){
  refreshLinks();
  const status=statusText(), blocked=dev?.inspection||!dev?.installed||dev?.busy;
  set('wintro',!local||!!dev?.inspection||!!dev&&!dev.installed);
  set('openConsole',!local);
  set('wlaunch',local&&!planAction&&!active()&&!dev?.inspection);
  set('wsetup',!!planAction&&!active());set('wrefs',false);
  put('wstatus',status);$('wled').dataset.kind=failCount||dev?.inspection||['paused','return_wait'].includes(state?.state)||(state?.state==='running'&&isRun(state?.action)&&!feedbackCurrent())?'warn':ready&&(!blocked||active())?'on':'';
  put('wcounts',dev?'USB × '+dev.ports.length+'   /   CAN × '+dev.cans.length:'');
  put('winfo',!local?T('For physical equipment, install the kit and start the console on the connected Ubuntu computer. The curves below use example data.','连接实机时，请先在连接机械臂的 Ubuntu 电脑安装套件并启动控制台。下方使用示例曲线。'):dev?.inspection?T('USB and CAN inventory only. No motor feedback was requested.','当前仅核对 USB 与 CAN 设备清单，未请求电机反馈。'):T('Complete installation on the connected computer, then restart the local console.','请在连接机械臂的电脑上完成安装并重新打开本机控制台。'));
  if(dev?.reference&&Object.keys(dev.reference).length){
   const rows=Object.entries(dev.reference).map(([s,r])=>sideLabel(s)+' · '+(r.leader?T('Leader USB present','主臂 USB 已识别'):T('Leader USB missing','主臂 USB 缺失'))+'   /   YAM '+(r.channel||T('adapter missing','未匹配到转接器')));
   put('wrefs',rows.join('\n'));set('wrefs',true);
  }
  all('[data-job]').forEach(e=>e.disabled=busy||!ready||!!blocked||!!failCount);
  if(planAction)setupText();
  renderSession();
  // Rendering must not block the stop UI or cancel polling on a graphics error.
  try{window.ETFollower?.update(state,live,local&&ready&&!failCount&&!busy&&!dev?.inspection,plan?.selected)}
  catch(e){console.error('Follower display',e)}

  tell(error|| (failCount?T('Local connection lost. Retrying status only. Check the physical stop if necessary.','本机连接中断，正在重新读取状态。必要时请使用实体急停。'):''));
 }
 function schedule(delay){
  clearTimeout(pollTimer);
  if(local&&(active()||here()||failCount||!ready))pollTimer=setTimeout(()=>sync(false),delay);
 }
 async function get(path){
  const res=await fetch('/api/'+path,{cache:'no-store',signal:requestLimit(),headers:{'X-ET-Session':token}});
  if(!res.ok)throw Error('Offline');
  return res.json()
 }
 function infoFast(){return ['return_wait','parking','paused'].includes(state?.state)}
 async function sync(refresh=true){
  if(!local){paint();return}
  if(busy)return;
  const t=++epoch, started=performance.now();
  clearTimeout(pollTimer);
  try{
   const data=await readStatus();if(t!==epoch)return;
   const info=await get('wizard');
   const needs=refresh||!!failCount||!dev||state?.active!==info.active||(!info.active&&here()&&++readTicket%2===0);
   const ports=needs?await get('devices'):dev;
   if(t!==epoch)return;
   if(active()&&state.id!==info.id)error=T('Session changed. Verify the equipment before resuming.','会话已变化，请先确认实机状态。');
   if(failCount)error=T('Connection restored. Verify the current step. No command was replayed.','连接已恢复，请核对当前步骤。未重放任何指令。');
   const changed=JSON.stringify(dev)!==JSON.stringify(ports);
   if(info.id!==state?.id||info.active!==state?.active)clearOffer();
   state=info;dev=ports;live=data.runtime;ready=true;failCount=0;checkedAt=started;checkFeedback();
   if(state.active||dev.inspection||!dev.installed)planAction='';
   // Auto-focus a fault only for the controller session that produced it.
   // An imported report or a scan must never masquerade as a live alarm.
   if(info.id && info.action!=='pair' && !dev.inspection && live &&
      live.mode===(isRun(info.action)?'start':info.action) && live.timestamp>=info.started-.3 &&
      (info.active||Math.abs(Date.now()/1000-live.timestamp)<15) &&
      (['error','paused','gap'].includes(live.state)||['error','paused'].includes(info.state))){
    const entries=Object.entries(live.sides||{});
    const hit=entries.find(([,d])=>d.error)||entries.find(([,d])=>d.last_missing_group?.length)||entries[0];
    const fingerprint=hit&&[info.id,hit[0],hit[1].error,hit[1].last_missing_group].join(':');
    if(hit&&fingerprint!==lastAlert){
     try{applySnapshot(live,hit[0]);lastAlert=fingerprint}
     catch{error=T('Open Diagnostics to review the latest readings.','请在诊断页核对最近的控制器读数。')}
    }
   }
   if(changed&&planAction){$('wconfirmed').checked=false;menus()}
   if(!info.active&&here()&&(changed||(info.id&&info.id!==lastDone))){lastDone=info.id;loadPlan()}
  }catch{
   if(t!==epoch)return;
   ready=false;failCount++;error='';$('wconfirmed').checked=false;$('wanswer').value='';clearOffer();
  }
  paint();schedule(failCount?Math.min(8000,600*2**Math.min(failCount,4)):active()?(infoFast()?250:450):2600);
 }
 async function send(body){
  // A direct stop may supersede a pending request. An older response must not overwrite it.
  const urgent=body.action==='stop'||body.action==='cancel';
  if(!local||!dev||dev.inspection||stopPending||(busy&&!urgent))return;
  const request=++epoch;
  clearTimeout(pollTimer);busy=true;stopPending=urgent;error='';paint();
  try{
   const res=await fetch('/api/wizard',{method:'POST',signal:requestLimit(),headers:{'Content-Type':'application/json','X-ET-Session':token},body:JSON.stringify(body)});
   const next=await res.json();if(request!==epoch)return;
   if(!res.ok)error=next.error||T('Request declined. Check the current step.','请求被拒绝，请重新核对当前步骤。');
   else {state=next;planAction='';$('wconfirmed').checked=false}
  }catch{
   if(request!==epoch)return;
   failCount++;ready=false;error=T('No acknowledgement. Checking the controller. Do not repeat the command.','未收到确认，正在核对控制器状态。不要重复提交。')
  }finally{
   if(request===epoch){busy=false;stopPending=false;checkedAt=-Infinity;paint();sync(true)}
  }
 }
 all('[data-job]').forEach(b=>b.onclick=()=>{
  if(!local||!here()||daily()!==isRun(b.dataset.job)||active()||!ready||busy||dev?.inspection||b.disabled)return;
  planAction=b.dataset.job;error='';$('wconfirmed').checked=false;
  menus(true);paint();
 });
 $('wcontrolConfirm').onchange=presentOffer;
 $('wunlock').onclick=()=>submitOffer('unlock');
 $('wpark').onclick=()=>submitOffer('park');
 $('wresume').onclick=()=>submitOffer('resume');
 setInterval(()=>{if(controlKey&&controlKey!==offer()){clearOffer();paint()}},250);
 document.addEventListener('visibilitychange',()=>{
  clearOffer();$('wconfirmed').checked=false;$('wanswer').value='';
  if(!document.hidden&&local){checkedAt=-Infinity;if(here()||active())sync(true)}
  paint()
 });
 $('wretest').onclick=()=>{
  const key=chosen();
  if($('wretest').hidden||planAction!=='trial'||!['left','right'].includes(key)||active()||busy||failCount||!ready)return;
  retestSide=key;location.hash='teleop'
 };
 $('wback').onclick=()=>{planAction='';error='';paint()};
 $('wconfirmed').onchange=setupText;
 $('wchange').onchange=()=>{
  pairChoices.delete(chosen());$('whold').value='';$('wconfirmed').checked=false;
  syncPairButton();setupText()
 };
 $('whold').onchange=$('wrenew').onchange=()=>{$('wconfirmed').checked=false;setupText()};
 for(const id of ['wside','wusb','wcan','wbutton'])$(id).onchange=()=>{
  if(planAction==='pair'&&id==='wbutton')pairChoices.set(chosen(),$('wbutton').value);
  if(id==='wside')syncPairButton();
  $('whold').value='';$('wrenew').checked=false;$('wconfirmed').checked=false;setupText()
 };
 $('wbegin').onclick=()=>{
  if($('wbegin').disabled||!planAction||!$('wconfirmed').checked||!ready)return;
  const body={action:planAction,side:chosen()};
  if(planAction==='trial'&&$('wchange').checked&&!$('wholdRow').hidden&&$('whold').value)body.hold=$('whold').value;
  if(planAction==='trial'&&$('wrenew').checked)body.reference='renew';
  if(planAction==='pair'){
   const side=chosen(),saved=plan?.sides?.[side];
   if(!saved||typeof saved.paired!=='boolean')return;
   const edit=$('wchange').checked&&pairChoices.get(side)===$('wbutton').value;
   const button=edit?$('wbutton').value:saved.paired?saved.button:'latching';
   Object.assign(body,{port:$('wusb').value,serial:$('wcan').value,button});
   if(edit&&button!==(saved.paired?saved.button:'latching'))body.change_button='yes';
  }
  $('wconfirmed').checked=false;send(body)
 };
 $('wanswer').oninput=renderSession;
 $('wreply').onclick=()=>{
  if(!state?.prompt||$('wreply').disabled||Date.now()/1000>=state.prompt.expires)return;
  const v=input();$('wanswer').value='';
  send({action:'answer',id:state.id,nonce:state.prompt.nonce,value:v})
 };
 $('wquick').onclick=$('wstop').onclick=()=>{if(active())send({action:state.prompt?'cancel':'stop',id:state.id})};
 $('wcancel').onclick=()=>{if(active())send({action:'cancel',id:state.id})};
 $('wdiag').onclick=()=>{
  if(!state)return;
  const sides=live?.sides||{};
  $('side').value=Object.keys(sides).find(s=>sides[s].error||sides[s].last_missing_group?.length)||Object.keys(sides)[0]||'right';
  location.hash='diagnostics';refreshStatus()
 };
 window.stationUI={
  refreshLinks,
  refreshText(){clearOffer();menus();paint()},
  reload(){sync(true)},
  route(){
   clearOffer();choosePage();$('wconfirmed').checked=false;planAction='';$('wanswer').value='';
   if(daily()&&retestSide&&!active()&&ready&&!busy&&!failCount&&dev?.installed&&!dev?.inspection){
    planAction='run';menus(true);$('wside').value=retestSide;
   }
   retestSide='';paint();if(here()||active())sync(true)
  }
 };
 choosePage();paint();if(local)sync(true);
})();
