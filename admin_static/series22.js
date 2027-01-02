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
  function catalog(section,state,message=''){
    const {services,config:cfg,revision}=state;
    const titles=Object.fromEntries(services.map(s=>[s.id,s.label]));
    const chosen=id=>id===cfg.leader||cfg.targets.includes(id)||cfg.guards[id]?.enabled;
    const active=services.filter(s=>chosen(s.id));
    const protectedNames=services.filter(s=>cfg.guards[s.id]?.enabled).map(s=>s.label);
    section.replaceChildren();
    el(section,'h2','Katalogabgleich und Wachstumsschutz');
    el(section,'strong',cfg.leader?(titles[cfg.leader]+' → '+(cfg.targets.map(id=>titles[id]).join(', ')||'Kein Ziel gewählt')):'Kein führender Katalog');
    hint(section,(protectedNames.length?'Schutz aktiv für '+protectedNames.join(', '):'Wachstumsschutz aus')+' · Letzte Prüfung '+date(state.last));
    const feedback=el(section,'p',message,'notice');
    feedback.setAttribute('role','status');
    feedback.hidden=!message;
    const body=block(section);
    let busy=false;
    async function send(action,payload,success){
      if(busy)return;
      busy=true;
      body.inert=true;
      feedback.hidden=false;
      feedback.className='notice';
      feedback.setAttribute('role','status');
      feedback.textContent='Kataloganfrage läuft …';
      try{
        const result=action?await call(action,{revision,...payload}):null;
        const updated=result?.catalog||(await call('status',{view,page,query})).catalog;
        if(!updated)throw new Error('Katalogstatus fehlt. Bitte neu laden.');
        catalog(section,updated,success);
      }catch(e){
        feedback.textContent=e.message||'Kataloganfrage fehlgeschlagen.';
        feedback.className='notice error';
        feedback.setAttribute('role','alert');
      }finally{
        body.inert=false;
        busy=false;
      }
    }
    const settings=details(body,'Führenden Katalog, Sync-Ziele und Schutz festlegen');
    settings.open=Boolean(services.length&&!active.length)||Boolean(window.BAhub74?.take('rules',settings));
    const grid=block(settings,'schedule-fields');
    const leader=field(grid,'Führender Katalog',cfg.leader,{'':'Keiner',...titles});
    const numbers=[];
    const invalidNumber=n=>!Number.isInteger(Number(n.value))||Number(n.value)<n.min||Number(n.value)>n.max;
    function number(parent,title,value,min,max){
      const input=field(parent,title,value);
      input.type='number';
      input.min=min;
      input.max=max;
      input.required=true;
      numbers.push(input);
      return input;
    }
    const interval=number(grid,'Intervall in Minuten',cfg.interval,5,1440);
    const batch=number(grid,'Max. Vorgänge pro Lauf',cfg.batch,1,100);
    hint(settings,'Der Abgleich ergänzt eindeutig fehlende Titel vom führenden Katalog in den gewählten Zielen. Den Schutz kannst du auch ohne Abgleich je Dienst einschalten.');
    hint(settings,'Der Schutz greift, sobald die Zahl neuer Titel oder das prozentuale Wachstum innerhalb von 24 Stunden die jeweilige Grenze erreicht. Auffällige Zugänge bleiben bis zur Klärung gesperrt.');
    hint(settings,'Nur an einem geschützten Arr-Ziel können nach zwei Prüfungen neue, nachweislich automatisch angelegte Titel entfernt werden. Sie müssen unüberwacht, ohne Dateien und in der Quelle unbekannt sein. Alle anderen Fälle werden nur zurückgehalten. Es werden keine Dateien gelöscht.');
    const rows=services.map(s=>{
      const row=block(settings,'record');
      el(row,'strong',s.label+(s.custom?' · Eigene Verbindung':''));
      const fields=block(row,'schedule-fields');
      const target=s.writable?field(fields,'Sync-Ziel',cfg.targets.includes(s.id)?'on':'off',{off:'Nein',on:'Ja'}):null;
      if(!target)hint(fields,'Nur lesbar · kein Sync-Ziel');
      const policy=cfg.guards[s.id]||{enabled:false,absolute:100,percent:20};
      const guard=field(fields,'Wachstumsschutz',policy.enabled?'on':'off',{off:'Aus',on:s.repair?'Ein · als Ziel mit Bereinigung':'Ein · nur sperren'});
      const absolute=number(fields,'Neue Titel (Anzahl)',policy.absolute,1,10000);
      const percent=number(fields,'Oder Wachstum in %',policy.percent,1,500);
      function sync(){
        if(target){
          target.disabled=!leader.value||leader.value===s.id;
          if(target.disabled)target.value='off';
        }
        absolute.disabled=percent.disabled=guard.value!=='on';
        if(absolute.disabled&&invalidNumber(absolute))absolute.value=policy.absolute;
        if(percent.disabled&&invalidNumber(percent))percent.value=policy.percent;
      }
      guard.onchange=sync;
      sync();
      return {id:s.id,target,sync,policy:()=>({enabled:guard.value==='on',absolute:Number(absolute.value),percent:Number(percent.value)})};
    });
    leader.onchange=()=>rows.forEach(row=>row.sync());
    const read=()=>({leader:leader.value,interval:Number(interval.value),batch:Number(batch.value),
      targets:rows.filter(r=>r.target?.value==='on'&&r.id!==leader.value&&leader.value).map(r=>r.id),
      guards:{...cfg.guards,...Object.fromEntries(rows.map(r=>[r.id,r.policy()]))}});
    const initial=JSON.stringify(read());
    const dirty=()=>JSON.stringify(read())!==initial;
    const saveBar=buttons(settings);
    button(saveBar,'Katalogregeln speichern',()=>{
      const invalid=numbers.find(invalidNumber);
      if(invalid){invalid.reportValidity();return;}
      const config=read();
      const repair=services.filter(s=>s.repair&&config.targets.includes(s.id)&&config.guards[s.id].enabled);
      if(repair.length&&!window.confirm('Automatische Bereinigung für '+repair.map(s=>s.label).join(', ')+' aktivieren? Nur geprüfte Katalogeinträge ohne Dateien können entfernt werden.'))return;
      return send('catalog_save',{config},'Regeln gespeichert. Prüfe nach einem Rollenwechsel die Vorschau und bestätige die offenen Referenzen.');
    },'primary');
    button(saveBar,'Änderungen verwerfen',()=>catalog(section,state),'quiet');
    const connection=details(body,'Eigene API-Verbindung einrichten');
    connection.open=!services.length;
    hint(connection,'Audiobookshelf und BookOrbit verwenden die aktiven Verbindungen. Für die folgenden Dienste kannst du eine eigene Adresse ohne Pfad und einen API-Schlüssel verschlüsselt speichern. Wähle den Dienst vorher als Quelle, Ziel und beim Schutz ab und speichere die Regeln.');
    const linkGrid=block(connection,'schedule-fields');
    const service=field(linkGrid,'Dienst','',{'':'Bitte wählen',listenarr:'Listenarr',chaptarr:'Chaptarr',readarr:'Readarr',bookshelf:'Bookshelf'});
    const url=field(linkGrid,'Dienstadresse',''),key=field(linkGrid,'API-Schlüssel','');
    url.type='url';url.placeholder='https://dienst:8789';
    key.type='password';key.autocomplete='new-password';key.maxLength=8192;
    connection.ontoggle=()=>{if(!connection.open)key.value='';};
    const linkBar=buttons(connection);
    const connect=button(linkBar,'Verbindung prüfen und speichern',()=>{
      if(!url.value.trim()||!key.value.trim())throw new Error('Bitte Dienstadresse und API-Schlüssel angeben.');
      if(titles[service.value]&&!window.confirm('Bisherigen Katalogzugang für '+titles[service.value]+' ersetzen?'))return;
      const payload={service:service.value,url:url.value.trim(),key:key.value.trim()};
      key.value='';
      return send('catalog_connect',payload,'Verbindung geprüft und verschlüsselt gespeichert.');
    });
    const disconnect=button(linkBar,'Eigene Verbindung entfernen',()=>{
      if(window.confirm('Eigene Verbindung für '+titles[service.value]+' entfernen? Eine vorhandene Standardverbindung wird wieder verwendet.'))
        return send('catalog_disconnect',{service:service.value},'Eigene Verbindung entfernt.');
    },'quiet danger');
    function linkState(){
      const locked=!service.value||chosen(service.value)||dirty();
      connect.disabled=disconnect.disabled=url.disabled=key.disabled=locked;
      disconnect.hidden=!services.some(s=>s.id===service.value&&s.custom);
    }
    service.onchange=()=>{url.value=key.value='';linkState();};
    const draft=window.BAhub74?.take('catalog',service);
    if(draft){
      service.value=draft.kind;service.onchange();
      if(!url.disabled)url.value=draft.url;
    }
    const unsaved=hint(body,'Speichere oder verwirf deine Änderungen, um die anderen Katalogaktionen zu verwenden.');
    if(active.length)hint(body,'Lade eine Vorschau und bestätige den Referenzbestand für jeden Dienst einzeln innerhalb einer Stunde. Danach läuft die Prüfung alle '+cfg.interval+' Minuten. Änderungen sind nur im freigegebenen Medienfenster möglich.');
    const controls=buttons(body),actions=[];
    if(active.length){
      actions.push(button(controls,'Katalogvorschau laden',()=>send('catalog_preview',{},'Vorschau geladen. Es wurden keine Kataloge geändert.')));
      actions.push(button(controls,cfg.targets.length?'Jetzt abgleichen':'Jetzt prüfen',()=>{
        if(window.confirm('Lauf mit den gespeicherten Regeln starten? Bestätigte Ziele können ergänzt und geschützte Arr-Ziele bereinigt werden. Dateien bleiben erhalten.'))
          return send('catalog_run',{},'Lauf beendet. Ergebnis je Dienst prüfen.');
      }));
    }
    actions.push(button(controls,'Katalogstatus aktualisieren',()=>send(null,{},''),'quiet'));
    for(const s of active){
      const row=block(body,'record');
      const role=s.id===cfg.leader?'Quelle':cfg.targets.includes(s.id)?'Sync-Ziel':'Nur Schutz';
      el(row,'h3',s.label+' · '+role);
      hint(row,'Bestand '+(s.count??'–')+' · Referenz '+(s.ready?s.baseline:'offen')+' · Geprüft '+date(s.checked));
      if(s.checked)hint(row,'Fehlend '+s.missing+' · Zurückgehalten '+s.blocked+' · Ergänzt '+s.added+' · Entfernt '+s.removed);
      if(s.comparison_pending)hint(row,'Ein vollständiger Vergleich mit der Quelle steht noch aus.');
      else if(s.missing&&!s.issue)hint(row,'Katalog erreichbar. Die Übernahme aller Titel ist noch nicht bestätigt.');
      if(s.issue)el(row,'p',s.issue,'notice');
      if(s.reason)hint(row,s.reason);
      if(s.samples?.length){
        const list=details(row,'Beispieltitel ('+s.samples.length+')');
        for(const sample of s.samples)hint(list,sample);
      }
      if(s.pending&&s.count!=null&&(s.id!==cfg.leader||s.count>0)){
        actions.push(button(row,s.label+' · Referenz bestätigen',()=>{
          if(window.confirm(s.label+' mit '+s.count+' Titeln als Referenz bestätigen? Damit akzeptierst du auch neue oder fehlende Titel. Die Referenz hebt die Wachstumssperre auf. Offene Zuordnungen werden erneut geprüft.'))
            return send('catalog_confirm',{service:s.id},'Referenz für '+s.label+' bestätigt.');
        }));
      }
    }
    function update(){
      const changed=dirty();
      unsaved.hidden=!changed;
      for(const action of actions)action.disabled=changed;
      linkState();
    }
    settings.oninput=settings.onchange=update;
    update();
    const events=details(body,'Katalogereignisse ('+state.events.length+')');
    for(const event of state.events)hint(events,[date(event.at),titles[event.service]||labels[event.service],event.message].filter(Boolean).join(' · '));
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
    const label=row.catalogueOnly&&row.state==='aligned'?'Katalogpfad bestätigt':names[row.state]||row.state;
    el(head,'span',label,'badge '+(row.state==='conflict'?'warning':'good'));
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
    hint(summary,'Sortierintervall '+data.interval+' s · Letzter Lauf '+date(data.summary.checked_at)+' · '+(data.baseline?'Erstprüfung abgeschlossen':'Erstprüfung läuft im Wartungsfenster'));
    hint(summary,'Bibliotheksprüfung · '+(data.libraries.join(' · ')||'Kein Katalog eingerichtet'));
    if(data.summary.status==='error')el(summary,'p','Letzter Lauf fehlgeschlagen · '+(data.summary.message||'Protokoll prüfen'),'notice error');
    const metrics=block(summary,'metrics');
    for(const name of ['aligned','pending','conflict','preview']){
      const box=block(metrics,'metric');el(box,'span',names[name]);el(box,'strong',String(data.counts[name]||0));
    }
    if(data.withoutFiles)hint(summary,'Listenarr meldet '+data.withoutFiles+' Einträge ohne Dateien. Die Ansicht „Ohne Dateien“ zeigt auch offene Zuordnungen.');
    if(data.numbering)button(summary,'Folgen und Lücken prüfen · '+data.numbering,async()=>{view='numbering';page=0;query='';await refresh();});
    const progress=details(summary,'Bestand nach Reihe');
    for(const [name,counts] of Object.entries(data.progress)){
      el(progress,'strong',name);hint(progress,Object.entries(counts).map(([k,v])=>v+' '+names[k]).join(' · '));
    }
    if(data.catalog)catalog(block(root,'panel'),data.catalog);
    edit(root);
    const section=block(root,'panel'), nav=block(section,'list-tools');
    const tab=field(nav,'Ansicht',view,{numbering:'Folgen und Lücken',issues:'Ausnahmen und Restdateien',withoutFiles:'Ohne Dateien',preview:'Sammelvorschau',decisions:'Gespeicherte Ausnahmen',all:'Gesamter Bestand'});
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
    if(view==='numbering'){
      hint(section,'Kataloghinweise aus dem letzten Abgleich. Bestätigte Ausnahmen gelten für die geprüfte Ausgabe und werden bei Änderungen erneut geprüft. Eine Lücke kann durch abweichende Zählung oder eine Sammelausgabe entstehen.');
      for(const row of data.entries){
        const line=block(list,'review-card');
        el(line,'strong',row.series+' · '+row.title);
        hint(line,row.reason);
        if(row.proof&&row.code){
          const result=block(line,'help');
          button(line,'Folgenhinweis mit KI prüfen',async()=>{
            if(!window.confirm('Diesen Hinweis mit den für die Folgenprüfung freigegebenen Daten bewerten lassen?'))return;
            const r=await call('numbering69',{proof:row.proof,confirmed:true});
            result.textContent=[r.model,r.text,r.cached?'Cachetreffer':''].filter(Boolean).join(' · ');
          });
        }
        button(line,'Reihe im Bestand öffnen',async()=>{view='all';page=0;query=row.series.split(' · ')[0];await refresh();});
      }
    }else for(const row of data.entries)item(list,row);
    const history=details(root,'Letzte Aktionen','panel podcast-settings');
    for(const [stamp,action,entry] of data.history)hint(history,date(stamp)+' · '+action+' · '+entry);
  }
  await refresh();
};
