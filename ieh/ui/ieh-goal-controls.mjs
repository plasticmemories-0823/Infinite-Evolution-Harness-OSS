/** Optional, transport-free Goal footer. Do not give a view bearer to this component. */
const ACTION = {pause:"暂停",resume:"继续"};
const PHASE = {
  running:["推进中","下一步取决于独立验收。"], verifying:["正在验收","尚未判定达标。"],
  queued:["等待领取","已排入下一轮，尚无工位领取回执。"], waiting:["等待结果","本轮已领取；等候结果不等于工位正在计算。"], waiting_input:["等待输入","需补充输入才能继续。"],
  waiting_approval:["等待批准","等待操作者批准；此处不能代为批准。"], paused:["已暂停","暂停新领取和结果入库，不表示外部计算已停止。"],
  blocked:["受阻","先解决阻塞条件，再决定是否恢复。"], exhausted:["已达预算","不会自行增加预算。"],
  expired:["授权到期","不会自动重新授权。"], cancelled:["已取消","不会自动重开。"],
  completed:["等待验收凭据","工位已结束，尚无匹配的独立验收回执。"]
};
const validId = v => typeof v==="string" && /^[a-zA-Z0-9._:-]{1,96}$/.test(v);
const scopeKeys=["session","goal","run","seat"];
function validScope(s) {
  return !!s && s.kind==="anonymous-local" && ["session","goal","run"].every(k=>validId(s[k])) && Number.isInteger(s.seat) && s.seat>=1 && s.seat<=6;
}
const same=(a,b)=>validScope(a)&&validScope(b)&&scopeKeys.every(k=>a[k]===b[k]);
const has=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const isVerified=(s,scope)=>s.phase==="completed" && s.verification?.kind==="independent" &&
  s.verification.result==="pass" && same(s.verification.scope,scope) && /^[a-f0-9]{64}$/.test(s.verification.sha256);
const allowed=(s,a)=>s?.allowed?.includes(a) && (a==="resume" ? s.phase==="paused" :
  a==="pause" && ["running","queued","waiting","verifying"].includes(s.phase));

