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
  for(let j=0;j<48;j++)for(let i=0;i<48;i++)data[(top+j)*w+left+i]=(Math.imul((i>>3)+31*(j>>3)+977*seed,2654435761)>>>24);
 }
 return {data,w,h};
}
const box=([x,y])=>[x,y,x+48,y+48];

test("each box follows its own face",()=>{
 const before=picture([60,40],[200,90]),after=picture([81,31],[188,104]);
 assert.deepEqual(follow(after,makePatch(before,box([60,40])),[0,0]),[21,-9]);
 assert.deepEqual(follow(after,makePatch(before,box([200,90])),[0,0]),[-12,14]);
});

test("a face that left keeps the box where it last was",()=>{
 const patch=makePatch(picture([60,40],[200,90]),box([60,40]));
 assert.deepEqual(follow(picture([null,null],[200,90]),patch,[5,3]),[5,3]);
});
