// A face box must move with its own face: faceFollow.ts on made-up grey pictures.
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import ts from "typescript";

const code=ts.transpileModule(readFileSync(new URL("../src/faceFollow.ts",import.meta.url),"utf8"),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
const exported={};
new Function("exports",code)(exported);
const {makePatch,follow}=exported;

// Two different "faces" (blocks of a fixed random pattern) on a flat grey wall.
function picture(a,b){
 const w=320,h=180,data=new Uint8Array(w*h).fill(90);
 for(const [[left,top],seed] of [[a,1],[b,2]]){
  if(left===null)continue;
  for(let j=0;j<48;j++)for(let i=0;i<48;i++)data[(top+j)*w+left+i]=(Math.imul(((i>>3)+31*(j>>3)+977*seed)**2,2654435761)>>>24);
 }
 return {data,w,h};
}
const box=([x,y])=>[x,y,x+48,y+48];

test("each box follows its own face",()=>{
 const before=picture([60,40],[200,90]),after=picture([81,31],[188,104]);
 assert.deepEqual(follow(after,makePatch(before,box([60,40])),[0,0]),[21,-9]);
 assert.deepEqual(follow(after,makePatch(before,box([200,90])),[0,0]),[-12,14]);
});

test("a face that left is reported as gone",()=>{
 const patch=makePatch(picture([60,40],[200,90]),box([60,40]));
 assert.equal(follow(picture([null,null],[200,90]),patch,[5,3]),null);
});

const {holdBoxes}=exported;
const held=(at,seen=1000)=>({bbox:box(at),label:"Ann",known:true,seen,named:seen,patch:makePatch(picture(at,[200,90]),box(at)),off:[0,0]});

test("a face that moved far takes over its own box instead of leaving a second one",()=>{
 const boxes=holdBoxes([held([40,40])],[{bbox:box([64,64]),status:"unknown"}],1100,picture([64,64],[200,90]),1);
 assert.equal(boxes.length,1);
 assert.deepEqual([boxes[0].label,boxes[0].bbox],["Ann",box([64,64])]); // 24 px on both ways: too little overlap with the old place
});

test("a missed face keeps its box only while it is still in the picture",()=>{
 assert.equal(holdBoxes([held([60,40])],[],1100,picture([70,40],[200,90]),1).length,1);
 assert.equal(holdBoxes([held([60,40])],[],1100,picture([null,null],[200,90]),1).length,0);
 assert.equal(holdBoxes([held([60,40])],[],1800,picture([70,40],[200,90]),1).length,0); // too long ago
});

test("a stranger in the place of someone who left does not get their name",()=>{
 const boxes=holdBoxes([held([60,40])],[{bbox:box([60,40]),status:"unknown"}],1100,picture([null,null],[60,40]),1);
 assert.deepEqual(boxes.map(b=>[b.label,b.known]),[["Unknown",false]]);
});

test("a name goes to one face only: the other one does not keep it",()=>{
 const both=picture([60,40],[200,90]),ann={...held([60,40]),patch:makePatch(both,box([60,40]))};
 const winner={bbox:box([200,90]),status:"matched",name:"Ann"};
 const labels=found=>holdBoxes([ann],found,1100,both,1).map(b=>[b.label,b.known]);
 assert.deepEqual(labels([{bbox:box([60,40]),status:"unknown"},winner]),[["Unknown",false],["Ann",true]]);
 const bob={...ann,label:"Bob"},loser={bbox:box([60,40]),status:"unknown",name_taken:true};
 assert.deepEqual(holdBoxes([bob],[loser,winner],1100,both,1).map(b=>b.label),["Unknown","Ann"]); // nor an older name
 assert.deepEqual(labels([winner]),[["Ann",true],["Unknown",false]]); // missed in this scan
 assert.deepEqual(holdBoxes([{...ann,label:"Red-Fox-1",known:false,named:0}],[{...winner,hide_name:true,codename:"Red-Fox-1"}],1100,both,1).map(b=>b.label),["Red-Fox-1","Unknown"]); // a codename too
 assert.deepEqual(labels([{bbox:box([60,40]),status:"unknown"}]),[["Ann",true]]); // nobody else has it: still held
});

test("a slow reply is matched from where the box was when the picture was taken",()=>{
 const ann={...held([40,40]),off:[60,0]}; // the face went on 60 px while the server worked
 assert.equal(holdBoxes([ann],[],1100,picture([44,40],[200,90]),1,[[4,0]]).length,1);
});

test("a box is not pulled over the edge of the picture",()=>{
 const patch=makePatch(picture([60,2],[200,90]),box([60,2])),at=follow(picture([null,null],[200,90]),patch,[0,-20]);
 assert.equal(at,null);
});

test("a small face far away is followed too",()=>{
 const small=(left,top)=>{const g=picture([null,null],[null,null]);for(let j=0;j<18;j++)for(let i=0;i<18;i++)g.data[(top+j)*320+left+i]=(Math.imul(((i>>1)+31*(j>>1))**2,2654435761)>>>24);return g;};
 for(let d=1;d<=15;d++)assert.deepEqual(follow(small(100+d,60+(d>>1)),makePatch(small(100,60),[100,60,118,78]),[0,0]),[d,d>>1]);
});

test("a fresh box starts from how far the face went on while the server worked",()=>{
 const ann={...held([40,40]),off:[60,0]};
 assert.deepEqual(holdBoxes([ann],[{bbox:box([44,40]),status:"matched",name:"Ann"}],1100,picture([44,40],[200,90]),1,[[4,0]])[0].off,[56,0]);
});

test("the station does not wait for an idle browser to encode a scan",()=>{
 const page=readFileSync(new URL("../src/pages/CameraNode.tsx",import.meta.url),"utf8");
 assert.doesNotMatch(page.slice(page.indexOf("function SingleCameraStation")),/\.toBlob\(/);
});

test("a box is taken off when its face is gone, and comes back with the face",()=>{
 const {track}=exported,ann=held([60,40]),empty=picture([null,null],[200,90]);
 assert.equal(track(empty,ann,1000),true); // one blurred picture must not make it blink
 assert.equal(track(empty,ann,1250),false);
 assert.deepEqual(ann.off,[0,0]);
 assert.equal(track(picture([64,40],[200,90]),ann,1300),true);
 assert.deepEqual(ann.off,[4,0]);
 assert.equal(track(empty,ann,1400),true); // counted from the new loss, not the old one
});

test("a name stays in the picture wherever its box moves",()=>{
 const {namePlace,shortName}=exported,w=1280,em=w/40;
 for(const wide of [40,700,1280])for(const left of [-50,0,600,1270]){
  const {x,y}=namePlace(left,2,wide,w);
  assert.ok(x>=0&&x+wide<=w&&y>=em,`${wide} ${left}`);
 }
 assert.equal(namePlace(300,200,40,w).x,300);
 assert.equal(shortName("Jo"),"Jo");
 assert.equal(Array.from(shortName("W".repeat(200))).length,40); // 40 em at 1 em a letter: the whole picture
});

test("a Hub picture that stands still is not scanned",()=>{
 const page=readFileSync(new URL("../src/pages/CameraNode.tsx",import.meta.url),"utf8");
 assert.match(page,/async function scanOnce\(save: boolean\) \{\s+if \(freshRef\.current && !freshRef\.current\(\)\) return;/);
});