export function mountGoalControls(root) {
  if (!root?.ownerDocument) throw new TypeError("DOM root required");
  const d=root.ownerDocument,w=d.defaultView;
  const el=(tag,cls)=>{const n=d.createElement(tag);if(cls)n.className="ieh-gc-"+cls;return n;};
  const section=el("section","card");section.setAttribute("aria-label","目标状态和操作");
  const info=el("div","info"),head=el("div","head"),label=el("span","label"),phase=el("strong","phase"),
    note=el("p","detail"),actions=el("div","actions"),main=el("button","action"),
    confirm=el("button","confirm"),back=el("button","back"),feedback=el("p","feedback");
  label.textContent="目标模式";head.append(label,phase);info.append(head,note);
  feedback.setAttribute("role","status");feedback.setAttribute("aria-live","polite");feedback.setAttribute("aria-atomic","true");
  section.append(info,actions,feedback);for(const b of [main,confirm,back])b.type="button";actions.append(main,confirm,back);back.textContent="返回";
  // Never replace sibling nodes (conversation, timer, seat name, model badge).
  root.append(section);
  let gen=0,cfg=null,obs=null,latest=-1,challenge=null,pending=null,expiry=0,destroyed=false,msg="",availability="未连接";
  const visible=(n,yes)=>n.hidden=!yes;
  function draw(){
    const active=!!obs;const verified=active&&isVerified(obs,cfg.scope);
    const texts=!active?[availability,"没有可确认的目标状态；操作已禁用。"]:verified?["已验收达标","独立验收已通过。"]:PHASE[obs.phase];
    phase.textContent=texts[0];note.textContent=texts[1];
    section.dataset.phase=!active?"unknown":verified?"verified":obs.phase;
    const op=active?obs.phase==="paused"?"resume":"pause":null;
    const can=!!(op&&allowed(obs,op)&&cfg.request);
    const confirming=challenge!==null && can && !pending;const showAction=!!op&&can;
    main.textContent=showAction?ACTION[op]+"目标":"只读";
    main.disabled=!showAction||!!pending;visible(main,!confirming);visible(confirm,confirming);visible(back,confirming);
    if(confirming){confirm.textContent="确认"+ACTION[challenge.op];confirm.setAttribute("aria-label","确认"+ACTION[challenge.op]+"此匿名目标");}
    if(pending)main.textContent="等待回执";
    feedback.textContent=msg;
  }
  function clear(next){
    w.clearTimeout(expiry);cfg=null;obs=null;latest=-1;challenge=null;pending=null;msg="";availability=next;draw();
  }
  function disconnected(next="连接中断"){++gen;clear(next);}
  function choose(){
    if(!obs||pending||Date.now()>=obs.until)return;
    const op=obs.phase==="paused"?"resume":"pause";if(!allowed(obs,op)||!cfg?.request)return;
    challenge={op,control:obs.control};msg=op==="pause"?"仅暂停这个目标，不影响其他工位。":"仅恢复这个目标，沿用原限制。";
    draw();back.focus();
  }
  function cancel(focus=true){if(!challenge)return;challenge=null;msg="操作未发送。";draw();if(focus)main.focus();}
  async function send(){
    if(!challenge||pending||!obs||Date.now()>=obs.until||!cfg?.request||challenge.control!==obs.control||!allowed(obs,challenge.op))return;
    const g=gen,op=challenge.op,id=w.crypto?.randomUUID?.();
    if(!id){challenge=null;msg="此环境不能创建操作编号；未发送。";draw();return;}
    const command=Object.freeze({schema:"ieh.goal-control.command/v1",scope:Object.freeze({...cfg.scope}),expectedRevision:obs.control,id,action:op});
    challenge=null;pending={id,op,control:obs.control};msg="请求已发出，等待目标状态确认。";draw();section.tabIndex=-1;section.focus({preventScroll:true});
    // Neither a resolved callback nor a return value is a receipt. Never resend uncertain operations.
    try{await cfg.request(command);}
    catch{if(g!==gen||pending?.id!==id)return;msg="尚未确认是否送达；不会重发，等待新的状态回执。";draw();}
  }
  function attach(options){
    if(destroyed)throw Error("component disposed");
    disconnected("等候状态");
    const g=gen;
    if(!validScope(options?.scope)){availability="未授权";draw();return Object.freeze({observe:()=>false,disconnect:()=>{}});}
    const scope=Object.freeze({kind:"anonymous-local",...Object.fromEntries(scopeKeys.map(k=>[k,options.scope[k]]))});
    cfg={scope,request:typeof options.request==="function"?options.request:null};
    return Object.freeze({
      observe(s){
        if(g!==gen||!s||s.schema!=="ieh.goal-control.observation/v1"||!same(s.scope,scope))return false;
        const now=Date.now();
        if(!Number.isSafeInteger(s.sequence)||s.sequence<=latest)return false;
        if(!Number.isSafeInteger(s.controlRevision)||s.controlRevision<0||(obs&&s.controlRevision<obs.control)||
           !Number.isSafeInteger(s.observedAt)||!Number.isSafeInteger(s.expiresAt)||s.observedAt>now||
           s.expiresAt<=s.observedAt||s.expiresAt-s.observedAt>90000||now>=s.expiresAt||
           typeof s.phase!=="string"||!has(PHASE,s.phase)||(obs&&s.controlRevision===obs.control&&s.phase!==obs.phase)){
          disconnected("状态待确认");return false;
        }
        if(challenge && (challenge.control!==s.controlRevision||obs?.phase!==s.phase)){challenge=null;msg="状态已变化，操作未发送。";}
        latest=s.sequence;
        // Copy only fields needed for the current frame; untrusted strings are not rendered.
        obs={phase:s.phase,control:s.controlRevision,until:s.expiresAt,allowed:[],
             verification:isVerified(s,scope)?{kind:"independent",result:"pass",scope,sha256:s.verification.sha256}:null};
        if(Array.isArray(s.allowed))obs.allowed=["pause","resume"].filter(k=>s.allowed.includes(k));
        if(challenge&&!allowed(obs,challenge.op)){challenge=null;msg="操作权限已变化，未发送。";}
        if(pending && s.receipt?.id===pending.id){
          const target=pending.op==="pause"?["paused"]:["running","queued","waiting","verifying"];
          if(s.receipt.disposition==="denied"){pending=null;msg="目标控制器未接受这次操作。";}
          else if(s.receipt.disposition==="applied" && s.controlRevision>pending.control && target.includes(s.phase)){pending=null;msg="目标控制器已确认状态。";}
        }
        if(pending && ["completed","cancelled","expired","exhausted","blocked"].includes(obs.phase)){
          pending=null;msg="目标状态已更新，不会重发旧操作。";
        }
        w.clearTimeout(expiry);
        expiry=w.setTimeout(()=>{if(g===gen)disconnected("状态已过期");},Math.max(0,s.expiresAt-Date.now()));
        draw();return true;
      },
      disconnect(){if(g===gen)disconnected();}
    });
  }
  const escape=e=>{if(e.key==="Escape"&&challenge){e.preventDefault();cancel();}};
  const hide=()=>disconnected("未连接");
  main.addEventListener("click",choose);confirm.addEventListener("click",send);back.addEventListener("click",()=>cancel());
  section.addEventListener("keydown",escape);w.addEventListener("offline",hide);w.addEventListener("pagehide",hide);draw();
  return Object.freeze({attach,dismissConfirmation(){cancel(false);},destroy(){if(destroyed)return;destroyed=true;disconnected("未连接");
    w.removeEventListener("offline",hide);w.removeEventListener("pagehide",hide);section.remove();}});
}

// Normalizes a trusted, intentionally limited local Goal-loop status projection. Permission
// and independent receipt are supplied out of band by an authorizing local owner; a status
// read, a model's own reply, or an artifact hash alone does not grant either. No raw text leaves here.
export function projectLoopStatus(s, envelope) {
  if(!s || !envelope || !validScope(envelope.scope) || s.schema!=="ieh.goal-loop-status/v1" ||
     s.goal_id!==envelope.scope.goal || !Number.isSafeInteger(s.revision) || s.revision<0)return null;
  const map={queued:"queued",waiting_reply:"waiting",paused:"paused",blocked:"blocked",budget_limited:"exhausted",completed:"completed",cancelled:"cancelled"};
  if(!has(map,s.status))return null;
  const phase=s.status==="blocked"&&s.reason==="input"?"waiting_input":s.status==="blocked"&&s.reason==="approval"?"waiting_approval":map[s.status];
  return {schema:"ieh.goal-control.observation/v1",scope:envelope.scope,sequence:envelope.sequence,
    observedAt:envelope.observedAt, expiresAt:envelope.expiresAt,controlRevision:s.revision,phase,
    allowed:envelope.allowed,receipt:envelope.receipt,
    verification:s.status==="completed"&&s.passed===true&&s.latest?.passed===true?envelope.verification:null};
}
