const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
let JSDOM;
try { ({JSDOM}=require("jsdom")); }
catch (e) { if (e.code!=="MODULE_NOT_FOUND") throw e; }

(JSDOM?test:test.skip)("Eine Freigabe je fehlgeschlagenem Auftrag, ohne weitere Dateiübertragung",async t=>{
  const dom=new JSDOM("<main></main>",{runScripts:"outside-only"});
  t.after(()=>dom.window.close());
  const win=dom.window;
  const root=win.document.querySelector("main");
  win.eval(fs.readFileSync(path.join(__dirname,"admin_static","ownmedia31.js"),"utf8"));
  const add=(p,tag,text="")=>{
    const child=win.document.createElement(tag); child.textContent=text; p.appendChild(child);return child;
  };
  const button=(p,text,handler)=>{
    const node=add(p,"button",text);node.onclick=handler;return node;
  };
  const helpers={add,button,block:p=>add(p,"div"),note:(p,s)=>add(p,"p",s)};
  const calls=[];
  const ticket={job:"1".repeat(32),proof:"2".repeat(64),count:2,title:"Album <img> + 1"};
  const call=async (action,data)=>{
    calls.push(action);
    if(action==="delivery_library32") return {limit:2,rows:["a","b"].map(token=>({
      origin:"subsonic",reserved:true,state:"review",title:"Test "+token,token,release34:ticket
    }))};
    assert.equal(action,"delivery_release34");
    assert.equal(data.confirm,true);
    assert.deepEqual(data.release34,ticket);
    return {released:true};
  };
  const prompts=[];
  win.confirm=text=>{prompts.push(text);return prompts.length>1;};
  win.BAownmedia31(root,call,"lucida",{id:"hit"},"batch",helpers);
  await root.querySelectorAll("button")[1].onclick();
  const buttons=root.querySelectorAll("button");
  assert.equal(buttons.length,3);
  assert.match(buttons[2].textContent,/11111111/);
  assert.equal(root.querySelector("img"),null);
  await buttons[2].onclick();
  assert.match(prompts[0],/ganzen Auftrag mit 2 Titeln/);
  assert.deepEqual(calls,["delivery_library32"]);
  await buttons[2].onclick();
  await buttons[2].onclick();
  assert.deepEqual(calls,["delivery_library32","delivery_release34"]);
  assert.match(root.textContent,/Vormerkung aufgehoben/);
});
