"use strict";
const {test}=require("node:test"),assert=require("node:assert/strict");
const {normalize,checkpointAt,seatClock,isWorking,paramsAt}=require("../seats.js");
const now=1797000000000;
const iso=t=>new Date(t).toISOString();
function frame(phase="working",change={}){
  const seats=Array.from({length:6},(_,i)=>({id:i+1,source:"unavailable"}));
  const running=phase==="working",since=now-2000,expiry=now+2700;
  seats[0]={id:1,source:"registered",state:running?"working":"waiting",observed_at:iso(running?since:now),expires_at:iso(expiry),
    external:{note:"外置开工回执",receipt:running?{source:"external_pull",kind:"STARTED",round:"1",at_ms:since}:null,
      checkpoint:{phase,since_ms:since,valid_until_ms:expiry,round:"1",...change}}};
  return {schema:"ieh.seats/v1",seats,cursor:"anonymous-epoch",
    workspace:{schema:"ieh.frontend.modes/v1",goal:{phase:"active"},observed_at_ms:now,
      seat_checkpoint_schema:"ieh.frontend.seat-checkpoint/v1"}};
}
test("case-specific wall clocks start only at the trusted current checkpoint",()=>{
  for(const [key,caption] of [["working","开工已过"],["queued","入队已过"],["claimed","领取已过"]]){
     const s=normalize(frame(key)).seats[0];
     assert.equal(checkpointAt(s,"live",now).phase,key);
     assert.deepEqual(seatClock(s,"live",now+1000,true),{caption,elapsed:3000,since:now-2000});
     assert.equal(isWorking(s,"live",now),key==="working");
     assert.equal(seatClock(s,"offline",now,true).elapsed,null);
  }
});
test("a connected page cannot extend a receipt or clock past a real deadline",()=>{
  const s=normalize(frame()).seats[0];
  assert.equal(checkpointAt(s,"live",now+2700).phase,"stale_receipt");
  assert.equal(seatClock(s,"live",now+2700,true).elapsed,null);
  assert.equal(isWorking(s,"live",now+2700),false);
});
test("reject a self-reported work state, fake future time, foreign round and private additions",()=>{
  const bogus=[frame("working",{round:"2"}),frame("working",{since_ms:now+1}),
               frame("working",{valid_until_ms:now+5500}),frame("working",{extra:"private-path"})];
  const noReceipt=frame();noReceipt.seats[0].external.receipt=null;bogus.push(noReceipt);
  const bad=frame();bad.seats[0].external.receipt.source="unverified-worker";bogus.push(bad);
  for(const f of bogus){
     f.seats[0].model_params={observed:{model:"gpt-6.2-sol",effort:"max",at:iso(now-2000),expires_at:iso(now+2500)}};
     const s=normalize(f).seats[0];
     assert.equal(checkpointAt(s,"live",now).phase,"unconfirmed");
     assert.equal(isWorking(s,"live",now),false);
     assert.equal(paramsAt(s,"live",now).observed,null);
     assert.equal(seatClock(s,"live",now,true).elapsed,null);
  }
});
test("legacy seat views remain backward compatible; no withdrawn metadata reused",()=>{
  const f=frame();delete f.workspace;
  assert.equal(normalize(f).seats[0].checkpoint,null);
  const bad=frame();bad.seats[0].source="unavailable";
  assert.equal(normalize(bad).seats[0].checkpoint.phase,"source_unavailable");
  assert.equal(isWorking(normalize(bad).seats[0],"live",now),false);
});
