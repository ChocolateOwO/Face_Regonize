// The CCTV camera list (src/cameraList.ts): one line per physical camera.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import ts from "typescript";

const src=readFileSync(new URL("../src/cameraList.ts",import.meta.url),"utf8");
const out=ts.transpileModule(src,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
const list={};new Function("require","exports",out)(n=>{throw Error(n);},list);

const cam=(deviceId,label,enabled=false)=>({deviceId,label,enabled});
const all=[cam("a","manny (Windows Virtual Camera)"),cam("b","FHD Camera (5986:1193)"),
 cam("c","Unity Video Capture"),cam("d","OBS Virtual Camera"),
 cam("hub:pc:FHD Camera","Hub · FHD Camera"),cam("hub:pc:manny","Hub · manny (Windows Virtual Camera)")];
const ids=new Set(all.map(d=>d.deviceId));
const shown=(a,i=ids,h="127.0.0.1")=>list.visibleCameras(a,i,h).map(d=>d.deviceId);

test("each camera once on the Hub's computer",()=>assert.deepEqual(shown(all),["a","b","d"]));
test("the twin is the same camera",()=>{
 assert.equal(list.hubTwin(all[1],all,"localhost").deviceId,"hub:pc:FHD Camera");
 assert.equal(list.hubTwin(all[3],all,"localhost"),undefined);
});
test("a ticked duplicate stays so it can be unticked",()=>{
 const ticked=all.map(d=>d.deviceId==="c"||d.deviceId==="hub:pc:FHD Camera"?{...d,enabled:true}:d);
 assert.deepEqual(shown(ticked),["a","c","d","hub:pc:FHD Camera"]);
});
test("a ticked Hub line is one line with the Hub closed too",()=>{
 const ticked=all.map(d=>d.deviceId==="hub:pc:FHD Camera"?{...d,enabled:true}:d);
 const closed=new Set([...ids].filter(x=>!x.startsWith("hub:")));
 assert.ok(!shown(ticked,closed).includes("b"));
 assert.ok(shown(ticked,closed).includes("hub:pc:FHD Camera"));
 assert.equal(list.localTwin(ticked[4],all,"localhost").deviceId,"b");
});
test("Hub line stays when this browser does not have the camera",()=>{
 const i=new Set([...ids].filter(x=>x!=="b"));
 assert.ok(shown(all,i).includes("hub:pc:FHD Camera"));
});
test("two cameras of one model are never merged",()=>{
 const two=[...all,cam("e","FHD Camera (5986:1193)")];
 assert.equal(list.hubTwin(two[1],two,"localhost"),undefined);
});
test("another computer: nothing is merged",()=>{
 assert.equal(shown(all,ids,"192.168.1.9").length,all.length);
 assert.equal(list.hubTwin(all[1],all,"192.168.1.9"),undefined);
});
