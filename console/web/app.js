'use strict';
const $ = id=>document.getElementById(id);
const all = sel=>Array.from(document.querySelectorAll(sel));
const put=(id,v)=>$(id).textContent=v;
const options=(o,v,t)=>o.add(new Option(t,v));
const el=(tag,t)=>{const e=document.createElement(tag);e.textContent=t;return e};
const local=location.protocol==='http:'&&location.hostname==='127.0.0.1'&&!document.documentElement.hasAttribute('data-portable');
let lang=navigator.language?.toLowerCase().startsWith('zh')?'zh':'en';
try{if(['zh','en'].includes(localStorage.getItem('et102m-language')))lang=localStorage.getItem('et102m-language')}catch{}
const T=(en,zh)=>lang==='zh'?zh:en;
const side=()=>$('side').value;
const sideName=s=>s==='left'?T('Left','左侧'):T('Right','右侧');
const ids=[0,1,2,3,4,5,6,7];
let names,labels,arm,issue,selected,selectedFrom,page='',token,report,currentSource='example',lastScan=null;
let closeUp='',watchSeq=0,timer,plan=null,yRequest=0,sessionError='',noticeContent=null;
const cases={
 wrist:['Wrist group offline','腕部成组离线',[4,5,6]],
 elbow:['Elbow group offline','肘部成组离线',[2,3,4,5,6,7]],
 one:['One node missing','单个节点缺失',[3]],panel:['Hold button absent','悬停按钮缺失',[7]],
 motion:['Intermittent replies','间歇缺包',[4,5,6]],none:['No bus replies','总线无回包',ids],
 timing:['Group timing','同步读取异常',[4,5,6]],repeat:['Duplicate reply','重复回包',[]],good:['All nodes responding','全部节点正常',[]]
};
function sample(key){
 const bad=cases[key][2],n=key==='motion'?46:0;
 return {kind:'example',rounds:49,received:ids.map(i=>bad.includes(i)?n:49),
 single:ids.slice(0,7).map(i=>bad.includes(i)&&key!=='timing'?(key==='motion'?2:0):3),
 individualRounds:3,duplicates:key==='repeat'?2:0,bad:0,example:key};
}
const cable=i=>i===7?T('Hold button ↔ base','悬停按钮 ↔ 底板'):i===0?T('Base board ↔ J1','底板 ↔ J1'):labels[i-1]+' ↔ '+labels[i];
function assess(d){
const isolate = T('Stop motion, support the arms and isolate power and USB before touching any connector.','停机并托稳机械臂，断开电源和 USB 后再接触插头。');
const retest = T('Refit the guards. Run a 12 s scan with the follower off. If the same group still drops out, send both reports to support.','装回护罩，保持从臂断电，扫描 12 秒。如果同一组仍然缺包，请把两次报告发给售后。');
const rerun = T('Repeat with the same port and a known-good matching spare. Change just one part at a time.','保持原接口不变，用已验证正常的同规格备件复测。每次只换一个部件。');

  const a=d.received, n=d.rounds, bad=ids.filter(i=>a[i]!==null && a[i]<n), core=bad.filter(i=>i<7);
  const fail=(code,title,text,steps,focus=null,from=null,tone='fail')=>({code,title,text,steps,focus,from,tone});
  if(d.category==='heat')return fail('YAM-07',T('Follower temperature alert','从臂温度报警'),T('Check the YAM load and the gripper separately. A hot motor can occur even when the leader is still.','分别检查 YAM 负载和夹爪状态。即使主臂静止，电机也可能持续发热。'),[isolate,T('Allow the follower to cool. Check for an obstruction or pressure at the mechanical stop.','等待从臂冷却。检查是否有异物阻挡，或机构是否持续顶住机械限位。'),T('Send the report to support. Do not reset a hardware zero or bypass temperature protection.','请将报告发给售后。不要重置硬件零点或绕过温度保护。')]);
  if(d.category==='grip')return fail('YAM-06',T('Check follower travel','检查从臂夹爪行程'),T('The controller flagged a gripper tracking error. ID 6 is the leader lever. The YAM gripper is motor 7 on a separate bus.','控制器检测到夹爪跟随异常。ID 6 是主臂手柄，YAM 夹爪是另一条总线上的 7 号电机。'),[isolate,T('Check unloaded travel and the actual finger position. Recheck the lever span using a leader scan.','核对空载行程和夹爪实际位置。重新扫描主臂，检查手柄的开合范围。'),T('Contact support for the follower endpoint check. Avoid repeated auto-calibration.','请售后核查从臂夹爪的开合端点，避免反复自动标定。')]);
  if(d.category==='can')return fail('YAM-01',T('Check the follower link','检查从臂连接'),T('The controller reported a follower or CAN fault. Leader wiring may be healthy.','控制器报出从臂或 CAN 故障。主臂线缆可能正常。'),[isolate,T('Verify the affected USB-CAN adapter, its serial number and the follower supply.','核对故障侧 USB-CAN 适配器及其序列号，检查从臂供电。'),T('Run inventory and check again. An interface marked UP does not prove motor feedback.','运行 python evt.py inventory 后复查。接口显示 UP 只能说明接口已启用，不能证明电机有反馈。')]);
  if(d.duplicates>0 || d.bad>0)return fail('BUS-02',T('Unreliable serial traffic','串口通信不稳定'),d.duplicates+T(' duplicate replies and ',' 条重复回复，')+d.bad+T(' invalid or unexpected frames. A second reader or duplicate node ID can mimic a cable fault.',' 帧无效或异常数据。其他程序同时读取串口或多个节点共用同一 ID，也会出现类似线缆故障的现象。'),[T('Stop other readers, including serial tools and browser tabs.','关闭其他正在读取串口的工具和浏览器标签页。'),isolate,T('Check the adapter, then repeat the scan. If parts were replaced, have support check their IDs.','检查适配器后重新扫描。如果换过部件，请售后核对新部件的 ID。')],null,null,'inter');
  const f=ids.find(i=>d.flags?.[i]?.length);
  if(f!==undefined)return fail('BUS-03',T('A servo reported a fault','舵机报出故障'),T('ID ','ID ')+f+T(' reported status ',' 返回状态码 ')+d.flags[f].join(', ')+T('. The value needs to be checked against this hardware revision.','。请按本机硬件版本核对状态码含义。'),[isolate,T('Check for a jammed joint or damaged cable. Do not command movement.','检查是否有关节卡滞或线缆破损。不要下发运动指令。'),T('Export the report with the serial number on your packing list.','导出报告，并附上装箱单上的序列号。')],f);
  if(!n || a.slice(0,7).some(v=>v===null))return fail('SYS-01',T('No completed readings','未取得完整读数'),T('The controller has no usable samples for this side.','控制器尚未取得这一侧的有效样本。'),[T('Check the terminal for the startup error.','在终端查看启动报错。'),T('Verify the selected side, USB port and CAN serial.','核对所选侧别、USB 接口和 CAN 适配器序列号。'),T('Stop teleoperation before running an independent scan.','先停止遥操，再单独扫描。')],null,null,'other');
  if(d.kind==='snapshot' && d.lastGroup){
    const group=d.lastGroup.filter(i=>i<7), i=group[0];
    if(i>0 && group.length>=2 && group.length===7-i && group.every((v,k)=>v===i+k&&core.includes(v)))
      return fail('LINK-0'+i,T('Last gap at ','上次缺包，先查 ')+cable(i),T('IDs ','ID ')+group.join(', ')+T(' were absent together in the last incomplete read. The counts below cover the full session. Confirm the cable route with an independent scan.',' 在最近一次缺包时同时没有回复。下方计数覆盖整次运行。请单独扫描，并对照实物走线确认。'),
      [isolate,T('Inspect both ends of the candidate lead and check slack. Check the separate hold board if ID 7 also dropped.','检查这段线两端的插头和活动余量。如果 ID 7 也缺包，再检查独立的悬停板。'),retest],i,i-1,'inter');
  }
  if(core.length && d.single && core.every(i=>d.single[i]===d.individualRounds)){
    return fail('BUS-04',T('Compare group timing','核对整组查询时序'),T('The affected servos replied to separate queries after missing a group request. A hard cable break is unconfirmed.','这些舵机在整组查询时缺包，随后逐个查询都有回复。尚不能确定线缆断路。'),[T('Close all other serial readers. Keep only the local console connected.','关闭其他串口读取程序，只保留本机诊断页面。'),isolate,T('Use the same USB port for a repeat scan. If symptoms vary with pose, inspect slack along the moving harness.','使用同一 USB 接口重新扫描。如果故障随姿态变化，检查活动线束是否绷紧。')],core[0],null,'inter');
  }
  if(core.length===7 && core.every(i=>a[i]===0))return fail('PWR-01',T('No joint replies','所有关节均无回复'),a[7]?T('Only the button replied. Check power and the first connection to the servo chain.','只有悬停按钮回复。检查主臂供电和舵机串接的第一段线。'):T('The USB adapter alone cannot confirm that the leader servos have power.','电脑识别到 USB 适配器，主臂舵机仍有可能没通电。'),[isolate,T('Verify the supplied leader adapter, the USB data lead and the first servo connector. Use the packing list to match supplies.','对照装箱单核对主臂电源适配器，检查 USB 数据线和首个舵机的插头。'),T('If the issue started after a button change, have support check the separate button branch before replacing servos.','若更换按钮后才出现问题，请先让售后核查独立的按钮支路，再决定是否更换舵机。')],0,-1);
  if(core.length){
    const i=core[0], suffix=core.length>=2 && core.length===7-i, intermittent=core.some(j=>a[j]>0);
    const failSingle=d.single?.some((x,j)=>x!==d.individualRounds && !core.includes(j));
    const consistent=!d.patterns || d.patterns.filter(p=>p.missing.some(x=>x<7)).every(p=>p.missing.filter(x=>x<7).join()===core.join());
    if(suffix && i>0 && consistent && !failSingle && d.kind!=='snapshot' && core.every(j=>a[j]===a[i]) && (!d.single || core.every(j=>d.single[j]<d.individualRounds))){
      return fail('LINK-0'+i,intermittent?T('Intermittent group loss','间歇性成组缺包'):T('Inspect the ','检查 ')+cable(i)+T(' lead',' 连接线'),
        T('IDs ','ID ')+core.join(', ')+T(' missed ',' 缺包 ')+(n-a[i])+T(' of ',' 次，共查询 ')+n+T(' group reads. ',' 次。')+(a[7]?T('The button has a separate branch. ','悬停按钮使用独立支路。'):'')+T('The first connection to check assumes standard routing.','建议优先检查的线段按标准走线推断。'),
        [isolate,T('Trace ','在实物上找到 ')+cable(i)+T(' on your unit. Check both ends and slack. If the route matches, try the supplied spare of the same length and pinout.',' 这段线，检查两端插头和活动余量。确认走线一致后，换用随附的同长度、同线序备线复测。'),retest],i,i-1,intermittent?'inter':'fail');
    }
    return fail('NODE-0'+i,core.length===1?T('Check ','检查 ')+labels[i]+T(' and its plugs',' 及其插头'):T('Mixed reply loss','多个节点不规则缺包'),T('IDs ','ID ')+core.join(', ')+T(' missed replies. This pattern does not isolate a single lead.',' 出现缺包。仅凭这组结果无法锁定某一条线。'),[isolate,T('Inspect the indicated module, its plugs and strain relief. Verify replacement IDs with support.','检查标出的模块、插头及线缆固定处。更换过部件时，请售后核对 ID。'),rerun],i,null,'inter');
  }
  const singles=d.single?.findIndex(x=>x<d.individualRounds)??-1;
  if(singles>=0)return fail('BUS-05',T('Individual read gap','逐个读取时缺包'),T('The group replies were present. The separate query missed at least one node.','整组查询都有回复，逐个查询时至少有一个节点缺包。'),[isolate,T('Check USB stability and verify that no other serial reader is active.','检查 USB 连接是否稳定，确认没有其他程序同时读取串口。'),rerun],singles,null,'inter');
  if(bad.includes(7))return fail('KEY-07',T('Check the hold button','检查悬停按钮'),T('The six joints and lever replied. ID 7 is a separate button board. Its absence alone does not locate a fault in the wrist.','六个关节和手柄都有回复。ID 7 是独立的悬停板，只有它缺包时，不能据此判断腕部故障。'),[isolate,T('If fitted, check the button plug and cable at the base. If intentionally absent, confirm the off profile during pairing.','已装按钮时，检查底座上的按钮插头和连接线。出厂未装按钮板的版本，确认配对时选择了 off。'),T('Retest the button before using hold. Never rely on an unverified hold to support an arm.','使用悬停前先复测按钮。验证通过前不要靠悬停支撑机械臂。')],7,-1,'inter');
  if(d.fault)return fail('SYS-02',T('Read the controller fault','查看控制器报错'),T('No leader cable fault is established by this snapshot.','当前快照不足以判断主臂线缆存在故障。'),[T('Support the arms. Check the terminal and physical power state.','托稳机械臂，查看终端报错并确认现场供电状态。'),T('Verify the paired devices and startup posture in the setup guide.','按指南核对配对设备和启动姿态。'),T('Keep the follower off until the fault is understood.','查明故障前，保持从臂断电。')],null,null,'inter');
  return fail('BUS-00',T('Leader replies complete','主臂回包完整'),T('All queried nodes responded in the sample window. Follower motion and physical hold require separate checks.','本次采样期间，所有查询的节点都有回复。从臂跟随和主臂悬停需要另行验证。'),[T('For intermittent faults, run the longer scan with the follower off.','遇到偶发故障时，保持从臂断电，选择较长的扫描时段。'),T('Check the handle span and button reading. A static reading alone does not confirm operation.','检查手柄开合范围和按钮读数。仅凭静置读数无法确认动作正常。'),T('Follow the setup guide to verify the assigned side, YAM and grip before use.','使用前按指南核对左右对应、YAM 从臂跟随和夹爪开合。')],null,null,'ok');
}

