"use strict";
const {test}=require("node:test"), assert=require("node:assert/strict");
const {normalize,paramsAt,formatParams,modelLabels}=require("../seats.js");
const t=Date.UTC(2026,11,10), iso=n=>new Date(t+n).toISOString();
function input(extra={}){
 const slots=Array.from({length:6},(_,i)=>({id:i+1,source:"unavailable"}));
 slots[1]={id:2,source:"registered",state:"working",observed_at:iso(0),expires_at:iso(3000),
   model_params:{configured:{model:"gpt-6.2-astra",effort:"max"},observed:{model:"local-fixture-b",effort:null,at:iso(0),expires_at:iso(800)}},
   goal:{at:iso(0),id:"g",text:"Approved goal"},turn:{number:2,stage:"verifying"},...extra};
 return normalize({schema:"ieh.seats/v1",cursor:"s.1.0",seats:slots}).seats[1];
}
test("configured effort never fills an unknown observed field, timestamps independent",()=>{
 const s=input();assert.deepEqual(s.turn,{number:2,stage:"verifying"});
 assert.equal(formatParams(paramsAt(s,"live",t).configured),"6.2 Astra · max");
 assert.equal(formatParams(paramsAt(s,"live",t).observed),"匿名本机 B");
 assert.equal(formatParams(paramsAt(s,"live",t+800).observed),"");
 assert.equal(formatParams(paramsAt(s,"live",t+801).configured),"6.2 Astra · max");
 assert.deepEqual(paramsAt(s,"offline",t),{configured:null,launch:null,observed:null});
 assert.equal(paramsAt(input({state:"paused"}),"live",t).observed,null);
});
test("no untrusted arbitrary model strings, stale stage or foreign withdrawn scope",()=>{
 const hidden=input({source:"unavailable"});assert.equal(hidden.models,null);assert.equal(hidden.turn,null);
 const bad=input({turn:{number:1,stage:"verifying",text:"private"},
   model_params:{configured:{model:"private-identifier",effort:"unknown-custom-effort"},observed:{model:"__proto__",effort:null}}});
 assert.equal(bad.turn,null);assert.deepEqual(paramsAt(bad,"live",t),{configured:null,launch:null,observed:null});
});

test("not reported fields, empty rows and missing separators do not appear",()=>{
 const p=paramsAt(input(),"live",t);
 assert.deepEqual(modelLabels(p),{
   detail:"配置：6.2 Astra · max　｜　本轮报告：匿名本机 B",seat:"本轮报告：匿名本机 B"
 });
 assert.deepEqual(modelLabels(paramsAt(input(),"live",t+800)),{
   detail:"配置：6.2 Astra · max",seat:"配置：6.2 Astra · max"
 });
 assert.deepEqual(modelLabels(paramsAt(input({model_params:null}),"live",t)),{detail:"",seat:""});
 assert.equal(formatParams({model:null,effort:"medium"}),"档位 medium");
 assert.equal(formatParams({model:null,effort:null}),"");
});
test("confirmed startup survives missing current turns, and preserves distinct reports",()=>{
 const cfg={model:"gpt-6.2-astra",effort:"max"};
 const launch={...cfg,at:iso(0)};
 const known=input({model_params:{configured:cfg,launch,observed:{model:"gpt-6.2-astra",effort:null,at:iso(0),expires_at:iso(800)}}});
 assert.deepEqual(modelLabels(paramsAt(known,"live",t)),{
   detail:"启动：6.2 Astra · max",seat:"启动：6.2 Astra · max"
 });
 assert.equal(modelLabels(paramsAt(known,"live",t+4000)).detail,"启动：6.2 Astra · max");
 assert.equal(modelLabels(paramsAt(known,"offline",t)).detail,"");
 const rerouted=input({model_params:{configured:cfg,launch,observed:{model:"local-fixture-b",effort:null,at:iso(0),expires_at:iso(800)}}});
 assert.deepEqual(modelLabels(paramsAt(rerouted,"live",t)),{
   detail:"启动：6.2 Astra · max　｜　本轮报告：匿名本机 B",seat:"本轮报告：匿名本机 B"
 });
 const partial=input({model_params:{configured:cfg,launch:{model:cfg.model,effort:null}}});
 assert.equal(modelLabels(paramsAt(partial,"live",t)).detail,"配置：6.2 Astra · max　｜　启动：6.2 Astra");
});

test("persistent configuration, ultra launch and incomplete turn receipts stay independent",()=>{
 const configured={model:"gpt-6.3-astra",effort:"persistent"};
 const only=input({state:"unknown",model_params:{configured}});
 assert.deepEqual(paramsAt(only,"live",t),{configured:{model:"6.3 Astra",effort:"persistent"},launch:null,observed:null});
 assert.equal(modelLabels(paramsAt(only,"live",t)).detail,"配置：6.3 Astra · persistent");
 const launch={...configured,effort:"ultra",at:iso(0)};
 const observed={model:"local-fixture-b",effort:null,at:iso(0),expires_at:iso(800)};
 const row=input({model_params:{configured,launch,observed}});
 const both="配置：6.3 Astra · persistent　｜　启动：6.3 Astra · ultra";
 assert.deepEqual(modelLabels(paramsAt(row,"live",t)),{
   detail:both+"　｜　本轮报告：匿名本机 B",seat:"本轮报告：匿名本机 B"
 });
 const turn=input({model_params:{configured,launch,observed:{...observed,model:"gpt-6.3-astra",effort:"max"}}});
 assert.equal(modelLabels(paramsAt(turn,"live",t)).detail,both+"　｜　本轮报告：6.3 Astra · max");
 assert.equal(modelLabels(paramsAt(row,"live",t+800)).detail,both);
 assert.equal(modelLabels(paramsAt(row,"offline",t)).detail,"");
});
test("persistent configuration appears without implying a live launch or turn",()=>{
 const cfg={model:"gpt-6.3-astra",effort:"persistent"};
 const row=input({model_params:{configured:cfg}});
 assert.deepEqual(modelLabels(paramsAt(row,"live",t)),{
   detail:"配置：6.3 Astra · persistent",seat:"配置：6.3 Astra · persistent"
 });
 const launched=input({model_params:{configured:cfg,launch:{...cfg,at:iso(0)}}});
 assert.equal(modelLabels(paramsAt(launched,"live",t)).detail,"启动：6.3 Astra · persistent");
 assert.equal(modelLabels(paramsAt(launched,"offline",t)).seat,"");
});

test("reference-only training never looks like a promotion or active work",()=>{
  const seats=Array.from({length:6},(_,i)=>({id:i+1,source:"unavailable"}));
  const phase="verified_reference_only";
  const workspace={schema:"ieh.frontend.modes/v1",goal:{},observed_at_ms:t,
    training_view_source:"auto",training_phase:phase,training_auto:{
      phase,runner_state:"present",active_work_confirmed:false,
      isolated_catalog_confirmed:true,isolated_active_count:0}};
  const read=()=>normalize({schema:"ieh.seats/v1",cursor:"s.1.0",seats,workspace}).workspace;
  assert.equal(read().training,phase);
  assert.equal(read().trainingAdvice,0);
  workspace.training_auto.active_work_confirmed=true;
  assert.equal(read().training,null);
  assert.equal(read().trainingAdvice,null);
});
