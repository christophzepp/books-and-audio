/* NVMe-only views. The scheduler performs each media check in its permitted window. */
window.BAseries22 = async function (root, call) {
  'use strict';
  let view='issues', page=0, query='', data;
  const labels={listenarr:'Listenarr',tidarr:'Listenarr–Tidarr',readarr:'Readarr',
    bookshelf:'Bookshelf',chaptarr:'Chaptarr',shelfmark:'Shelfmark',readmeabook:'ReadMeABook',local:'Lokaler Eingang'};
  const names={pending:'Vorgemerkt',waiting:'Wartet auf Import',conflict:'Prüfung nötig',moving:'Umzug läuft',
    verifying:'Nachprüfung',aligned:'Geprüft',approved:'Freigegeben',preview:'Vorschau'};
  const el=(parent,tag,text='',css='')=>{
    const node=document.createElement(tag);
    if(css) node.className=css;
    node.textContent=text;
    parent.append(node);
    return node;
  };
  const block=(parent,css='')=>el(parent,'div','',css);
  const hint=(parent,text)=>el(parent,'p',text,'help');
  const buttons=parent=>block(parent,'card-actions');
  const date=v=>v?new Date(v*1000).toLocaleString('de-DE'):'–';
  function button(parent,title,fn,css='secondary') {
    const b=el(parent,'button',title,css);
    b.type='button';
    b.onclick=async()=>{
      b.disabled=true;
      try{await fn();}catch(e){el(parent,'p',e.message||'Aktion fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{b.disabled=false;}
    };
    return b;
  }
  function field(parent,title,value,options) {
    const label=el(parent,'label',title);
    const input=el(label,options?'select':'input');
    if(options) for(const [key,text] of Object.entries(options)) el(input,'option',text).value=key;
    input.value=value??'';
    return input;
  }
  function details(parent,title,css='podcast-settings'){
    const box=el(parent,'details','',css);
    el(box,'summary',title);
    return box;
  }
  function edit(parent) {
    const cfg=data.config;
    const section=details(parent,'Benennung, Reihenregeln und Quellen','panel podcast-settings');
    const template=field(section,'Standardvorlage',cfg.template);
    hint(section,'{Reihe}/[Staffel {Staffel:02}/]Folge {Nr:03} - {Titel} · Weitere Felder sind {Jahr}, {Ausgabe} und {Format}. Die Ziffer nach der Null steuert die Mindestbreite.');
    const limits=block(section,'schedule-fields');
    const limit=field(limits,'Titel pro Lauf',cfg.limit);
    const quiet=field(limits,'Ruhezeit für Dateiimporte in Sekunden',cfg.quiet);
    limit.type=quiet.type='number';
    const start=field(limits,'Optionaler Beginn',cfg.start), end=field(limits,'Optionales Ende',cfg.end);
    start.type=end.type='time';
    hint(section,'Ohne eigene Uhrzeiten gilt die allgemeine Medienwartung. Neue Importe sind zusätzlich auf bereits laufenden Platten möglich. Eigene Zeiten schränken beides weiter ein.');
    const cleanup=field(limits,'Nach bestätigtem Umzug',String(cfg.cleanup),
      {true:'Leere, ungenutzte Ordner entfernen',false:'Alle bisherigen Ordner behalten'});
    const rules=details(section,'Reihen und Aliase ('+cfg.rules.length+')'), editors=new Map();
    function addRule(row) {
      const area=block(rules,'review-card'), grid=block(area,'schedule-fields');
      const fields={};
      for(const [key,label] of Object.entries({name:'Bestätigter Reihenname',id:'Serien-ID (ASIN)',aliases:'Aliase, mit | trennen',
        folder:'Verbindlicher Reihenordner',edition:'Lesung oder Ausgabe',season:'Ersatzstaffel',template:'Eigene Vorlage'})){
        fields[key]=field(grid,label,key==='aliases'?row.aliases?.join(' | '):row[key]);
      }
      editors.set(area,fields);
      button(area,'Regel entfernen',()=>{editors.delete(area);area.remove();},'quiet danger');
    }
    cfg.rules.forEach(addRule);
    button(rules,'Reihenregel ergänzen',()=>addRule({}));
    const sources=details(section,'Eingänge und Bearbeitungsart');
    hint(sources,'Alle Ziele liegen in der Hörspielbibliothek. Die automatische Verarbeitung gilt nur für bestätigte Quellen und eindeutige neue Fälle. Ein externer Eingang benötigt den passenden schreibgeschützten Server-Mount.');
    const specs={};
    for(const [name,spec] of Object.entries(cfg.sources)) {
      const box=details(sources,labels[name]), grid=block(box,'schedule-fields');
      const mode=field(grid,'Bearbeitung',spec.mode,{off:'Aus',review:'Freigabe erforderlich',active:'Eindeutige Importe automatisch'});
      const prefix=field(grid,'Pfad im Quellcontainer',name==='listenarr'?'/audio-dramas':spec.prefix);
      prefix.disabled=name==='listenarr'||name==='readmeabook';
      const intake=field(grid,'Eingang',spec.intake,{library:'Bibliothek · Hardlinks',external:'Separater Eingang · geprüfte Kopie'});
      intake.disabled=prefix.disabled;
      if(name!=='listenarr'&&name!=='readmeabook')hint(box,'Webhook /imports/'+name+' · Bibliothek .series-import/'+name+' · Extern /series-intake/'+name);
      specs[name]=()=>({mode:mode.value,prefix:prefix.disabled?spec.prefix:prefix.value,intake:intake.value});
    }
    const config=()=>({template:template.value,start:start.value,end:end.value,limit:Number(limit.value),quiet:Number(quiet.value),cleanup:cleanup.value==='true',
      sources:Object.fromEntries(Object.entries(specs).map(([k,read])=>[k,read()])),
      rules:[...editors.values()].map(rule=>Object.fromEntries(Object.entries(rule).map(([k,f])=>
        [k,k==='aliases'?f.value.split('|').map(v=>v.trim()).filter(Boolean):f.value])))});
    const sample=details(section,'Vorlage an einem Beispiel testen');
    const grid=block(sample,'schedule-fields'), inputs={};
    for(const [k,[label,value]] of Object.entries({series:['Reihe','Benjamin Blümchen'],title:['Titel','Benjamin als Wetterelefant'],
      seriesNumber:['Folge','1'],season:['Staffel',''],edition:['Ausgabe',''],year:['Jahr',''],format:['Format','MP3']})) {
      inputs[k]=field(grid,label,value);
    }
    const out=el(sample,'p','','notice');
    out.hidden=true;
    button(sample,'Vorschau berechnen',async()=>{
      out.hidden=true;
      const result=await call('preview',{config:config(),...Object.fromEntries(Object.entries(inputs).map(([k,f])=>[k,f.value]))});
      out.textContent=result.target;
      out.hidden=false;
    });
    button(buttons(section),'Einstellungen speichern',async()=>{
      await call('configure',{version:data.version,config:config()});
      await refresh('Regeln gespeichert. Geänderte Ziele erfordern eine neue Vorschau.');
    },'primary');
  }
  function splitEditor(parent,args,detail){
    const body=details(parent,'Kapitelgruppen einzeln zuordnen');
    hint(body,'Die Quelldateien bleiben erhalten. Jede Fassung benötigt einen eigenen Zielordner. Mehrere CDs derselben Fassung können ein Ziel teilen.');
    const editors=detail.variants.map(group=>{
      const part=block(body,'review-file');
      el(part,'strong',group.folder+' · '+group.format.toUpperCase()+' · '+group.files.length+' Kapitel');
      const grid=block(part,'schedule-fields');
      const title=field(grid,'Titel',detail.book.title), number=field(grid,'Folge',detail.book.seriesNumber);
      const season=field(grid,'Staffel',detail.book.seasonNumber||detail.book.season);
      const edition=field(grid,'Fassung',group.format.toUpperCase());
      return ()=>({id:group.id,title:title.value,number:number.value,edition:edition.value,season:season.value});
    });
    const label=el(body,'label','','checkbox-label'), art=el(label,'input');
    art.type='checkbox';el(label,'span','Gemeinsame Cover in alle passenden Zielordner übernehmen');
    const result=block(body);
    body.oninput=()=>result.replaceChildren();
    button(body,'Aufteilung prüfen',async()=>{
      result.replaceChildren();
      const p={...args,parts:editors.map(f=>f()),art:art.checked};
      const preview=await call('splitPreview',p);
      for(const [path,files] of Object.entries(preview.targets)){
        el(result,'strong',path);
        for(const file of files)hint(result,file);
      }
      for(const item of preview.leftovers)hint(result,item.reason+' · '+item.path);
      button(result,'Angezeigte Aufteilung für die Wartung freigeben',async()=>{
        await call('splitConfirm',{...p,token:preview.token});
        await refresh('Aufteilung für die Wartung bestätigt.');
      },'primary');
    });
  }
  function item(parent,row){
    const wrapper=block(parent,'review-card'), args={id:row.id,stamp:row.stamp};
    const head=block(wrapper,'card-heading');
    const text=block(head,'issue-copy');
    el(text,'small',row.series||'Ohne Reihe','muted');
    el(text,'h3',row.title);
    el(head,'span',names[row.state]||row.state,'badge '+(row.state==='conflict'?'warning':'good'));
    hint(wrapper,row.reason+' · '+(row.fileCount??'–')+' Dateien · Regelstand '+row.version);
    const paths=el(wrapper,'dl','','folder-paths');
    el(paths,'dt','Quelle');el(paths,'dd',row.source);
    el(paths,'dt','Ziel');el(paths,'dd',row.target||'Noch offen');
    for(const rest of row.leftovers||[]){el(paths,'dt',rest.reason);el(paths,'dd',rest.path);}
    if(row.state==='conflict')hint(wrapper,'Erstmals am '+date(row.first)+' · Zuletzt am '+date(row.last));
    const actions=buttons(wrapper), result=block(wrapper);
    button(actions,'Dateien und Fassungen',async()=>{
      const detail=await call('detail',args);
      result.replaceChildren();
      for(const variant of detail.variants){
        const files=details(result,variant.folder+' · '+variant.format.toUpperCase()+' · '+variant.files.length+' Kapitel');
        for(const f of variant.files)hint(files,f);
      }
      if(detail.variants.length>1){
        if(detail.canSplit)splitEditor(result,args,detail);
        else if(row.state==='conflict'&&/^\d+$/.test(row.id))hint(result,'Die Gruppen sind bereits unter einer Listenarr-Kennung registriert. Vor einer Trennung muss Listenarr den Kapiteln die richtigen Titel zuweisen.');
      }
      const all=details(result,'Alle erfassten Dateien ('+detail.files.length+')');
      for(const file of detail.files)hint(all,file);
      if(!detail.files.length)hint(result,'Bisher liegt nur der Katalogeintrag vor.');
    });
    if(row.state==='moving') return;
    button(actions,'Ziel prüfen',async()=>{await call('retry',args);await refresh('Prüfung vorgemerkt.');});
    if(row.decision)button(actions,'Ausnahme zurücknehmen',async()=>{await call('undo',args);await refresh('Die Regel wurde entfernt. Bereits verschobene Dateien bleiben erhalten.');});
    if(row.state==='conflict'||row.state==='preview'){
      button(actions,'Ausnahme bearbeiten',()=>{
        result.replaceChildren();
        const grid=block(result,'schedule-fields');
        const mode=field(grid,'Entscheidung',row.decision?.mode||'assign',
          {assign:'Folge zuweisen',special:'Als Sonderfolge führen',unnumbered:'Ohne Nummer führen',keep:'Pfad behalten'});
        const number=field(grid,'Folge, z. B. 7,5 oder 7-8',row.decision?.number);
        const season=field(grid,'Staffel',row.decision?.season);
        const edition=field(grid,'Lesung oder Ausgabe',row.decision?.edition);
        const preview=block(result);
        button(result,'Ziel vorschauen',async()=>{
          preview.replaceChildren();
          const payload={...args,mode:mode.value,number:number.value,season:season.value,edition:edition.value};
          const proposal=await call('propose',payload);
          el(preview,'p',proposal.target,'notice');
          button(preview,'Für diesen Eintrag bestätigen',async()=>{
            await call('decide',{...payload,token:proposal.token});
            await refresh('Ausnahme gespeichert. Eine Verschiebung benötigt noch die Sammelfreigabe.');
          },'primary');
        });
        grid.oninput=()=>preview.replaceChildren();
      });
      for(const chapters of [false,true])button(actions,chapters?'KI zu Kapiteln':'KI zur Zuordnung',async()=>{
        const suggestion=await call('suggest',{...args,chapters});
        el(result,'p',suggestion.reason,'notice');
      },'quiet');
    }
  }
  async function refresh(success){
    data=await call('status',{view,page,query});
    root.replaceChildren();
    if(success)el(root,'p',success,'notice');
    const summary=block(root,'panel'), head=block(summary,'panel-head');
    el(head,'h2',data.enabled?'Hörspielsortierung aktiv':'Hörspielsortierung pausiert');
    button(head,'Zeitplan ändern',()=>document.querySelector('.nav-item[data-page="schedule"]')?.click());
    hint(summary,'Katalogintervall '+data.interval+' s · Letzter Lauf '+date(data.summary.checked_at)+' · '+(data.baseline?'Erstprüfung abgeschlossen':'Erstprüfung läuft im Wartungsfenster'));
    hint(summary,'Bibliotheksprüfung · '+(data.libraries.join(' · ')||'Kein Katalog eingerichtet'));
    if(data.summary.status==='error')el(summary,'p','Letzter Lauf fehlgeschlagen · '+(data.summary.message||'Protokoll prüfen'),'notice error');
    const metrics=block(summary,'metrics');
    for(const name of ['aligned','pending','conflict','preview']){
      const box=block(metrics,'metric');el(box,'span',names[name]);el(box,'strong',String(data.counts[name]||0));
    }
    const progress=details(summary,'Bestand nach Reihe');
    for(const [name,counts] of Object.entries(data.progress)){
      el(progress,'strong',name);hint(progress,Object.entries(counts).map(([k,v])=>v+' '+names[k]).join(' · '));
    }
    edit(root);
    const section=block(root,'panel'), nav=block(section,'list-tools');
    const tab=field(nav,'Ansicht',view,{issues:'Ausnahmen und Restdateien',preview:'Sammelvorschau',decisions:'Gespeicherte Ausnahmen',all:'Gesamter Bestand'});
    tab.onchange=async()=>{page=0;view=tab.value;query='';try{await refresh();}catch(e){hint(section,e.message);}};
    const search=field(nav,'Reihe oder Titel',query);
    button(nav,'Suchen',async()=>{page=0;query=search.value;await refresh();});
    button(nav,'Aktualisieren',()=>refresh(),'quiet');
    const pager=buttons(section);
    if(page>0)button(pager,'Zurück',async()=>{page--;await refresh();});
    hint(pager,data.total+' Einträge · Seite '+(page+1));
    if((page+1)*50<data.total)button(pager,'Weiter',async()=>{page++;await refresh();});
    if(view==='preview'&&data.counts.preview){
      hint(section,'Die Freigabe umfasst alle Seiten. Geänderte Quellen und Ziele werden zurückgestellt.');
      const approve=button(section,'Alle '+data.counts.preview+' eindeutigen Ziele freigeben',async()=>{
        if(!window.confirm('Alle '+data.counts.preview+' angezeigten Zuordnungen im Wartungsfenster ausführen?'))return;
        await call('approve',{approval:data.approval});
        await refresh('Sammelfreigabe gespeichert.');
      },'primary');
      approve.disabled=!data.baseline||Boolean(query);
    }
    const list=block(section,'review-list');
    for(const row of data.entries)item(list,row);
    const history=details(root,'Letzte Aktionen','panel podcast-settings');
    for(const [stamp,action,entry] of data.history)hint(history,date(stamp)+' · '+action+' · '+entry);
  }
  await refresh();
};
