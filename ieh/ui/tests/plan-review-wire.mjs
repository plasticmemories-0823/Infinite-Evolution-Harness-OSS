import {test} from "node:test";
import assert from "node:assert/strict";
import {parsePlanReview} from "../ieh-plan-review.mjs";
const a="a".repeat(64),b="b".repeat(64);
const view={schema:"ieh.plan-draft.view/v1",plan_id:"a".repeat(32),version:1,revision_sha256:a,current_revision_sha256:a,
  current:true,status:"draft",title:"匿名计划",goal:"检查样稿",seat_count:2,steps:[{id:"step-1",text:"先读 <b>样稿</b>",seat:2}],
  goal_started:false,dispatched:false};
const template={mode:"plan",status:"awaiting_operator_start",track:"math",work_or_codex_tasks_started:false,
  model_effective_verified:false,checkpoints:["diagnose_baseline","independent_holdout"],
  requested_seats:[{seat:1,role:"coordinator",model_requested:"gpt-6.2-astra",effort_requested:"max"}]};
test("legacy plan separates requested configuration from assignments",()=>{
 const p=parsePlanReview(template);
 assert.deepEqual(p.steps.map(x=>x.seat),[null,null]);
 assert.deepEqual(p.seats,[{seat:1,role:"协调",model:"gpt-6.2-astra",effort:"max"}]);
 assert.throws(()=>parsePlanReview({...template,model_effective_verified:true}));
});
test("six-seat requests keep their exported roles, profile and order across template generations",()=>{
 const current=["architecture","backend-data","frontend-interaction","independent-test","integration-delivery","commander"];
 const legacy=["production","reference","verification","integration","release-check","coordinator"];
 const rows=(ids,effort)=>ids.map((role,i)=>({seat:i+1,role,model_requested:"gpt-6.3-astra",effort_requested:effort}));
 const read=requested_seats=>parsePlanReview({...template,requested_seats});
 for(const effort of ["persistent","ultra","max"]){
   const p=read(rows(current,effort).reverse());
   assert.deepEqual(p.seats,["架构","后端与数据","前端与交互","测试与独立验证","集成与交付","总指挥"]
     .map((role,i)=>({seat:i+1,role,model:"gpt-6.3-astra",effort})).reverse());
   assert.ok(p.steps.every(s=>s.seat===null));
   assert.deepEqual(read(rows(legacy,effort)).seats.map(s=>s.role),["制作","参考","核验","集成","发布检查","协调"]);
 }
 assert.deepEqual(read([{seat:6,role:"custom"}]).seats,[{seat:6,role:"custom",model:null,effort:null}]);
});
test("a mixed export uses each requested profile, never defaults, parent roles or live receipts",()=>{
 const requested_seats=[
   {seat:6,role:"commander",model_requested:"gpt-6.3-astra",effort_requested:"persistent"},
   {seat:3,role:"architecture",model_requested:"gpt-6.3-astra",effort_requested:"ultra"},
   {seat:1,role:"frontend-interaction",model_requested:"gpt-6.2-astra",effort_requested:"max"},
   {seat:5,role:"custom",effort_requested:"ultra",model_params:{launch:{model:"gpt-6.3-astra",effort:"persistent"}}},
   {seat:2,role:"backend-data",model_requested:"gpt-6.3-astra",effort_requested:"unknown"},
   {seat:4,role:"independent-test",model:"gpt-6.3-astra",effort:"persistent"}
 ];
 const p=parsePlanReview({...template,requested_seats});
 assert.deepEqual(p.seats,[
   {seat:6,role:"总指挥",model:"gpt-6.3-astra",effort:"persistent"},
   {seat:3,role:"架构",model:"gpt-6.3-astra",effort:"ultra"},
   {seat:1,role:"前端与交互",model:"gpt-6.2-astra",effort:"max"},
   {seat:5,role:"custom",model:null,effort:"ultra"},
   {seat:2,role:"后端与数据",model:"gpt-6.3-astra",effort:null},
   {seat:4,role:"测试与独立验证",model:null,effort:null}
 ]);
 assert.throws(()=>parsePlanReview({...template,requested_seats,work_or_codex_tasks_started:true}));
});
test("draft, review, and confirmed states do not imply active work",()=>{
 assert.equal(parsePlanReview(view).status,"draft");
 assert.equal(parsePlanReview({...view,status:"awaiting_confirmation"}).status,"awaiting_confirmation");
 assert.deepEqual(parsePlanReview({...view,status:"confirmed",current:false,current_revision_sha256:b}).steps,
   [{text:"先读 <b>样稿</b>",seat:2}]);
 for(const x of [{status:"running"},{goal_started:true},{dispatched:true},{current:false},
   {steps:[{id:"step-1",text:"invalid",seat:3}]},{steps:[{id:"step-2",text:"invalid",seat:2}]}])
   assert.throws(()=>parsePlanReview({...view,...x}));
});
test("only inert exports are viewed as a proposal",()=>{
 const x={...view,schema:"ieh.plan-draft.goal-proposal/v1",status:"not_running",objective:view.goal,
   requires_explicit_goal_start:true,is_execution_authority:false,goal_created:false,budget_started:false,new_chat_created:false};
 assert.equal(parsePlanReview(x).proposal,true);
 for(const y of [{is_execution_authority:true},{requires_explicit_goal_start:false},{goal_created:true}])
   assert.throws(()=>parsePlanReview({...x,...y}));
});

test("persistent is a requested profile, never a host confirmation",()=>{
 const seat={seat:6,role:"coordinator",model_requested:"gpt-6.3-astra",effort_requested:"persistent"};
 assert.deepEqual(parsePlanReview({...template,requested_seats:[seat]}).seats,
    [{seat:6,role:"协调",model:"gpt-6.3-astra",effort:"persistent"}]);
 assert.equal(parsePlanReview({...template,requested_seats:[{...seat,effort_requested:"forever"}]}).seats[0].effort,null);
});