function readReport(src,side){
 const valid=ok=>{if(!ok)throw Error('Malformed report')};
 const number=v=>Number.isFinite(v), whole=v=>Number.isSafeInteger(v)&&v>=0;
 const list=(v,n,test)=>Array.isArray(v)&&v.length===n&&v.every(test);
 const r={kind:src.kind,side,rounds:src.rounds};
 valid(whole(r.rounds) && (r.kind==='snapshot'||r.rounds>0));
 valid(list(src.received,8,(x,i)=>(i===7&&x===null&&r.kind==='snapshot')||(whole(x)&&x<=r.rounds)));
 r.received=src.received;
 if(r.kind!=='snapshot'){
  valid(src.individualRounds===3 && list(src.single,7,v=>whole(v)&&v<=3));
  valid(whole(src.duplicates)&&whole(src.bad));
  Object.assign(r,{single:src.single,individualRounds:3,duplicates:src.duplicates,bad:src.bad});
 }
 if(r.kind==='scan')valid(Array.isArray(src.flags)&&Array.isArray(src.patterns));
 if(r.kind==='snapshot'){
  valid(['heat','grip','can',''].includes(src.category)&&typeof src.fault==='boolean');
  Object.assign(r,{category:src.category,fault:src.fault});
  if(/^[a-z_]{1,20}$/.test(src.controller))r.controller=String(src.controller);
  if(['locked','unlocked','off','unknown','missing'].includes(src.button))r.button=src.button;
  if(Array.isArray(src.lastGroup)&&src.lastGroup.length<=8&&src.lastGroup.every(v=>whole(v)&&v<=7))r.lastGroup=src.lastGroup;
 }
 for(const field of ['time','elapsed','complete'])if(number(src[field]))r[field]=src[field];
 for(const field of ['last','span','min_mv','command','followerPosition','followerTemperature']){
  if(src[field]==null)continue;
  valid(list(src[field],['command','followerPosition','followerTemperature'].includes(field)?7:8,v=>number(v)||v===null));
  r[field]=src[field];
 }
 if(src.flags){
  valid(list(src.flags,8,v=>Array.isArray(v)&&v.length<=256&&v.every(k=>whole(k)&&k<=255)));
  r.flags=src.flags;
 }
 if(src.patterns){
  valid(Array.isArray(src.patterns)&&src.patterns.length<=256);
  r.patterns=src.patterns.map(({times,missing})=>{
   valid(whole(times)&&times<=r.rounds&&Array.isArray(missing)&&missing.length<=8&&missing.every(k=>whole(k)&&k<8));
   return {times,missing};
  });
 }
 return r;
}
function tTip(node,value){
 node.title=value;node.setAttribute('aria-label',value);
}
function translate(){
 document.documentElement.lang=T('en','zh-CN');
 names=T(['Base','Shoulder','Elbow','Wrist pitch','Upright wrist','Handle-side wrist','Finger lever','Hold button'],['底座','肩部','肘部','腕部铰链','竖向腕部','手柄侧腕部','夹爪手柄','悬停按钮']);
 labels=['J1','J2','J3','J4','J5','J6',T('Grip','手柄'),T('Hold','悬停')];
 all('[data-t]').forEach(n=>n.textContent=T(...n.dataset.t.split('|')));
 all('[data-tip]').forEach(n=>tTip(n,T(...n.dataset.tip.split('|'))));
 all('#langs button').forEach(b=>b.setAttribute('aria-pressed',b.id===lang));
 all('#viewer button').forEach((b,i)=>{b.textContent=labels[i].toUpperCase();tTip(b,names[i]+' · ID '+i)});
 $('wire').replaceChildren();options($('wire'),'',T('Trace a cable','查看线束'));
 for(const i of ids)options($('wire'),String(i),cable(i));
 const opened=all('#manual details[open]').map(n=>n.id);
 $('manual').innerHTML=window.ET_GUIDES[lang];
 for(const id of opened)if($(id))$(id).open=true;
 const key=$('case').value||'wrist';
 $('case').replaceChildren();
 for(const [k,v] of Object.entries(cases))options($('case'),k,T(v[0],v[1]));
 if(key!=='current')$('case').value=key;
 if(report)render(report,currentSource,true);else showSample();
 if(page==='overview'&&!closeUp)pick(selected,selectedFrom);
 if(noticeContent)notice(noticeContent);
 drawYam();
 window.stationUI?.refreshText();
}
for(const l of ['en','zh'])$(l).onclick=()=>{
 lang=l;try{localStorage.setItem('et102m-language',l)}catch{}
 translate();
};
function toggled(id,value){$(id).setAttribute('aria-pressed',String(value))}
function spin(on){if(on&&closeUp)pick(null);arm?.orbit(on);toggled('orbit',on)}
function fullscreen(on){
 document.body.classList.toggle('focus-view',on);
 $('expand').querySelector('use').setAttribute('href',on?'#small':'#expandIcon');
 $('expand').dataset.tip=on?'Exit focus mode|退出沉浸视图':'Focus view|沉浸视图';
 tTip($('expand'),T(...$('expand').dataset.tip.split('|')));
}
function route(){
 const dest=location.hash.slice(1),section=['install','test','pair','daily','privacy','faults'].includes(dest)?dest:null;
 const daily=dest==='teleop'&&$('teleopTab')&&local;
 const next=section?'guide':daily?'yam':['guide','diagnostics','yam'].includes(dest)?dest:'overview';
 if($('modal').open)$('modal').close();
 fullscreen(false);spin(false);
 all('.page').forEach(n=>n.hidden=n.id!==next);
 all('nav a').forEach(a=>(a.hash==='#'+next||next==='yam'&&a.hash==='#teleop')?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
 document.body.dataset.page=next;
 page=next;
 if(page==='overview'||page==='diagnostics'){
  $(page==='overview'?'homeModel':'diagModel').append($('stage'));
  arm?.labels(true);arm?.reset();
  if(page==='overview'){
   if(currentSource==='snapshot'&&issue.tone!=='ok')pick(issue.focus,issue.from);else pick(null)
  }else pick(issue.focus,issue.from);
 }
 if(page==='yam')loadPlan();
 window.stationUI?.route();
 if(section){$(section).open=true;$(section).scrollIntoView({block:'start'})}
 else window.scrollTo(0,0);
}
function pick(i,from=null){
 if(closeUp){arm?.reset();closeUp='';toggled('logoView',false);toggled('servoView',false)}
 selected=i;selectedFrom=from;
 $('wire').value=from===null?'':String(i);
 arm?.select(i,from===null?undefined:from);
 $('picked').hidden=i==null;
 put('part',i==null?'':from!==null?cable(i):names[i]+' · ID '+i);
 all('[data-node]').forEach(n=>n.classList.toggle(n.tagName==='TR'?'focus':'active',Number(n.dataset.node)===i));
}
for(const type of ['servo','logo'])$(type+'View').onclick=()=>{
 const on=closeUp!==type;
 spin(false);pick(null);arm?.reset();
 if(on){closeUp=type;toggled(type+'View',true);arm?.detail(type)}
 else if(page==='diagnostics')pick(issue.focus,issue.from);
};
$('wire').onchange=()=>{
 const value=$('wire').value;
 if(!value){pick(null);return}
 const i=Number(value);arm?.reset();pick(i,i===0||i===7?-1:i-1);
};
$('orbit').onclick=()=>spin($('orbit').getAttribute('aria-pressed')!=='true');
$('viewer').addEventListener('pointerdown',()=>spin(false),true);
$('expand').onclick=()=>fullscreen(!document.body.classList.contains('focus-view'));
document.addEventListener('keydown',e=>{if(e.key==='Escape')fullscreen(false)});
$('in').onclick=()=>arm?.zoom(1.13);$('out').onclick=()=>arm?.zoom(1/1.13);
$('reset').onclick=()=>{spin(false);arm?.reset();if(page==='diagnostics')pick(issue.focus,issue.from);else pick(null)};
$('deselect').onclick=()=>pick(null);
$('locate').onclick=()=>{arm?.reset();pick(issue.focus,issue.from);$('viewer').scrollIntoView({block:'center'})};
function notice(content=null){
 noticeContent=content;
 const msg=typeof content==='function'?content():content;
 $('notice').hidden=!msg;put('notice',msg||'');
}
function render(d,source='example',translating=false){
 if(!d||!Array.isArray(d.received)||d.received.length!==8||!Number.isInteger(d.rounds)||d.rounds<0||d.received.some(x=>x!==null&&(!Number.isInteger(x)||x<0||x>d.rounds)))throw Error(T('Invalid readings','读数格式异常'));
 const result=assess(d),keep=translating||(source==='snapshot'&&currentSource===source&&issue?.code===result.code&&d.side===report?.side);
 if(!translating&&source!=='snapshot')stopWatch();
 report=d;issue=result;currentSource=source;
 put('mode',({example:T('Example','示例'),snapshot:T('Snapshot','快照'),scan:T('USB scan','USB 扫描'),saved:T('Replay','报告回放'),savedExample:T('Example replay','示例回放')})[source]);
 if(d.side)$('side').value=d.side;
 $('case').querySelector('option[value="current"]')?.remove();
 if(source!=='example'){
  options($('case'),'current',source==='snapshot'?T('Controller snapshot','控制器快照'):source==='scan'?T('USB results','USB 结果'):T('Saved report','已保存报告'));
  $('case').value='current'
 }
 put('level',({inter:T('Check','待检查'),fail:T('Inspect','请排查'),ok:T('Complete','完整'),other:T('Unknown','待确认')})[issue.tone]);
 $('level').className=issue.tone;
 put('code',issue.code);put('finding',issue.title);put('summary',issue.text);
 put('location',issue.focus===null?'':issue.from===null?names[issue.focus]:cable(issue.focus));
 $('locate').hidden=issue.focus===null;
 $('steps').replaceChildren(...issue.steps.map(t=>el('li',t)));
 put('rounds',T(d.rounds+' group reads',d.rounds+' 次同步查询')+(d.individualRounds?T(' + '+d.individualRounds+' per servo',' + 每台单查 '+d.individualRounds+' 次'):''));
 put('details',d.kind==='example'?T('Illustrative data','模拟数据'):(d.time?new Date(d.time*1000).toLocaleString(lang):'')+' · '+sideName(d.side||side()));
 const table=el('table',''),row=table.insertRow();
 for(const title of T(['Component','ID','Group replies','Single reads','Last angle','Angle span','Min voltage'],['部位','ID','同步回包','单独回包','最近角度','角度跨度','最低电压']))row.append(el('th',title));
 $('chain').replaceChildren();
 ids.forEach(i=>{
  const v=d.received[i],state=!d.rounds||v===null?'other':v===d.rounds?'ok':v?'inter':'fail';
  const b=el('button',labels[i]);b.className='node '+state;b.dataset.node=i;b.title=names[i];
  b.append(el('small',state==='other'?'—':v+'/'+d.rounds));
  b.onclick=()=>pick(i,i===issue.focus?issue.from:null);$('chain').append(b);
  const tr=table.insertRow(),bt=el('button',names[i]);tr.dataset.node=i;
  bt.onclick=()=>{b.click();$('viewer').scrollIntoView({block:'center'})};tr.insertCell().append(bt);
  for(const val of [i,state==='other'?'—':v+' / '+d.rounds,d.single?.[i]==null?'—':d.single[i]+' / '+d.individualRounds,
   d.last?.[i]==null?'—':d.last[i]+'°',d.span?.[i]==null?'—':d.span[i]+'°',d.min_mv?.[i]==null?'—':(d.min_mv[i]/1000).toFixed(2)+' V'])tr.insertCell().textContent=val;
 });
 $('readings').replaceChildren(table);
 const alert=source==='snapshot'&&issue.tone!=='ok';
 $('alert').hidden=!alert;put('alert',alert?issue.code+' · '+T('Review snapshot','查看快照')+' ↗':'');
 if(page==='diagnostics'||(alert&&page==='overview')){
  if(keep){if(!closeUp)pick(selected,selectedFrom)}else pick(issue.focus,issue.from);
 }else if(page==='overview'&&!translating)pick(null);
}
function showSample(){
 const key=$('case').value;if(key==='current')return;
 notice();render(sample(key));
}
$('case').onchange=showSample;
$('side').onchange=()=>{
 if(currentSource==='example')return showSample();
 const refresh=currentSource==='snapshot',watched=$('watch').checked;
 $('case').value='wrist';showSample();
 if(refresh){$('watch').checked=watched;refreshStatus()}
 else notice(()=>T('Example view. Scan the newly selected side to see its readings.','当前为示例。请扫描刚选中的一侧以查看实际读数。'));
};
$('exportBtn').onclick=()=>{
 const data={format:'ET-102M/1',side:side(),result:issue.code,readings:readReport(report,side())};
 const link=el('a','');link.download='ET-102M-'+report.kind+'-'+side()+'-'+Date.now()+'.json';
 link.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);
};
$('importBtn').onclick=()=>$('file').click();
$('file').onchange=async()=>{
 try{
  const f=$('file').files[0];if(!f)return;
  if(f.size>65536)throw Error();
  const d=JSON.parse(await f.text()),r=d.readings;
  if(d.format!=='ET-102M/1'||!['left','right'].includes(d.side)||!['example','scan','snapshot'].includes(r.kind))throw Error();
  render(readReport(r,d.side),r.kind==='example'?'savedExample':'saved');
  notice(()=>T('Saved report · offline replay. No USB connection was opened.','离线回放已保存的报告，未连接 USB。'));
 }catch{notice(()=>T('This file is not a valid ET-102M report. The previous view is unchanged.','报告格式无效，仍在显示之前的结果。'))}
 finally{$('file').value=''}
};
function requestLimit(){return typeof AbortSignal!=='undefined'&&AbortSignal.timeout?AbortSignal.timeout(4500):undefined}
async function readStatus(){
 if(!local)throw Error(T('Run bash support.sh on the workstation to read the controller.','请在工作站启动 bash support.sh 后打开本机网页。'));
 const r=await fetch('/api/status',{cache:'no-store',signal:requestLimit()});if(!r.ok)throw Error(T('Local service unavailable.','本机服务不可用。'));
 const d=await r.json();token=d.token;return d;
}
function stopWatch(){watchSeq++;clearTimeout(timer);$('watch').checked=false}
$('watch').onchange=()=>{if($('watch').checked)refreshStatus();else stopWatch()};
$('runtimeBtn').onclick=refreshStatus;
function snapshotText(r){
 const age=Date.now()/1000-r.time;
 let text=(age>3||age<0?T('Historical snapshot','历史快照'):T('Snapshot','快照'))+' · '+new Date(r.time*1000).toLocaleString(lang)+' · '+sideName(r.side)+' · '+T(r.controller,({error:'故障',stopped:'停机',gap:'中断',running:'运行中',starting:'启动中',paused:'已暂停',reading:'读取中',complete:'已完成',preflight:'预检'})[r.controller]||r.controller);
 if($('watch').checked)text+=T(' · refreshing every 1 s',' · 每秒更新');
 if(r.button)text+=T(' · hold ',' · 悬停')+T(r.button,({unknown:'未知',off:'未安装',unlocked:'已解除',locked:'已锁定',missing:'无回包'})[r.button]||'未知');
 if(r.followerPosition)text+='\n'+T('YAM grip target ','YAM 夹爪目标 ')+(r.command?.[6]?.toFixed(3)??'—')+T(' · feedback ',' · 反馈 ')+(r.followerPosition[6]?.toFixed(3)??'—');
 if(r.followerTemperature?.length)text+=T(' · peak temperature ',' · 最高温度 ')+Math.max(...r.followerTemperature)+' °C';
 return text+(sessionError?'\n'+sessionError:'');
}
function applySnapshot(d,chosen){
  const s=d.sides[chosen];if(!s)throw Error(T('No snapshot for this side.','快照中没有这一侧的记录。'));
  const category=/thermal|heat|temperature|hot/i.test(s.error)?'heat':/gripper/i.test(s.error)?'grip':/CAN\b|follower thread|YAM|motor\b/i.test(s.error)?'can':'';
  const n=s.samples;
  if(n&&(!s.missing_counts||typeof s.missing_counts!=='object'))throw Error(T('Incomplete controller sample.','控制器数据不完整。'));
  const r=readReport({kind:'snapshot',rounds:n,received:ids.map(i=>i===7&&s.button==='off'?null:n-(s.missing_counts?.[i]||0)),last:ids.map(i=>s.angles_deg?.[i]??null),time:d.timestamp,lastGroup:s.last_missing_group,category,fault:!!s.error||['error','paused','gap'].includes(d.state)||['error','paused','gap'].includes(s.state),controller:d.state,button:s.button,followerPosition:s.yam?.position,followerTemperature:s.yam?.temperature_c,command:s.command},chosen);
  sessionError=s.error;render(r,'snapshot');notice(()=>snapshotText(r));
}
async function refreshStatus(){
 clearTimeout(timer);const generation=++watchSeq;
 try{
  const chosen=side(),d=(await readStatus()).runtime;
  if(chosen!==side()||watchSeq!==generation)return;
  if(!d||d.mode==='demo')throw Error(T('No hardware snapshot yet. Run the read-only check first.','暂无实机快照，请先运行只读检查。'));
  applySnapshot(d,chosen);
 }catch(e){if(watchSeq===generation){
  stopWatch();
  const cause=e.message;
  notice(()=>local?cause+T(' Displaying earlier results.',' 仍显示之前的结果。'):T('Offline preview. Start bash support.sh on the workstation to read the controller.','离线预览。请在工作站启动 bash support.sh 后打开本机网页读取控制器。'))
 }}
 finally{if(watchSeq===generation&&$('watch').checked)timer=setTimeout(refreshStatus,1000)}
}
function toggleReady(){$('start').disabled=!$('safe').checked||!$('port').value}
async function list(){
 $('safe').checked=false;$('port').replaceChildren();toggleReady();$('offline').hidden=$('online').hidden=true;
 try{
  const d=await readStatus();if(d.inspection){$('offline').hidden=false;return}$('online').hidden=false;
  options($('port'),'',d.ports.length?T('Select a USB path','选择 USB 路径'):T('No supported USB path','找不到支持的 USB 设备'));
  for(const p of d.ports)options($('port'),p.id,p.tty+' · '+p.path.split('/').pop());
  put('can','SocketCAN · '+(d.can.map(c=>c.name+' '+(c.up?'UP':'DOWN')).join(' / ')||T('no adapter seen','未检测到转接器'))+T(' · link state only',' · 仅接口状态'));
  put('scanError',d.ports.length?'':T('Check the USB data cable and run inventory.','请检查 USB 数据线并运行 inventory。'));
 }catch{$('offline').hidden=false}
}
$('scanBtn').onclick=()=>{stopWatch();put('which',T('I checked this is my '+side()+' leader. Motion and recording have stopped.','确认所选接口属于'+sideName(side())+'主臂，遥操和录制已停止。'));$('modal').showModal();list()};
$('close').onclick=()=>$('modal').close();
$('refresh').onclick=list;$('port').onchange=()=>{$('safe').checked=false;toggleReady()};$('safe').onchange=toggleReady;
function serviceError(msg){
 if(!msg)return T('Session expired. Refresh ports.','会话已过期，请刷新端口。');
 if(lang==='en')return msg;
 for(const [match,zh] of [[/in use|port busy|ownership/,'串口被占用或状态不明。请退出其它串口程序或改用控制器快照。'],[/permission/i,'请检查串口权限与 dialout 用户组。'],[/psmisc/,'请先安装 psmisc。'],[/pyserial/,'请在运行环境安装 pyserial 3.5 后重启本地服务。'],[/changed|lost/,'USB 连接已改变或断开，检查线缆并刷新端口。'],[/traffic/,'串口流量异常，请退出其它读取工具。']])if(match.test(msg))return zh;
 return '读取失败，请检查转接板、USB 和本地服务。';
}
$('start').onclick=async()=>{
 const controls=['start','close','refresh','safe','port','duration'];controls.forEach(id=>$(id).disabled=true);
 const seconds=Number($('duration').value);
 $('modal').oncancel=e=>e.preventDefault();put('scanError',T('Scanning… Keep YAM off.','正在扫描，请保持 YAM 断电。'));
 try{
  const resp=await fetch('/api/scan',{method:'POST',headers:{'Content-Type':'application/json','X-ET-Session':token},body:JSON.stringify({seconds,port:$('port').value,confirmed:$('safe').checked})});
  const raw=await resp.json();if(!resp.ok)throw Error(serviceError(raw.error));
  const d=readReport(raw,side()),before=lastScan?.id===$('port').value&&lastScan?.side===side()?lastScan.code:null;
  render(d,'scan');lastScan={code:issue.code,id:$('port').value,side:side()};
  notice(()=>T('USB scan','USB 扫描')+' · '+d.elapsed+' s · '+sideName(d.side)+(before?' · '+before+' → '+issue.code:'')+T(' · No YAM commands sent.',' · 未发送 YAM 控制指令。'));$('modal').close();
 }catch(e){put('scanError',e.message+T(' Previous results are unchanged.',' 仍显示前次结果。'))}
 finally{controls.forEach(id=>$(id).disabled=false);$('modal').oncancel=null;$('safe').checked=false;toggleReady()}
};
function problemText(problem){
 if(lang==='en')return problem;
 const zh=[
 [/Both sides use/,'两侧共用了设备，请检查配对。'],[/No paired arms/,'尚未配对，请先完成配对和试动。'],[/Multiple CAN/,'存在多个 CAN 适配器，请核对并明确指定侧别。'],
 [/No pairing/,'没有保存配对。'],[/side binding/,'缺少侧别信息或左右冲突，需重新配对并试动。'],
 [/USB path is absent/,'主臂不在记录的 USB 接口上。'],[/lock board/,'悬停模块设置有误，请重新配对。'],[/USB-CAN adapter is missing/,'未找到已配对的 USB-CAN。'],
 [/ambiguous/,'USB-CAN 序列号不唯一。'],[/canN/,'需要标准 canN 接口。'],[/no accepted trial/,'这组配对还没有通过试动。'],[/Calibration/,'标定数据不完整，请重新配对并试动。'],
 [/inventory/,'设备清单不可用。'],[/Invalid pairing/,'配对记录无效，请重新配对。']];
 return zh.find(([reg])=>reg.test(problem))?.[1]||'请在终端核对配对记录。';
}
function drawYam(){
 const mock=!local,pairs=$('pairs');pairs.replaceChildren();
 put('yamMode',mock?T('Offline preview','离线预览'):plan?T('Local console','本机控制台'):T('Unavailable','暂无数据'));
 $('reloadY').hidden=mock;
 for(const key of ['left','right']){
  const s=plan?.sides?.[key],area=el('div',''),line=el('div','');
  area.className='pair';line.className='between';
  const state=mock?T('Example','示例'):!s?'—':!s.paired?T('Unpaired','未配对'):s.issues.length?T('Check','待检查'):T('Matched','已匹配');
  const label=el('span',state);label.className=mock||!s||!s.paired?'other':s.issues.length?'inter':'ok';
  line.append(el('strong',sideName(key)+T(' arm','臂')),label);area.append(line);
  if(mock||s?.paired){
   const leader=mock||s?.leader_present?'ET-102M':T('Missing USB','主臂未连接');
   const channel=mock?(key==='left'?'can0':'can1'):s?.channel||'—';
   area.append(el('small',leader+'   →   YAM  /  '+channel))
  }
  if(s?.paired)for(const reason of s.issues)area.append(el('p',problemText(reason)));
  pairs.append(area);
 }
 const note=mock?T('Preview only. The local service reads saved pairings, CAN assignments and handle calibration.','这是离线示例。本机服务会读取已保存的左右配对、CAN 通道和手柄标定。'):
 !plan?T('Check that the local service is running.','请检查本地服务是否运行。'):
 plan.ready?(plan.selected.length===2?T('Both sides matched.','双臂配对已匹配。'):T('One side matched.','单臂配对已匹配。'))+T(' Verify physical sides and startup checks at the workstation.',' 仍需在工作站核实实体左右和启动条件。'):
 (plan.issues.filter(t=>!/^(Left|Right) —/.test(t)).map(problemText).join(' ')||T('Resolve pairing issues before starting.','请先排除配对问题。'));
 put('ymsg',note);drawGrip();window.stationUI?.refreshLinks();
}
function drawGrip(){
 const source=plan?.sides?.[$('ysel').value];
 const a=!local?($('ysel').value==='left'?[4,6,28,54]:[62,59.6,30,2]):source?.grip_deg;
 const v=!local?[0,0,.70,1]:source?.grip_target;
 const enabled=a?.length===4&&v?.length===4;
 $('grip').disabled=!enabled;
 $('curve').style.visibility=enabled?'visible':'hidden';
 if(!enabled){
  put('yr','—');put('yp','—');put('ymap',T('Pair this arm to see its measured handle curve.','配对这一侧后可查看实际标定曲线。'));return;
 }
 const ratio=Number($('grip').value)/1000,delta=a[3]-a[0],u=a.map(j=>(j-a[0])/delta);
 let k=1;while(k<3&&ratio>u[k])k++;
 const y=v[k-1]+(v[k]-v[k-1])*(ratio-u[k-1])/(u[k]-u[k-1]);
 const X=x=>14+x*412,Y=y=>152-y*140;
 $('shape').setAttribute('d',u.map((n,i)=>(i===0?'M':'L')+X(n)+' '+Y(v[i])).join(' '));
 $('needle').setAttribute('d','M14 '+Y(y)+'H'+X(ratio)+'V152');
 $('dot').setAttribute('cx',X(ratio));$('dot').setAttribute('cy',Y(y));
 put('yr',(a[0]+ratio*delta).toFixed(1)+'°');put('yp',(100*y).toFixed(1)+'%');
 put('ymap',local?T('Comfort point ','舒适点 ')+a[2].toFixed(1)+'° = '+Math.round(100*v[2])+'% · '+T('Target preview only. Dragging does not move YAM. Live feedback is shown during the trial.','目标开度预览，拖动不会驱动 YAM。实际反馈见试动页面。'):T('Example target curve only. The slider does not move YAM.','示例曲线 · 仅预览目标开度，拖动不会驱动 YAM。'));
}
async function loadPlan(){
 if(!local){drawYam();return}
 const tick=++yRequest;
 try{
  const res=await fetch('/api/adapt',{cache:'no-store',signal:requestLimit()});
  if(!res.ok)throw Error();
  const data=await res.json();if(tick!==yRequest)return;
  if(data.schema!==1||!data.sides||!data.selected)throw Error();
  plan=data;
  if(plan.selected.length===1)$('ysel').value=plan.selected[0];
 }catch{if(tick!==yRequest)return;plan=null}
 drawYam();
}
$('grip').oninput=drawGrip;
$('ysel').onchange=drawGrip;
$('reloadY').onclick=()=>{loadPlan();window.stationUI?.reload()};
window.addEventListener('hashchange',route);
try{arm=window.mountArm($('viewer'),(i,from)=>{spin(false);pick(i,Number.isInteger(from)?from:page==='diagnostics'&&i===issue?.focus?issue.from:null)});arm.labels(true)}
catch{$('viewer').textContent=T('3D unavailable','无法加载三维模型')}
translate();route();
