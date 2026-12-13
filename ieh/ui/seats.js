/* IEH read-only seat view. No dependencies, persistence, external URLs or transcript discovery. */
(() => {
  "use strict";
  const COUNT = 6, LIVE = new Set(["working","waiting","paused"]);
  const LABEL = {working:["工作中","good"],waiting:["等待中","warn"],paused:["已暂停","warn"],completed:["已完成","plain"],idle:["空闲","plain"],failed:["失败","bad"],stopped:["已停止","plain"],unknown:["状态未知","plain"]};
  const isObj = x => x !== null && typeof x === "object" && !Array.isArray(x);
  const owns = (o, k) => Object.prototype.hasOwnProperty.call(o,k);
  const safeId = x => typeof x === "string" && /^[\x21-\x7e]{1,256}$/.test(x) ? x : null;
  const timeValue = x => typeof x === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(x) && Number.isFinite(Date.parse(x)) ? x : null;
  function record(x) {
    return isObj(x) && safeId(x.id) && timeValue(x.at) && typeof x.text==="string" && x.text.trim() && x.text.length<=32768
      ? {id:x.id,at:x.at,text:x.text} : null;
  }
  const empty = id => ({id,source:"unavailable",state:"unknown",observed_at:null,expires_at:null,latest:null,turns:[],goal:null,turn:null,models:null,timer:null,truncated:false,external:null,checkpoint:null});
  const prettyModel = {"gpt-6.3-astra":"6.3 Astra","gpt-6.2-astra":"6.2 Astra","gpt-6.2-sol":"6.2 Sol","gpt-6.1-terra":"6.1 Terra","gpt-6.1-sol":"6.1 Sol","gpt-6-astra":"6 Astra","gpt-6-sol":"6 Sol","gpt-6-luna":"6 Luna","gpt-5.5":"GPT-5.5","gpt-5.6-luna":"5.6 Luna","local-fixture-a":"匿名本机 A","local-fixture-b":"匿名本机 B"};
  const effortNames=new Set(["none","minimal","low","medium","high","xhigh","max","ultra","persistent"]);
  const params=x=>{
    if(!isObj(x))return null;
    const model=typeof x.model==="string"&&owns(prettyModel,x.model)?prettyModel[x.model]:null;
    const effort=effortNames.has(x.effort)?x.effort:null;
    return model||effort?{model,effort}:null;
  };
  function formatParams(v){
    if(!v)return "";
    return v.model?(v.model+(v.effort?" · "+v.effort:"")):(v.effort?"档位 "+v.effort:"");
  }
  function modelLabels(p){
    const launch=p.launch;
    // Launch is witnessed startup, not the configured default or a current turn.
    // Suppress a matching subset only against a confirmed launch, never mere config.
    const repeats=v=>v && launch && (!v.model || v.model===launch.model) && (!v.effort || v.effort===launch.effort);
    const label=(prefix,v)=>{const text=formatParams(v);return text?prefix+text:"";};
    const configured=repeats(p.configured)?"":label("配置：",p.configured);
    const launched=label("启动：",launch);
    const observed=repeats(p.observed)?"":label("本轮报告：",p.observed);
    return {detail:[configured,launched,observed].filter(Boolean).join("　｜　"),seat:observed||launched||configured};
  }
  function paramsAt(s,connection,now){
    const blank={configured:null,launch:null,observed:null};
    if(!s.models || connection!=="live" || s.source!=="registered")return blank;
    const a=s.models.observed,seen=Date.parse(a?.at),exp=Date.parse(a?.expires_at);
    return {configured:s.models.configured,launch:s.models.launch,observed:a && isWorking(s,connection,now) && Number.isFinite(seen) && Number.isFinite(exp) && seen<=now && now<exp?a:null};
  }
  const modeNames = {
    goal:{saved:"仅保存，未接运行",active:"已启用",paused:"已暂停",accepted:"已验收",cancelled:"已取消"},
    plan:{awaiting_visible_card:"待在原会话展示",awaiting_owner_choice:"等你在原会话确认",
      approved_waiting_original_worker:"已批准，等原工位领取",expired:"已过期",withdrawn:"已撤回",
      reconcile_only:"待对账",completed:"已完成",failed:"未通过"},
    training:{off:"未启用",enabled:"已启用",selected:"已选来源",evaluating:"最后记录：评测",
      pending_review:"候选待复核",rejected:"已拒绝",reconcile_required:"待对账",
      catalog_attached:"隔离库已连接",new_pin_queued:"新来源已排队",effect_pending:"结果待对账",
      duplicate_behavior:"重复结果，未新增建议",verified_reference_only:"仅复验通过，未应用",
      advisory_verified_in_isolation:"隔离建议已复验",
      waiting_no_new_source:"等待新来源",source_rejected:"已拒绝该来源",paused:"已暂停",
      stopped:"已停止",stopped_on_failure:"失败后已停止"}
  };
  const notes = new Set(["待确认","状态源未连接","外置开工回执","本轮失败","本席本轮验收通过","本轮未达标",
    "本轮已结算","已领取，等待开工回执","有任务待领取","等待原操作对账"]);
  const terminalNames = {met:"最后一次已验收",unmet:"最后一次未达标",failed:"最后一次失败",settled:"最后一次已结算"};
  function historicalReceipt(t) {
    if (!isObj(t) || t.source!=="external_pull" ||
        !["SUCCEEDED","RETRYABLE_FAILED","FAILED"].includes(t.kind) ||
        typeof t.round!=="string" || !/^[1-9][0-9]{0,18}$/.test(t.round) ||
        !Number.isSafeInteger(t.at_ms) || t.at_ms<=0 || t.at_ms>253402300799000 ||
        !owns(terminalNames,t.outcome) || (t.outcome==="met" && t.kind!=="SUCCEEDED")) return null;
    return {label:terminalNames[t.outcome],round:t.round,at:t.at_ms};
  }
  // Explicit local checkpoint vocabulary. A turn, chat message or signed-in
  // browser never upgrades a seat to working or starts a wall clock.
  const checkpointLabels={
    source_unavailable:["来源未接","plain","未接入"],unconfirmed:["状态未知","plain","待确认"],
    parent:["父级协调","plain","父级"],waiting_grant:["工位未授权","plain","未授权"],
    waiting_offer:["待派工","warn","待派工"],queued:["待领取","warn","待领取"],
    claimed:["等开工回执","warn","待开工"],reconciling:["阻塞待对账","bad","待对账"],
    working:["工作中","good","工作中"],stale_receipt:["状态未知 · 回执已过期","warn","已过期"],
    completed:["本轮通过","plain","本轮通过"],unmet:["本轮未通过","warn","未通过"],
    failed:["本轮失败","bad","本轮失败"],settled:["本轮已结算","plain","已结算"],
    terminal_history:["仅历史结算","plain","历史"],
    waiting_successor:["待续派","warn","待续派"],candidate:["待父级核准","warn","待核准"],
    waiting_approval:["计划标记：等批准","warn","等批准"],waiting_material:["计划标记：等材料","warn","等材料"],
    waiting_host:["计划标记：等平台","warn","等平台"],paused:["目标已暂停","warn","已暂停"],
    closed:["目标已结束","plain","已结束"]};
  const clockNames={working:"开工已过",queued:"入队已过",claimed:"领取已过"};
  const stamp=(x)=>Number.isSafeInteger(x)&&x>0&&x<=253402300799000;
  const roundRef=x=>typeof x==="string"&&/^[1-9][0-9]{0,18}$/.test(x)&&
     (x.length<19||x<="9223372036854775807");
  const unchecked=(phase="unconfirmed")=>({phase,since:null,until:null,round:null});
  function normalizeCheckpoint(row,workspace) {
    if (!workspace?.seatCheckpoints) return null;
    if (row.source!=="registered") return unchecked("source_unavailable");
    const c=row.external?.checkpoint;
    if (!isObj(c) || Object.keys(c).length!==4 || typeof c.phase!=="string" || !owns(checkpointLabels,c.phase)
        || c.round!==null&&!roundRef(c.round)) return unchecked();
    if (c.phase==="source_unavailable"||c.phase==="unconfirmed")
      return c.since_ms===null&&c.valid_until_ms===null&&c.round===null?unchecked(c.phase):unchecked();
    if (!stamp(c.valid_until_ms)||c.valid_until_ms<=workspace.observed||c.valid_until_ms>workspace.observed+5000)
      return unchecked();
    if (owns(clockNames,c.phase)){
      if (!stamp(c.since_ms) || c.since_ms>workspace.observed || c.round===null) return unchecked();
      if (c.phase==="working"){
        const receipt=row.external?.receipt;
        if (row.state!=="working" || !isObj(receipt) || receipt.source!=="external_pull" ||
            !["STARTED","PROGRESS"].includes(receipt.kind)||receipt.round!==c.round||
            !stamp(receipt.at_ms)||receipt.at_ms>workspace.observed||receipt.at_ms<c.since_ms||
            (receipt.kind==="STARTED"&&receipt.at_ms!==c.since_ms)||
            Date.parse(row.observed_at)!==receipt.at_ms||Date.parse(row.expires_at)!==c.valid_until_ms)
          return unchecked();
      } else if (row.state!=="waiting" || row.external?.receipt!==null ||
                 !Number.isFinite(Date.parse(row.expires_at)) || c.valid_until_ms>Date.parse(row.expires_at)){
        return unchecked();
      }
    } else if(c.since_ms!==null) return unchecked();
    return {phase:c.phase,since:c.since_ms,until:c.valid_until_ms,round:c.round};
  }
  function checkpointAt(seat,connection,now) {
    if (!seat.checkpoint || connection!=="live") return null;
    const c=seat.checkpoint;
    if (c.until!==null && c.until<=now) return unchecked(c.phase==="working"?"stale_receipt":"unconfirmed");
    if (c.since!==null && c.since>now) return unchecked();
    return c;
  }
  function isWorking(s,connection,now) {
    const c=checkpointAt(s,connection,now);
    return c?c.phase==="working":stateAt(s,connection,now)==="working";
  }
  function seatClock(s,connection,now,feature) {
    const c=checkpointAt(s,connection,now);
    if (c && c.since!==null && owns(clockNames,c.phase)) return {caption:clockNames[c.phase],elapsed:now-c.since,since:c.since};
    if (feature) return {caption:"工位时间",elapsed:null,since:null};
    return {caption:"工作时间",elapsed:duration(s,connection,now),since:null};
  }
  const reviewLabels = {unconnected:"源未接，无法确认",unverified:"回执待核验",
    sample_more:"待补证",rework_affected:"发现缺陷，局部返工",parent_reconcile:"待对账（原操作）",
    reconcile_submission:"待对账（提交）",await_parent_acceptance:"待父6整体验收",complete:"终验通过（父6有效回执）"};
  function normalizeReview(r){
    if (!isObj(r) || r.schema!=="ieh.frontend.workflow-review/v1" || Object.keys(r).length!==5 ||
        typeof r.state!=="string" || !owns(reviewLabels,r.state) ||
        r.terminal_receipt_observed!==(r.state==="complete")) return null;
    const ok=(n,expected)=>expected?Number.isSafeInteger(n)&&n>=1&&n<=64:n===null;
    if (!ok(r.missing_count,r.state==="sample_more") || !ok(r.affected_count,r.state==="rework_affected")) return null;
    return {state:r.state,count:r.missing_count??r.affected_count};
  }
  const trainingRunners = new Set(["present","recovery_pending","disconnected"]);
  const planReceipts = new Set(["claim","start","terminal","historical_terminal"]);
  const continuityLabels = {fault_unstarted_work:"有可做任务却未开工：续做故障",running:"有工位开工已核实",
    awaiting_reconciliation:"等原操作对账，非运行",stale_receipt:"回执已过期，运行待确认",
    waiting_approval:"续做计划标记：等批准",waiting_material:"续做计划标记：等材料",
    waiting_host:"续做计划标记：等平台",ready:"有后续候选，待父级核准",
    no_approved_successor:"未有获准的下一轮",waiting_grant:"等待工位授权",unconfirmed:"续做待确认"};
  const inModes = (group, name) => typeof name==="string" && owns(modeNames[group],name);
  function normalizeWorkspace(w) {
    if (!isObj(w) || w.schema!=="ieh.frontend.modes/v1" || !isObj(w.goal) ||
        !Number.isSafeInteger(w.observed_at_ms) || w.observed_at_ms<=0) return null;
    const continuity=w.goal_continuity;
    const health=isObj(continuity) && owns(continuityLabels,continuity.state)?continuity.state:null;
    const deadline=health==="running" && Number.isSafeInteger(continuity.valid_until_ms)?continuity.valid_until_ms:null;
    const trainingKind=w.training_view_source==="auto"?"auto":"evaluation";
    const t=w.training_auto;
    const runner=trainingKind==="auto" && isObj(t) && t.phase===w.training_phase &&
      t.active_work_confirmed===false && trainingRunners.has(t.runner_state)?t.runner_state:null;
    const advice=runner && t.isolated_catalog_confirmed===true &&
      Number.isSafeInteger(t.isolated_active_count) && t.isolated_active_count>=0?t.isolated_active_count:null;
    return {observed:w.observed_at_ms,seatCheckpoints:w.seat_checkpoint_schema==="ieh.frontend.seat-checkpoint/v1",
      goal:{phase:inModes("goal",w.goal.phase)?w.goal.phase:null,
      text:typeof w.goal.text==="string" && w.goal.text.length<=2048?w.goal.text:null,
      elapsed:Number.isSafeInteger(w.goal.elapsed_ms)&&w.goal.elapsed_ms>=0?w.goal.elapsed_ms:null},
      continuity:health,continuityUntil:deadline,
      plan:inModes("plan",w.plan_phase)?w.plan_phase:null,
      planEvidence:planReceipts.has(w.plan_evidence)?w.plan_evidence:null,
      review:normalizeReview(w.review),hasReview:owns(w,"review"),
      training:(trainingKind!=="auto"||runner) && inModes("training",w.training_phase)?w.training_phase:null,
      trainingKind,trainingRunner:runner,trainingAdvice:advice};
  }
  function normalize(raw) {
    if (!isObj(raw) || raw.schema!=="ieh.seats/v1" || !safeId(raw.cursor) || !Array.isArray(raw.seats) || raw.seats.length!==COUNT) throw Error("bad snapshot");
    const seats = Array.from({length:COUNT},(_,i)=>empty(i+1)); const seen = new Set();
    const workspace=normalizeWorkspace(raw.workspace);
    for (const row of raw.seats) {
      if (!isObj(row) || !Number.isInteger(row.id) || row.id<1 || row.id>COUNT || seen.has(row.id)) throw Error("bad seat ids");
      seen.add(row.id);
      const r=seats[row.id-1]; r.checkpoint=normalizeCheckpoint(row,workspace);
      if (row.source!=="registered") continue; // do not retain fields supplied for a withdrawn binding
      r.source="registered";
      r.state=owns(LABEL,row.state)?row.state:"unknown";
      if (isObj(row.external)) r.external={note:notes.has(row.external.note)?row.external.note:null,
        conversation:row.external.conversation_ready===true,
        lastTerminal:r.state==="unknown"?historicalReceipt(row.external.last_terminal):null};
      r.observed_at=timeValue(row.observed_at); r.expires_at=timeValue(row.expires_at);
      r.latest=record(row.latest_reply); r.goal=record(row.goal);
      const turn=row.turn;
      if(r.state==="working" && (r.goal || r.external?.note==="外置开工回执") && isObj(turn) && Object.keys(turn).length===2 &&
          Number.isInteger(turn.number) && turn.number>=1 && turn.number<=2147483647 &&
          (turn.stage==="executing" || turn.stage==="verifying")) r.turn={number:turn.number,stage:turn.stage};
      const mp=row.model_params;
      if(isObj(mp)){
        const got=params(mp.observed);
        r.models={configured:params(mp.configured),launch:params(mp.launch),observed:got?{...got,at:timeValue(mp.observed.at),expires_at:timeValue(mp.observed.expires_at)}:null};
      }
      r.truncated=row.history_visible===true && row.history_truncated===true;
      const tm=row.work_time;
      if (isObj(tm) && tm.complete===true && Number.isSafeInteger(tm.confirmed_ms) && tm.confirmed_ms>=0) {
        r.timer={confirmed:tm.confirmed_ms,anchor:timeValue(tm.running_since)};
      }
      // Use only records returned for this audience in the *current* snapshot; never merge withdrawn history.
      const ids=new Set();
      const append=(m,role)=>{if(m&&!ids.has(m.id)){ids.add(m.id);r.turns.push({...m,role});}};
      if (row.history_visible===true && Array.isArray(row.conversation)) {
        for (const t of row.conversation.slice(-32)) if (isObj(t) && ((t.role==="user" && t.source==="operator") || (t.role==="assistant" && t.source==="seat"))) append(record(t),t.role);
      } else if (row.history_visible===true && Array.isArray(row.history)) {
        for (const t of row.history.slice(-32)) append(record(t),"assistant");
      }
      // A bounded conversation can outlive the last assistant turn. Never insert an older turn after newer ones.
      if (r.latest && (!r.turns.length || (row.history_visible!==true || !Array.isArray(row.conversation)))) append(r.latest,"assistant");
    }
    return {cursor:raw.cursor,seats,demo:raw.demo===true,workspace};
  }
  function stateAt(s,phase,now) {
    if (phase!=="live" || s.source!=="registered") return "unknown";
    const observed=Date.parse(s.observed_at), valid=Number.isFinite(observed)&&observed<=now;
    if (!valid) return "unknown";
    if (LIVE.has(s.state) || s.external && s.expires_at!==null) {
      const expires=s.expires_at===null ? observed+90000 : Date.parse(s.expires_at);
      if (!Number.isFinite(expires)||expires<=observed||now>=expires) return "stale";
    }
    return s.state;
  }
  function duration(s,phase,now) {
    const state=stateAt(s,phase,now);
    if (!s.timer || !s.goal || state==="unknown"||state==="stale") return null;
    if (state!=="working") return s.timer.confirmed;
    const t=Date.parse(s.timer.anchor);
    return Number.isFinite(t) && t<=now && t>=Date.parse(s.goal.at) ? s.timer.confirmed+now-t : null;
  }
  const fmt = ms => {if (!Number.isFinite(ms)||ms<0) return "未知"; let sec=Math.floor(ms/1000); const pad=n=>String(n).padStart(2,"0"); return pad(Math.floor(sec/3600))+":"+pad(Math.floor(sec/60)%60)+":"+pad(sec%60);};
  class SSE {
    constructor(fn){this.fn=fn;this.buf="";this.kind="message";this.id="";this.data=[];this.bom=true;this.size=0;}
    push(str) {
      if(this.bom && str.length){this.bom=false;str=str.replace(/^\uFEFF/,"");}
      this.buf+=str;
      while(this.buf.length) {
        const i=this.buf.search(/[\r\n]/);if(i<0 || (this.buf[i]==="\r"&&i===this.buf.length-1)) break;
        const line=this.buf.slice(0,i);this.buf=this.buf.slice(i+(this.buf.slice(i,i+2)==="\r\n"?2:1));
        if (!line.length) {
          if(this.data.length){this.fn(this.kind,this.id,this.data.join("\n"));}
          this.kind="message";this.id="";this.data=[];this.size=0;continue;
        }
        if(line[0]===":") continue;
        const p=line.indexOf(":"),key=p<0?line:line.slice(0,p);let val=p<0?"":line.slice(p+1);if(val.startsWith(" "))val=val.slice(1);
        if(key==="event")this.kind=val;else if(key==="id")this.id=val;else if(key==="data"){this.size+=val.length+1;if(this.size>8500000)throw Error("event too large");this.data.push(val);}
      }
      if(this.buf.length>8500000)throw Error("line too large");
    }
  }
  const MAX_BODY=8500000;
  function tokenFrom(hash) {
    const v=String(hash||"").replace(/^#/,"");let tok=v.startsWith("token=")?new URLSearchParams(v).get("token"):v;
    return typeof tok==="string" && /^[a-zA-Z0-9_-]{16,256}$/.test(tok)?tok:"";
  }
  if (typeof module!=="undefined" && module.exports) module.exports={normalize,stateAt,duration,fmt,SSE,tokenFrom,paramsAt,formatParams,modelLabels,checkpointAt,seatClock,isWorking};
  if (typeof document==="undefined")return;
  const $=id=>document.getElementById(id);
  const el=(tag,cls,text)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(text!==undefined)x.textContent=text;return x;};
  const put=(e,x)=>{x=String(x);if(e.textContent!==x)e.textContent=x;};
  const setModel=(node,label)=>{put(node,label);if(node.hidden!==!label)node.hidden=!label;};
  const timeFmt=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  function when(at){if(!at)return "";const t=new Date(at);return Number.isFinite(+t)?timeFmt.format(t):"";}
  let token=tokenFrom(location.hash);if(location.hash)history.replaceState(null,"",location.pathname+location.search);
  let phase=token?"connecting":"locked",cursor="",selected=1,seats=Array.from({length:COUNT},(_,i)=>empty(i+1)),demo=false,workspace=null,workspaceSeen=false,reviewSeen=false,checkpointsSeen=false;
  let seq=0,retryTimer=0,controller=null,attempts=0,lastConfirmed=Array(COUNT).fill(null),visibleKey="",lastOff=false,lastSelected=0,renderedSeats=null;
  const rows=new Map(),seenPhases={locked:"未连接",connecting:"正在连接",live:"实时连接",offline:"连接中断",revoked:"需要新口令"};
  for(let i=1;i<=COUNT;i++){
    const row=el("li","seat-row");row.dataset.seat=String(i);
    const btn=el("button","seat-select");btn.type="button";btn.setAttribute("aria-controls","conversation");
    const num=el("span","seat-num",String(i).padStart(2,"0"));num.setAttribute("aria-hidden","true");
    const name=el("span","seat-name","工位 "+i);
    const badge=el("span","status"),d=el("i");d.setAttribute("aria-hidden","true");const label=el("span","state-label");
    const short=el("span","state-short");short.setAttribute("aria-hidden","true");
    badge.append(d,label,short);const reply=el("span","reply-text");reply.dir="auto";const modelLine=el("span","seat-model");modelLine.hidden=true;btn.append(num,name,badge,reply,modelLine);row.append(btn);$("seats").append(row);
    rows.set(i,{btn,badge,label,short,reply,modelLine,name});btn.addEventListener("click",()=>{selected=i;toggleRail(false);render(true);});
    btn.addEventListener("keydown",e=>{const k=e.key;if(!["ArrowUp","ArrowLeft","ArrowDown","ArrowRight","Home","End"].includes(k))return;e.preventDefault();selected=k==="Home"?1:k==="End"?COUNT:((i-1+(["ArrowDown","ArrowRight"].includes(k)?1:-1)+COUNT)%COUNT)+1;rows.get(selected).btn.focus();render(true);});
  }
  function toggleRail(v){document.querySelector(".rail").dataset.expanded=String(v);$("rail-toggle").setAttribute("aria-expanded",String(v));put($("rail-toggle"),v?"收起工位列表":"展开工位列表");}
  $("rail-toggle").addEventListener("click",()=>toggleRail($("rail-toggle").getAttribute("aria-expanded")!=="true"));
  function clearContent(keepConfirm) {seats=Array.from({length:COUNT},(_,i)=>empty(i+1));workspace=null;cursor="";if(!keepConfirm){demo=false;lastConfirmed.fill(null);}}
  function connection(p){phase=p;render();}
  function badge(state, seat, observed){
    if (observed) return checkpointLabels[observed.phase];
    if(state==="waiting"&&seat.external?.note==="已领取，等待开工回执")return ["等待回执","warn"];
    if(state==="completed"&&seat.external)return ["本轮通过","plain"];
    return state==="stale"?["状态待确认","warn"]:LABEL[state]||LABEL.unknown;
  }
  function emptyTranscript(seat){
    if (workspaceSeen) {
      const ready=phase==="live" && seat.external?.conversation;
      put($("empty-title"),ready?"尚无可显示原话":"当前对话未接入");
      put($("empty-hint"),"只显示该目标内获准发布的原话。工位回执不是对话，也不会唤醒工位。");
      return;
    }
    put($("empty-title"),phase==="live"?(seat.source==="registered"?"尚无可见对话":"这个工位尚未接入"):"暂时无法读取对话");
    put($("empty-hint"),phase!=="live"?"建立本机授权连接后，这里会显示回复。":seat.source==="registered"?"工位明确发布消息后，会自动出现在这里。":"未收到这个工位的授权数据，不能据此判断它是否在工作。");
  }
  function render(force=false){
    const now=Date.now();
    if(workspace && (now-workspace.observed>=3600 || workspace.observed-now>1000)){
      ++seq;controller?.abort();clearContent(true);phase="offline";later();
    }
    const s=seats[selected-1],prev=lastSelected;
    $("connection").dataset.phase=phase;
    put($("connection-label"),phase==="live"&&workspaceSeen?"本机只读连接":seenPhases[phase]);
    const view=phase==="live"?workspace:null;
    document.querySelector(".app").dataset.checkpoints=String(checkpointsSeen);
    $("mode-strip").hidden=!workspaceSeen;
    $("mode-strip").parentNode.classList.toggle("has-modes",workspaceSeen);
    put($("mode-goal"),modeNames.goal[view?.goal.phase]||"待确认");
    const goalHealth=$("mode-goal-continuity");
    let health=view?.goal.phase==="active"?view.continuity||"unconfirmed":null;
    if (health==="running" && (view.continuityUntil==null || now>=view.continuityUntil)) health="stale_receipt";
    goalHealth.hidden=health==null;
    goalHealth.dataset.tone=health==="fault_unstarted_work"?"fault":health==="running"?"checked":"pending";
    put(goalHealth,health==null?"":continuityLabels[health]);
    const planCheckpoint=view?.plan==="reconcile_only"?view.planEvidence:null;
    const historicalPlan=view?.planEvidence==="historical_terminal" && ["completed","failed"].includes(view.plan);
    const planStatus=$("mode-plan");
    planStatus.title=historicalPlan?"原轮的已核终态，不表示当前轮获得批准或已经开工":"";
    put(planStatus,historicalPlan?(view.plan==="completed"?"原轮已完成":"原轮未通过"):
      planCheckpoint==="start"?"已见原工位开工，等终态回执":
      planCheckpoint==="claim"?"原工位已领取，开工待核":modeNames.plan[view?.plan]||"待确认");
    put($("mode-training-name"),view?.trainingKind==="auto"?"自主训练":"训练");
    const training=$("mode-training");
    const needsRecovery=view?.trainingRunner==="recovery_pending";
    const connectedIdle=view?.trainingRunner==="present" && view.training==="waiting_no_new_source";
    training.dataset.recovery=String(needsRecovery);
    put(training,needsRecovery?"进程未连接，待恢复":connectedIdle?"进程在场，等待新来源":
      modeNames.training[view?.training]||"待确认");
    const advice=$("mode-training-advice"),shownAdvice=view?.trainingAdvice;
    advice.hidden=shownAdvice==null;
    put(advice,shownAdvice==null?"":"隔离建议 "+shownAdvice+" 条");
    const review=$("mode-review"),r=view?.review;
    $("mode-review-wrap").hidden=!reviewSeen;
    review.dataset.terminal=String(r?.state==="complete");
    put(review,r?reviewLabels[r.state]+(r.count==null?"":"（"+r.count+" 项）"):"待确认");
    $("pair").hidden=!(phase==="locked"||phase==="revoked");$("recover").hidden=phase!=="offline";
    put($("pair-note"),phase==="revoked"?"查看权限已失效。请使用新的本机查看链接或口令。":"打开本机生成的私有查看链接，或输入查看口令。");
    $("sample-flag").hidden=!demo;
    for (const x of seats){
      const row=rows.get(x.id),step=checkpointAt(x,phase,now),[lab,tone,small]=badge(stateAt(x,phase,now),x,step);
      row.badge.dataset.tone=tone;put(row.label,lab);put(row.short,small||"待确认");
      put(row.name,"工位 "+x.id+(workspaceSeen&&x.id===6?" · 父":""));
      const hist=phase==="live" && x.external?.lastTerminal?.at<=now ? x.external.lastTerminal : null;
      const text=x.latest?x.latest.text:phase!=="live"?"连接后显示":(hist?.label||x.external?.note||(x.source==="registered"?"尚无可见回复":"未接入"));
      const ml=modelLabels(paramsAt(x,phase,now)).seat;
      setModel(row.modelLine,ml);
      put(row.reply,text);row.reply.dataset.empty=String(!x.latest);row.btn.setAttribute("aria-current",String(x.id===selected));
      row.btn.setAttribute("aria-label","工位 "+x.id+"，"+lab+(ml?"，"+ml:"")+(x.latest?"，有已授权回复":""));
    }
    const step=checkpointAt(s,phase,now);
    put($("seat-heading"),"工位 "+selected);const [lbl,tone]=badge(stateAt(s,phase,now),s,step);
    $("detail-status").dataset.tone=tone;put($("detail-status"),lbl);
    const stage=isWorking(s,phase,now)?s.turn:null,number=stage?.number??step?.round;
    $("turn-phase").hidden=number==null;
    put($("turn-phase"),number==null?"":"第 "+number+" 轮"+(stage?(stage.stage==="executing"?" · 执行中":" · 核验中"):""));
    setModel($("model-detail"),modelLabels(paramsAt(s,phase,now)).detail);
    const at=phase==="live" || !workspaceSeen ? lastConfirmed[selected-1] : null;
    const hist=phase==="live" && s.external?.lastTerminal?.at<=now ? s.external.lastTerminal : null;
    const clock=seatClock(s,phase,now,checkpointsSeen);
    const anchorLabel={working:"开工于",queued:"入队于",claimed:"领取于"}[step?.phase];
    put($("last-confirm"),hist ? hist.label+" · 第 "+hist.round+" 轮 · "+when(hist.at) :
       clock.since!==null && anchorLabel?anchorLabel+" "+when(clock.since):at?"最后确认 "+when(at):"尚无状态确认");
    const goalText=view?.goal.text??s.goal?.text;
    put($("goal-text"),goalText?"【"+goalText+"】":phase==="live"&&!workspaceSeen?"尚无可见目标":"目标待确认");
    put($("work-time-label"),clock.caption);put($("work-time"),fmt(clock.elapsed));
    $("goal-elapsed").hidden=view?.goal.elapsed==null;
    put($("goal-elapsed"),view?.goal.elapsed==null?"":" · 目标经过 "+fmt(view.goal.elapsed));
    $("conversation").setAttribute("aria-label","工位 "+selected+" 的对话");
    const list=s.turns, key=renderedSeats===seats && lastSelected===selected ? visibleKey : JSON.stringify([selected,list]);renderedSeats=seats;
    if(visibleKey!==key || lastOff!==s.truncated || force){
      const sc=$("scroll"),ol=$("conversation");
      const atBottom=sc.scrollHeight-sc.scrollTop-sc.clientHeight<30, oldTop=sc.scrollTop;
      const oldItems=[...ol.children], viewportTop=sc.getBoundingClientRect().top;
      const anchors=oldItems.filter(x=>x.dataset.msg && x.getBoundingClientRect().bottom>viewportTop)
        .map(x=>[x.dataset.msg,x.getBoundingClientRect().top-viewportTop]);
      const oldLast=oldItems[oldItems.length-1]?.dataset.msg;
      const fragment=document.createDocumentFragment();
      if(s.truncated&&list.length){const note=el("li","msg-meta","仅显示最近获准保留的消息");fragment.append(note);}
      for(const m of list){
        const li=el("li","message");li.dataset.msg=m.id;li.dataset.role=m.role;
        const meta=el("div","msg-meta"),who=el("span","speaker",m.role==="user"?(demo?"演示指令":"用户"):"工位 "+selected),ts=el("time",null,when(m.at));
        ts.dateTime=m.at;meta.append(who,ts);const body=el("div","msg-body",m.text);body.dir="auto";li.append(meta,body);fragment.append(li);
      }
      ol.textContent="";ol.appendChild(fragment);$("empty").hidden=!!list.length;
      emptyTranscript(s);
      lastSelected=selected;lastOff=s.truncated;visibleKey=key;
      if(prev!==selected || force || atBottom || !list.length){sc.scrollTop=sc.scrollHeight;$("jump").hidden=true;}
      else{
        const nowItems=new Map([...ol.children].map(x=>[x.dataset.msg,x]));
        const kept=anchors.find(([id])=>nowItems.has(id));
        if(kept)sc.scrollTop+=nowItems.get(kept[0]).getBoundingClientRect().top-viewportTop-kept[1];
        else sc.scrollTop=Math.max(0,oldTop);
        if(oldLast!==list[list.length-1]?.id)$("jump").hidden=false;
      }
    }else if(!list.length){
      emptyTranscript(s);
    }
  }
  $("scroll").addEventListener("scroll",()=>{const sc=$("scroll");if(sc.scrollHeight-sc.scrollTop-sc.clientHeight<25)$("jump").hidden=true;});
  $("jump").addEventListener("click",()=>{const sc=$("scroll");sc.scrollTop=sc.scrollHeight;$("jump").hidden=true;sc.focus();});
  function take(data,phaseNext){
    const ns=normalize(data);
    const changed=ns.seats.filter((s,i)=>s.latest && s.latest.id!==seats[i].latest?.id);
    seats=ns.seats;cursor=ns.cursor;demo=ns.demo;workspace=ns.workspace;workspaceSeen=workspaceSeen||!!workspace;
    reviewSeen=reviewSeen||workspace?.hasReview===true;
    checkpointsSeen=checkpointsSeen||workspace?.seatCheckpoints===true;
    // A full snapshot replaces all visibility grants, including last-confirm labels after withdrawal.
    lastConfirmed=seats.map(s=>s.source==="registered"?s.observed_at:null);
    phase=phaseNext;render();
    if(changed.length && phaseNext==="live")put($("updates"),"工位 "+changed.map(s=>s.id).join("、")+" 有新回复。");
  }
  function options(ctrl,more={}){
    // Never issue a cross-origin redirect with a bearer, and never keep a copy on disk/in the URL.
    return {method:"GET",credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",signal:ctrl.signal,headers:{Authorization:"Bearer "+token,...more}};
  }
  function revoke(){
    ++seq;clearTimeout(retryTimer);controller?.abort();controller=null;token="";clearContent(false);put($("updates"),"查看权限已撤销，已清除内容。");$("view-key").value="";connection("revoked");
  }
  function later(){
    clearTimeout(retryTimer);if(!token||navigator.onLine===false)return;
    const wait=Math.min(20000,650*2**Math.min(5,attempts++));retryTimer=setTimeout(()=>connect(false),wait);
  }
  async function connect(manual){
    if(!token)return; const run=++seq;clearTimeout(retryTimer);controller?.abort();
    const ctrl=controller=new AbortController();let guard=0;
    const arm=ms=>{clearTimeout(guard);guard=setTimeout(()=>ctrl.abort(),ms);};
    if(manual)attempts=0;
    if(phase!=="offline")connection("connecting");
    try{
      arm(12000);const snap=await fetch("/api/ieh/seats",options(ctrl,{Accept:"application/json"}));
      if(run!==seq)return;if(snap.status===401||snap.status===403){revoke();return;}
      if(!snap.ok||!/^application\/json\b/i.test(snap.headers.get("Content-Type")||""))throw Error("snapshot unavailable");
      const j=await snap.text();if(run!==seq)return;if(j.length>MAX_BODY)throw Error("snapshot too large");
      // Validate the one-shot response but do not expose contents until the live stream reauthorizes.
      const first=normalize(JSON.parse(j));arm(12000);
      const stream=await fetch("/api/ieh/seats/events",options(ctrl,{Accept:"text/event-stream","Last-Event-ID":first.cursor}));
      if(run!==seq)return;if(stream.status===401||stream.status===403){revoke();return;}
      if(!stream.ok||!/^text\/event-stream\b/i.test(stream.headers.get("Content-Type")||"")||!stream.body)throw Error("stream unavailable");
      const decoder=new TextDecoder("utf-8",{fatal:true}),reader=stream.body.getReader();
      const parser=new SSE((event,id,data)=>{
        if(run!==seq)return;
        if(event==="revoked"){revoke();return;}
        if(event!=="snapshot")return;
        const s=JSON.parse(data);if(!safeId(id)||s.cursor!==id)throw Error("invalid cursor");
        take(s,"live");attempts=0;
      });
      arm(45000);
      for(;;){const {value,done}=await reader.read();if(run!==seq)return;if(done)break;arm(45000);parser.push(decoder.decode(value,{stream:true}));}
      throw Error("stream ended");
    }catch(_err){
      if(run!==seq)return;ctrl.abort();clearContent(true);put($("updates"),"连接中断，已清除旧内容。");connection("offline");later();
    }finally{clearTimeout(guard);}
  }
  $("pair").addEventListener("submit",e=>{e.preventDefault();const x=tokenFrom($("view-key").value.trim());$("view-key").value="";if(!x){put($("pair-note"),"口令格式无效，请使用本机查看链接中的口令。");return;}token=x;connect(true);});
  $("retry").addEventListener("click",()=>connect(true));
  addEventListener("offline",()=>{++seq;controller?.abort();clearTimeout(retryTimer);if(token){clearContent(true);connection("offline");}});
  addEventListener("online",()=>{if(token)connect(true);});
  addEventListener("pagehide",()=>{++seq;controller?.abort();clearTimeout(retryTimer);token="";$("view-key").value="";clearContent(false);connection("locked");});
  addEventListener("pageshow",e=>{if(e.persisted)render(true);});
  const help=$("help");
  $("open-help").addEventListener("click",()=>{if(!help.open)help.showModal();});
  $("close-help").addEventListener("click",()=>help.close());
  help.addEventListener("close",()=>$("open-help").focus());
  $("manual-open").addEventListener("click",async()=>{
    const m=$("manual"),b=$("manual-open"),show=m.hidden;
    m.hidden=!show;b.setAttribute("aria-expanded",String(show));if(!show||m.dataset.loaded)return;
    put(m,"正在读取本机说明书…");
    try{const res=await fetch("/ieh/help.zh-CN.md",{credentials:"omit",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer"});
      if(!res.ok)throw Error();const text=await res.text();if(text.length>350000)throw Error();
      m.textContent="";for(const line of text.split(/\r?\n/)){const heading=/^#{1,5} (.+)$/.exec(line);m.append(el(heading?"h3":"div","detail-line",heading?heading[1]:line));}m.dataset.loaded="1";
    }catch(_){put(m,"本机尚未安装完整说明书。可在插件目录运行 ./bin/ieh-help help。");}
  });
  render(true);setInterval(()=>render(),1000);if(token)connect(true);
})();
