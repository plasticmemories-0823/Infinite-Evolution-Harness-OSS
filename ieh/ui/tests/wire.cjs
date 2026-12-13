"use strict";
const {test}=require("node:test"), assert=require("node:assert/strict");
const {normalize,stateAt,duration,fmt,SSE,tokenFrom}=require("../seats.js");
const t=Date.UTC(2026,10,3,4), iso=n=>new Date(n).toISOString();
const all=()=>({schema:"ieh.seats/v1",cursor:"c.1.0",seats:Array.from({length:6},(_,i)=>({id:i+1,source:"unavailable"}))});
const msg=(id,txt,at=t)=>({id,at:iso(at),text:txt});
function seat(withExtra={}){const a=all();a.seats[0]={id:1,source:"registered",state:"working",observed_at:iso(t),expires_at:iso(t+90000),goal:msg("g","具名目标"),work_time:{complete:true,confirmed_ms:9000,running_since:iso(t)},...withExtra};return normalize(a).seats[0];}
test("six fixed seats, strict snapshot and no data under an unregistered binding",()=>{
 const a=all();a.seats[4].latest_reply=msg("x","must not survive");assert.equal(normalize(a).seats[4].latest,null);
 assert.throws(()=>normalize({...a,seats:[a.seats[0],...a.seats.slice(0,5)]}));assert.throws(()=>normalize({...a,cursor:"bad\r\nx"}));
});
test("deny ungranted history / operator channel and never fabricate a user turn",()=>{
 const latest=msg("m2","real <b>result</b>\nsecond line");
 const x=seat({latest_reply:latest,history_visible:false,conversation:[{...msg("p","private"),role:"user",source:"operator"}]});assert.deepEqual(x.turns,[{...latest,role:"assistant"}]);
 const ok=msg("u","Explicit operator turn");const a=seat({latest_reply:latest,history_visible:true,conversation:[{...ok,role:"user",source:"operator"},{...msg("p","hidden"),role:"user",source:"outside"},{...latest,role:"assistant",source:"seat"},{...latest,role:"assistant",source:"seat"}]});
 assert.deepEqual(a.turns.map(m=>[m.id,m.role,m.text]),[["u","user",ok.text],["m2","assistant",latest.text]]);
});
test("client never inserts an old assistant turn after newer bounded user history",()=>{
 const x=seat({latest_reply:msg("before","old"),history_visible:true,conversation:[{...msg("new","later",t+2),role:"user",source:"operator"}]});
 assert.deepEqual(x.turns.map(v=>v.id),["new"]);
});
test("confirmed lease and active duration: no heartbeat inference and no interpolation under uncertainty",()=>{
 const s=seat();assert.equal(stateAt(s,"live",t+89999),"working");assert.equal(duration(s,"live",t+1500),10500);assert.equal(stateAt(s,"live",t+90000),"stale");assert.equal(duration(s,"live",t+90000),null);
 assert.equal(duration(s,"offline",t+2000),null);assert.equal(duration(s,"live",t-2000),null);
 assert.equal(duration(seat({state:"paused"}),"live",t+500),9000);assert.equal(duration(seat({work_time:{complete:false}}),"live",t+500),null);assert.equal(duration(seat({goal:null}),"live",t+500),null);assert.equal(duration(seat({work_time:{confirmed_ms:8000,complete:true,running_since:null}}),"live",t+500),null);
 assert.equal(fmt(360000000),"100:00:00");assert.equal(fmt(-1),"未知");
});
test("SSE framing across multibyte UTF-8 chunks, CRLF, comments, revoke and dedup",()=>{
 const values=[],p=new SSE((...a)=>values.push(a)),d=new TextDecoder("utf-8",{fatal:true});
 const b=new TextEncoder().encode("\uFEFF:ping\r\n\r\nevent: snapshot\r\nid: a\r\ndata: 工位\r\ndata: 4\r\n\r\nevent: revoked\ndata: {}\n\n"); for(const byte of b)p.push(d.decode(new Uint8Array([byte]),{stream:true}));
 assert.deepEqual(values,[["snapshot","a","工位\n4"],["revoked","","{}"]]);
});
test("private view URL is fragment-only",()=>{
 const t="abcdefgh1234_abcde-13";assert.equal(tokenFrom("#token="+t),t);assert.equal(tokenFrom("#"+t),t);assert.equal(tokenFrom("#bad\nkey"),"");assert.equal(tokenFrom("#token=x"),"");assert.equal(tokenFrom("?token="+t),"");
});
