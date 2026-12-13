/** Read-only plan card. It has no host lookup, write route, storage, or fetch. */
const STATES={
  draft:["计划草稿","这个版本还可以在计划对话中调整。"],
  awaiting_confirmation:["待确认","请先核对目标、步骤和工位。查看不会替你确认。"],
  confirmed:["已确认的版本","确认的是这份计划，不是启动工位，也不代表步骤已执行。"]
};
const TRACKS={math:"精确取整",format:"配置规范化",ui:"界面验收",backend:"后端验收",
  "receipt-timing":"计时核验","ieh-edge-seat1-docs":"文档验收","ieh-edge-seat3-help":"帮助验收",
  "ieh-edge-seat4-ui":"界面验收","ieh-edge-seat5-data":"数据验收","ieh-edge-seat6-guide":"说明验收"};
const CHECKS={diagnose_baseline:"检查原方案，找到不通过的样例。",different_repair:"用不同的方案修正，再复核结果。",
  independent_holdout:"用独立留出样例验收修正后的方案。"};
// Labels come from the exported request, not seat numbers or today's defaults.
const ROLES={
  architecture:"架构","backend-data":"后端与数据","frontend-interaction":"前端与交互",
  "independent-test":"测试与独立验证","integration-delivery":"集成与交付",commander:"总指挥",
  coordinator:"协调",production:"制作",reference:"参考",verification:"核验",integration:"集成","release-check":"发布检查"
};
const EFFORT=new Set(["none","minimal","low","medium","high","xhigh","max","ultra","persistent"]);
const MAX_BYTES=128*1024;
const has=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const isObj=x=>x!==null&&typeof x==="object"&&!Array.isArray(x);
const goodText=(x,limit)=>typeof x==="string"&&x.trim()&&x.length<=limit&&!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(x);
const digest=x=>typeof x==="string"&&/^[a-f0-9]{64}$/.test(x);
const small=(n,a,b)=>Number.isInteger(n)&&n>=a&&n<=b;
const knownModel=x=>typeof x==="string"&&/^[a-z][a-z0-9.-]{0,47}$/.test(x);
const bad=()=>{throw new TypeError("Unsupported or invalid plan copy");};

function draft(x) {
  if(!has(STATES,x.status)||!small(x.version,1,1_000_000)||!goodText(x.title,300)||!goodText(x.goal,8000)||
      !small(x.seat_count,1,6)||typeof x.current!=="boolean"||
      !digest(x.revision_sha256)||!digest(x.current_revision_sha256)||x.current!==(x.revision_sha256===x.current_revision_sha256)||
      typeof x.plan_id!=="string"||!/^[A-Za-z0-9_-]{1,96}$/.test(x.plan_id)||
      x.goal_started!==false||x.dispatched!==false||!Array.isArray(x.steps)||!small(x.steps.length,1,64))bad();
  const steps=x.steps.map((s,i)=>{
    if(!isObj(s)||s.id!=="step-"+(i+1)||!goodText(s.text,4000)||!(s.seat===null||small(s.seat,1,x.seat_count)))bad();
    return {text:s.text,seat:s.seat};
  });
  return {kind:"version",title:x.title,goal:x.goal,version:x.version,current:x.current,status:x.status,steps,seats:[]};
}

function proposal(x) {
  if(x.status!=="not_running"||x.requires_explicit_goal_start!==true||x.is_execution_authority!==false||
     x.goal_created!==false||x.goal_started!==false||x.budget_started!==false||x.dispatched!==false||x.new_chat_created!==false)bad();
  return {...draft({...x,status:"confirmed",current:true,current_revision_sha256:x.revision_sha256,goal:x.objective}),proposal:true};
}

function template(x) {
  if(x.mode!=="plan"||x.status!=="awaiting_operator_start"||x.work_or_codex_tasks_started!==false||
      x.model_effective_verified!==false||!goodText(x.track,96)||!Array.isArray(x.checkpoints)||
      x.checkpoints.length>64||!Array.isArray(x.requested_seats)||x.requested_seats.length>6)bad();
  const taken=new Set();
  return {kind:"template",title:has(TRACKS,x.track)?TRACKS[x.track]:x.track,goal:"",
    steps:x.checkpoints.map(k=>{
      if(!goodText(k,160))bad();
      return {text:has(CHECKS,k)?CHECKS[k]:k,seat:null};
    }),
    seats:x.requested_seats.map(s=>{
      if(!isObj(s)||!small(s.seat,1,6)||taken.has(s.seat)||!goodText(s.role,120))bad();
      taken.add(s.seat);
      return {seat:s.seat,role:has(ROLES,s.role)?ROLES[s.role]:s.role,
        model:knownModel(s.model_requested)?s.model_requested:null, effort:EFFORT.has(s.effort_requested)?s.effort_requested:null};
    })};
}

export function parsePlanReview(x){
  if(!isObj(x))bad();
  if(x.schema==="ieh.plan-draft.view/v1")return draft(x);
  if(x.schema==="ieh.plan-draft.goal-proposal/v1")return proposal(x);
  if(!has(x,"schema"))return template(x);
  return bad();
}

