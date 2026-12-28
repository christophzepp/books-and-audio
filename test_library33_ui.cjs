const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
let JSDOM;
try { ({JSDOM}=require("jsdom")); }
catch (e) { if (e.code!=="MODULE_NOT_FOUND") throw e; }

(JSDOM?test:test.skip)("Bereits belegte Dateien zeigen den Nachweis und bleiben von der Vorschau ausgeschlossen",async t=>{
  const dom = new JSDOM("<main></main>",{runScripts:"outside-only"});
  t.after(()=>dom.window.close());
  const win = dom.window;
  const root = win.document.querySelector("main");
  win.eval(fs.readFileSync(path.join(__dirname,"admin_static","ownmedia31.js"),"utf8"));
  const add = (p,tag,text="")=>{
    const child = win.document.createElement(tag); child.textContent=text; p.appendChild(child); return child;
  };
  const button = (p,text,handler)=>{
    const node=add(p,"button",text);node.onclick=handler;return node;
  };
  const helpers={add,button,block:p=>add(p,"div"),note:(p,s)=>add(p,"p",s)};
  const calls=[];
  const call=async (action,data)=>{
    calls.push(action);
    if(action==="delivery_library32") return {limit:2,rows:[
      {token:"a",origin:"subsonic",reserved:true,state:"ready",original33:"1".repeat(64),title:"Test A"},
      {token:"b",origin:"subsonic",title:"Test B"}
    ]};
    assert.equal(action,"delivery_preview");
    assert.deepEqual([...data.library32],["b"]);
    return {folder:"Staging",titles:["Test B"],size:10};
  };
  win.confirm=()=>false;
  win.BAownmedia31(root,call,"lucida",{id:"hit"},"batch",helpers);
  await root.querySelectorAll("button")[1].onclick();
  const inputs = root.querySelectorAll("input");
  assert.ok(root.textContent.includes("Übernommen"));
  assert.ok(root.textContent.includes("1".repeat(64)));
  assert.equal(inputs[0].disabled,true);
  inputs[0].checked=inputs[1].checked=true;
  await root.querySelectorAll("button")[2].onclick();
  assert.equal(inputs[0].disabled,true);
  assert.equal(inputs[1].disabled,false);
  assert.deepEqual(calls,["delivery_library32","delivery_preview"]);
});