export function mountPlanReview(root){
  if(!root?.ownerDocument)throw new TypeError("A DOM root is required");
  const d=root.ownerDocument,w=d.defaultView;
  const e=(tag,cls,text)=>{const node=d.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
  const chip=(cls,label)=>e("span","pr-chip "+cls,label);
  // Also works on the dashboard's QtWebEngine without Element.replaceChildren.
  const replace=(node,...children)=>{node.textContent="";node.append(...children);};
  const action=e("div","pr-actions"),open=e("button","pr-open","打开计划 JSON"),clear=e("button","pr-clear","关闭副本");
  const file=e("input","","");file.type="file";file.accept=".json,application/json";file.hidden=true;file.tabIndex=-1;
  clear.type=open.type="button";clear.hidden=true;
  action.append(open,clear,file);
  const output=e("section","pr-output");output.setAttribute("aria-label","本机计划副本");
  const live=e("p","pr-status");live.setAttribute("role","status");live.setAttribute("aria-live","polite");
  const addedClass=!root.classList.contains("pr-review");
  root.classList.add("pr-review");replace(root,action,live,output);
  let epoch=0,disposed=false;
  function blank(title="还没有可查看的计划",note="打开 IEH 导出的 JSON，即可检查步骤、顺序和分工。"){
    const place=e("div","pr-empty");
    const icon=d.createElementNS("http://www.w3.org/2000/svg","svg");icon.setAttribute("viewBox","0 0 32 32");
    icon.setAttribute("width","32");icon.setAttribute("height","32");icon.setAttribute("aria-hidden","true");
    const path=d.createElementNS(icon.namespaceURI,"path");path.setAttribute("d","M9 6h10l4 4v16H9zM19 6v5h4M12 15h8m-8 4h8m-8 4h4");
    icon.append(path);place.append(icon,e("h2","",title),e("p","",note));replace(output,place);clear.hidden=true;
  }
  function draw(p,moveFocus){
    const card=e("article","pr-card"),key=e("div","pr-key"),heading=e("h2","pr-title",p.title);
    heading.tabIndex=-1;
    if(p.kind==="version"){
      key.append(chip("pr-"+p.status,STATES[p.status][0]),e("span","pr-version","v"+p.version+(p.current?"":" · 历史版本")));
    }else key.append(chip("pr-template","计划模板"));
    const intro=e("div","pr-card-head");intro.append(key,heading);
    if(p.goal)intro.append(e("p","pr-goal",p.goal));
    const note=p.kind==="version"?STATES[p.status][1]:"只读模板，尚未进入确认。职责、模型和档位仅为请求，未分派任务，也未启动工位。";
    intro.append(e("p","pr-source",(p.proposal?"本机提案副本 · ":"本机副本 · ")+note));
    const content=e("div","pr-content"+(p.seats.length?" pr-with-seats":""));
    const section=e("section","pr-steps");section.append(e("h3","","步骤"));
    if(p.steps.length){
      const list=e("ol","pr-list");
      for(const t of p.steps){
        const item=e("li","pr-step"),row=e("div","pr-step-row"),body=e("p","pr-step-text",t.text);
        body.dir="auto"; row.append(body);
        if(p.kind==="version")row.append(e("span","pr-assignment",t.seat===null?"未分配":"工位 "+t.seat));
        item.append(row);list.append(item);
      }
      section.append(list);
    }else section.append(e("p","pr-muted","这份预览没有公开步骤。"));
    content.append(section);
    if(p.seats.length){
      const slot=e("aside","pr-seats");slot.append(e("h3","","请求工位"));
      const list=e("ul","pr-seat-list");
      for(const s of p.seats){
        const item=e("li","pr-seat");
        // Never fill a missing field from the current default, another seat or a receipt.
        const meta=s.model?[s.model,s.effort].filter(Boolean).join(" · "):s.effort?"档位 "+s.effort:"";
        item.append(e("span","pr-seat-name","工位 "+s.seat+" · "+s.role));
        if(meta)item.append(e("span","pr-seat-params",meta));
        list.append(item);
      }
      slot.append(list);content.append(slot);
    }
    card.append(intro,content);replace(output,card);clear.hidden=false;
    live.textContent="已打开本机计划副本。";
    if(moveFocus)heading.focus({preventScroll:true});
  }
  function show(raw,{focus=false}={}){
    if(disposed)return false;
    ++epoch;
    try{draw(parsePlanReview(raw),focus);return true;}
    catch{
      blank("不能读取这份计划","请选择 IEH 计划模板或受支持的计划版本 JSON。");
      live.textContent="计划副本未显示。";return false;
    }
  }
  function reset(focus=false){
    if(disposed)return;
    ++epoch;file.value="";live.textContent="";blank();
    if(focus)open.focus({preventScroll:true});
  }
  open.addEventListener("click",()=>file.click());
  clear.addEventListener("click",()=>reset(true));
  file.addEventListener("change",async()=>{
    const pick=file.files?.[0];file.value="";
    if(!pick||disposed)return;
    const run=++epoch;
    blank("正在读取…","只在这一页打开所选文件。");live.textContent="";
    try{
      if(pick.size<2||pick.size>MAX_BYTES)throw Error();
      const text=await pick.text();
      if(run!==epoch||disposed)return;
      show(JSON.parse(text),{focus:true});
    }catch{
      if(run===epoch&&!disposed)show(null);
    }
  });
  const hide=()=>reset();
  w.addEventListener("pagehide",hide);
  blank();
  return Object.freeze({show,clear:reset,destroy(){
    if(disposed)return;
    reset();disposed=true;w.removeEventListener("pagehide",hide);root.textContent="";
    if(addedClass)root.classList.remove("pr-review");
  }});
}
