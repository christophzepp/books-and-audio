/* Original arr-mcp catalog. All untrusted response text stays text. */
window.BAarr23=function(root,call,reload,mcp){
  'use strict';
  mcp=mcp||{};
  const el=(p,t,text='',css='')=>{const n=document.createElement(t);n.textContent=text;n.className=css;p.append(n);return n;};
  const card=el(root,'details','','panel podcast-settings');
  el(card,'summary','Medienserver und Downloadclients');
  const body=el(card,'div');
  let active=false, state;
  function button(p,label,fn,css='secondary'){
    const b=el(p,'button',label,css);b.type='button';
    b.onclick=async()=>{
      if(active)return;
      active=b.disabled=true;
      try{await fn();}catch(e){el(p,'p',e.message||'Anfrage fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{active=b.disabled=false;}
    };
    return b;
  }
  function field(p,label,value='',type='text'){
    const n=el(el(p,'label',label),type==='textarea'?'textarea':'input');
    if(type==='checkbox'){n.type=type;n.checked=!!value;}
    else{if(type!=='textarea')n.type=type;n.value=value;n.autocomplete='off';}
    return n;
  }
  function choice(p,label,items,value){
    const select=el(el(p,'label',label),'select');
    items.forEach(([k,text])=>{el(select,'option',text).value=k;});
    if(value!==undefined)select.value=value;
    return select;
  }
  const note=(p,msg)=>el(p,'p',msg,'help');
  const actions=p=>el(p,'div','','card-actions');
  const grid=p=>el(p,'div','','schedule-fields');
  const request=(action,data={})=>call('arr.'+action,{revision:state?.revision,...data});
  async function change(action,data){
    state=await request(action,data);
    draw();
  }
  function profile(box,item={}){
    box.replaceChildren();
    const traits=state.surface.services;
    const service=choice(box,'Dienst',Object.keys(traits).sort().map(k=>[k,k]),item.kind);
    const form=el(box,'div');
    service.disabled=!!item.kind && !item.suggestion;
    service.onchange=()=>{
      form.replaceChildren();
      const p=grid(form),kind=service.value,traitsFor=traits[kind], values={};
      const has=k=>traitsFor.fields.includes(k);
      if(traitsFor.multi){
        values.name=field(p,'Instanzname (optional)',item.name);values.name.disabled=!!item.kind && !item.suggestion;
      }
      values.url=field(p,'Adresse im Servernetz',item.url,'url');
      if(has('username'))values.username=field(p,'Benutzername',item.username);
      values.credential=field(p,(has('api_key')?'API-Schlüssel':'Passwort')+(item.credential?' · gespeichert':''),'','password');
      if(item.credential)values.clear=field(p,'Gespeicherte Zugangsdaten entfernen',false,'checkbox');
      values.source24=field(p,'Optionaler Schlüsselverweis',item.source24||'');
      values.source24.placeholder='env:NAME oder file:NAME';
      note(form,'Alternativ zur direkten Eingabe kann Books & Audio BA_MEDIA_NAME aus der Umgebung oder /run/secrets/BA_MEDIA_NAME verwenden. Nach einem Schlüsselwechsel das Zielprofil neu bestätigen.');
      if(has('default_user'))values.default_user=field(p,'Standardnutzer',item.default_user);
      if(has('allow_other_users'))values.allow_other_users=field(p,'Andere Nutzer einbeziehen',item.allow_other_users,'checkbox');
      if(has('allow_metadata_repair'))values.allow_metadata_repair=field(p,'Metadatenreparatur erlauben',item.allow_metadata_repair,'checkbox');
      values.timeout_ms=field(p,'Zeitlimit pro Anfrage (ms)',item.timeout_ms||10000,'number');
      if(!traitsFor.readOnly){
        values.level=choice(p,'Berechtigung',[['read','Lesen und Vorschau'],['write','Änderungen bestätigen'],['destructive','Auch Löschaktionen bestätigen']],
          item.permissions?.destructive?'destructive':item.permissions?.safe_write?'write':'read');
        values.grant=field(p,'Ich erlaube die gewählten Schreibrechte für diesen Dienst.',false,'checkbox');
      }
      const buttons=actions(form);
      const read=()=>({kind,...Object.fromEntries(Object.entries(values)
        .map(([k,n])=>[k,n.type==='checkbox'?n.checked:n.value]))});
      button(buttons,'Profil speichern',()=>change('save',read()),'primary');
      const test=el(form,'p');
      button(buttons,'Verbindung testen',async()=>{
        test.textContent='Verbindung wird geprüft …';
        const result=await request('connection',read());
        test.textContent=result.value?.[0]?.ok?'Verbindung hergestellt':'Zugang prüfen · '+(result.value?.[0]?.error?.kind||'Nicht erreichbar');
      });
      if(item.kind)button(buttons,'Abbrechen',()=>profile(box));
    };
    service.onchange();
  }
  function archive(host){
    const prefs=state.prefs;
    if(!prefs)return;
    const pane=el(host,'details');
    el(pane,'summary','Dienststatus, Verlauf und Bewertungen');
    note(pane,'Für Sonarr, Lidarr und Radarr funktioniert auch HTTP Basic mit dem Benutzernamen books und dem Ereignisschlüssel als Passwort.');
    const inputs=grid(pane),fields={};
    for(const [key,text] of [['history','Ereignisse und Wiedergaben lokal speichern'],['music','Musikereignisse von Plex erfassen'],
      ['ratings','Lokale IMDb-Datenbank abrufen'],['show_all','Alle Werkzeuge anzeigen'],
      ['cards','Interaktive Poster im MCP-Client anzeigen (Bilder von TMDB und TVDB)']]){
      fields[key]=field(inputs,text,prefs[key],'checkbox');
    }
    for(const [key,text] of [['days','Ereignisse in Tagen aufbewahren'],['sync_hours','Wiedergaben abgleichen in Stunden (0 für manuell)'],['imdb_days','IMDb aktualisieren in Tagen']]){
      fields[key]=field(inputs,text,prefs[key],'number');
    }
    note(pane,'Die automatische Aktualisierung läuft nur während der Wartung. IMDb lädt große Datensätze von datasets.imdbws.com. Mindestens 6 GiB freien Platz auf der NVMe einplanen.');
    const key=field(pane,prefs.hook_ready?'Webhook-Schlüssel ersetzen':'Webhook-Schlüssel','','password');
    fields.forget_key=field(pane,'Gespeicherten Webhook-Schlüssel entfernen',false,'checkbox');
    note(pane,'Für Sonarr, Lidarr, Radarr oder Jellyfin die Profilkennung an /api/media-events/ anhängen und den Schlüssel als Bearer-Token senden. Plex verwendet /api/media-events/plex/SCHLÜSSEL. Nur im geschützten Netz verwenden und Zugriffspfade in Proxy-Protokollen ausblenden.');
    const bar=actions(pane);
    button(bar,'Schlüssel erzeugen und kopieren',async()=>{
      key.value=Array.from(crypto.getRandomValues(new Uint8Array(32)),v=>v.toString(16).padStart(2,'0')).join('');
      await navigator.clipboard.writeText(key.value);
      note(pane,'Kopiert. Nach dem Speichern ist der Schlüssel nicht mehr abrufbar.');
    });
    button(bar,'Einstellungen speichern',()=>change('prefs',{hook_key:key.value,
      ...Object.fromEntries(Object.entries(fields).map(([k,f])=>[k,f.type==='checkbox'?f.checked:Number(f.value)]))}),'primary');
    if(!state.enabled)return;
    const results=el(pane,'div');
    const status=async()=>{
      const a=(await request('archive')).value;
      results.replaceChildren();
      const current=(await request('state')).prefs;
      for(const [task,row] of Object.entries(current.runs||{}))note(results,(task==='syncPlays'?'Wiedergaben':'IMDb')+' · '+row.status+' · '+new Date(row.at*1000).toLocaleString('de-DE'));
      for(const [service,at] of Object.entries(a.plays||{}))note(results,service+' · '+new Date(at).toLocaleString('de-DE'));
      if(a.ratings)for(const [k,v] of Object.entries(a.ratings))note(results,'IMDb · '+k+' · '+(v??'–'));
      if(!a.recent)return;
      el(results,'h4','Letzte Ereignisse · '+a.recent.total);
      for(const e of a.recent.items)note(results,[e.date||e.at,e.service,e.eventType||e.event,e.title||e.sourceTitle].filter(Boolean).join(' · '));
    };
    const refresh=async()=>{
      const stats=(await request('dashboard')).value;
      results.replaceChildren();
      note(results,'Aktualisiert um '+new Date().toLocaleTimeString('de-DE'));
      for(const [i,s] of stats.entries()){
        const cause=s.error?.kind||'Keine Antwort';
        const hint=/auth|key|forbid|401|403/i.test(cause)?'Zugang und Schlüssel prüfen.':
          /cert|tls/i.test(cause)?'Zertifikat und Hostnamen abgleichen.':'Adresse, Netzwerk und Dienststatus prüfen.';
        note(results,(s.service||state.profiles[i]?.id)+' · '+(s.ok?'Erreichbar':cause+' · '+(s.error?.remedy||hint)));
      }
    };
    button(bar,'Dienste prüfen',refresh);
    const auto=field(pane,'Bei geöffneter Ansicht regelmäßig prüfen',false,'checkbox');
    const every=field(pane,'Intervall in Sekunden',120,'number');every.min=30;every.max=3600;
    let timer;
    const next=async()=>{
      if(!pane.isConnected||!auto.checked)return;
      if(card.open&&pane.open&&!document.hidden&&!active){
        active=true;
        try{await refresh()}catch(e){results.replaceChildren();note(results,e.message)}finally{active=false}
      }
      if(auto.checked&&pane.isConnected)timer=setTimeout(next,1000*Math.min(3600,Math.max(30,Number(every.value)||120)));
    };
    auto.onchange=()=>{clearTimeout(timer);if(auto.checked)next()};
    if(prefs.history||prefs.ratings)button(bar,'Verlauf aktualisieren',status);
    if(prefs.history)button(bar,'Wiedergaben einlesen',async()=>{await request('syncPlays');await status();});
    if(prefs.ratings)button(bar,'IMDb laden',async()=>{await request('refreshRatings');await status();});
  }
  function explorer(host){
    const groups=[
      ['read','Abfragen',state.catalog.tools.filter(t=>!t.write)],
      ['preview','Änderungen prüfen',state.catalog.tools.filter(t=>t.write)],
      ['resource','Dokumentation und Ressourcen',state.catalog.resources],
      ['prompt','Gesprächsvorlagen',state.catalog.prompts]
    ].filter(x=>x[2].length);
    if(!groups.length)return;
    const group=choice(host,'Bereich',groups),pane=el(host,'div');
    group.onchange=()=>{
      pane.replaceChildren();
      const op=group.value, list=groups.find(g=>g[0]===op)[2];
      const id=t=>t.uri||t.name;
      const tool=choice(pane,'Werkzeug',list.map(t=>[id(t),id(t)+(t.destructive?' · mit Löschrechten':'')]));
      const controls=el(pane,'div');
      tool.onchange=()=>{
        controls.replaceChildren();
        const t=list.find(t=>id(t)===tool.value);
        note(controls,t.description||t.title||id(t));
        if(id(t)==='import_download')note(controls,'Bei Lidarr lässt sich eine unerkannte Datei dem bestätigten Album des Downloads zuordnen. Beispiel für mapping: [{"path":"01.flac","album_id":"123"}]. Zuerst den Eingang unter Musik prüfen. Der Worker übernimmt nur die angezeigten, von Lidarr bestätigten Titel über Arbeitskopien.');
        const values={},props=t.inputSchema?.properties||Object.fromEntries((t.arguments||[]).map(a=>[a.name,{...a,type:'string'}]));
        const inputs=grid(controls);
        for(const [name,opt] of Object.entries(props)){
          if(['confirm','dry_run'].includes(name))continue;
          const kind=opt.type||(opt.anyOf?.length?'union':'string');
          const label=name+(t.inputSchema?.required?.includes(name)||opt.required?' *':'');
          const items=kind==='boolean'?[true,false]:opt.enum;
          const node=Array.isArray(items)?choice(inputs,label,[['','–'],...items.map(v=>[String(v),String(v)])]):
              field(inputs,label,'',['integer','number'].includes(kind)?'number':['object','array'].includes(kind)?'textarea':'text');
          node.title=opt.description||'';
          if(kind==='array'||kind==='object')node.placeholder=kind==='array'?'[1, 2]':'{}';
          values[name]={kind,node};
        }
        const spec=el(controls,'details');el(spec,'summary','Felder und Beispiele');
        el(spec,'pre',JSON.stringify(props,null,2));
        const out=el(controls,'div'),buttons=actions(controls);
        let changed=0;
        controls.oninput=e=>{if(inputs.contains(e.target)){changed++;out.replaceChildren();}};
        button(buttons,op==='preview'?'Vorschau erstellen':'Abfragen',async()=>{
          out.replaceChildren();
          const name=id(t),args={},stamp=changed;
          for(const [key,{kind,node}] of Object.entries(values)){
            if(!node.value.trim())continue;
            if(kind==='union'){
              try{args[key]=JSON.parse(node.value);}catch{args[key]=node.value;}
            }else args[key]=['object','array','boolean','integer','number'].includes(kind)?JSON.parse(node.value):node.value;
          }
          const data={name,args};
          if(op==='read'&&['get_queue','get_stack_health'].includes(name))data.music_context=true;
          const result=await request(op,data);
          if(stamp!==changed||!controls.contains(out))return;
          if(result.music_context){
            const m=result.music_context;
            el(out,'h4','Letzte Musikprüfung · '+m.instance);
            note(out,new Date(m.at*1000).toLocaleString('de-DE')+' · '+m.count+' von '+m.entries+' auffällig · '+m.duplicates+' doppelte Kennungen');
            for(const issue of m.issues){
              const row=actions(out);
              note(row,issue.title+' · '+issue.flags.join(', '));
              if(issue.job)button(row,'Musikauftrag prüfen',()=>{window.BAfocusMusic23=issue.job;window.location.hash='music22';});
            }
            if(m.count>m.issues.length)note(out,'Weitere Fälle stehen unter Musik → Warteschlange und Bereinigung.');
            el(out,'h4','Antwort des Werkzeugs');
          }
          el(out,'pre',JSON.stringify(result.value,null,2));
          if(result.music_job){
            button(out,'Musikauftrag prüfen',()=>{window.BAfocusMusic23=result.music_job;window.location.hash='music22';});
          }
          if(!result.ticket){
            if(op==='preview'&&!result.refused)note(out,'Keine Freigabe möglich. Berechtigung und Änderungsbedarf prüfen.');
            return;
          }
          const target=result.value.target;
          const verify=field(out,'Nach Prüfung das Ziel „'+target+'“ eingeben');
          const agree=field(out,'Ich bestätige die oben aufgeführten Auswirkungen.',false,'checkbox');
          const row=actions(out);
          window.BAmcp31?.grant({mcp,request,data,result,target,verify,agree,button,field,el,out,choice,note,reload,current:()=>stamp===changed&&controls.contains(out)});
          const eligible=(mcp.accounts||[]).filter(a=>mcp.external&&a.actions?.includes(name)&&a.expires*1000>Date.now());
          if(eligible.length){
            const grant=el(out,'details');
            el(grant,'summary','Diesen Auftrag einmalig an ein KI-Konto delegieren');
            note(grant,'Das Konto darf ausschließlich die angezeigte Änderung ausführen. Eine neue Vorschau oder das Zeitlimit beendet die Freigabe.');
            const account=choice(grant,'KI-Konto',eligible.map(a=>[a.name,a.name]),eligible[0].name);
            const proof=mcp.deletions.includes(name)?field(grant,'Die Löschung kann endgültig sein. LÖSCHEN eingeben'):null;
            button(grant,'Einmalig delegieren',async()=>{
              if(stamp!==changed||verify.value!==target||!agree.checked)throw Error('Ziel und Auswirkungen bestätigen.');
              await request('delegate',{...data,target,agree:true,ticket:result.ticket,account:account.value,confirm_delete:proof?.value||''});
              out.replaceChildren();note(out,'Einmalige Ausführung freigegeben. Der Assistent kann seine Werkzeugliste aktualisieren.');
            },'danger');
          }
          button(row,'Einmalig ausführen',async()=>{
            if(stamp!==changed||!controls.contains(out))throw Error('Eingaben geändert. Bitte erneut prüfen.');
            if(!agree.checked||verify.value!==target)throw Error('Ziel eingeben und Auswirkungen bestätigen.');
            row.replaceChildren();
            try{
              const response=await request('apply',{...data,target,agree:true,ticket:result.ticket});
              out.replaceChildren();el(out,'pre',JSON.stringify(response.value,null,2));
            }catch(e){
              el(out,'p',e.message,'notice error');
              button(out,'Offene Übertragungen prüfen',()=>change('state',{}));
            }
          },t.destructive?'danger':'primary');
          note(out,'Maximal zwei Minuten gültig. Eine weitere Vorschau kann diese Freigabe ersetzen.');
        });
      };
      tool.onchange();
    };
    group.onchange();
  }
  function draw(){
    body.replaceChildren();
    note(body,''+state.surface.tools.length+' Werkzeuge für '+Object.keys(state.surface.services).length+' Dienste. Nur passende Werkzeuge erscheinen. Der Zugriff auf den Bestand folgt dem Medienfenster.');
    if(!state.available)note(body,'Das Node-Laufzeitpaket fehlt. Bitte das vollständige Image verwenden.');
    const buttons=actions(body);
    button(buttons,state.enabled?'Werkzeuge ausschalten':'Werkzeuge einschalten',()=>change('toggle',{enabled:!state.enabled}));
    button(buttons,'Werkzeugfreigaben neu laden',reload);
    if(mcp.accounts?.some(a=>a.actions?.length))button(buttons,'Delegation widerrufen',async()=>{await request('revoke',{});note(body,'Einzelfreigabe aufgehoben.');});
    if(state.unresolved?.length){
      el(body,'h4','Offene Übertragungen');
      note(body,'Die Antwort fehlt. Prüfe den Zielzustand, bevor du den Vorgang abschließt. Die Bestätigung sendet keinen neuen Auftrag.');
      for(const row of state.unresolved){
        const panel=el(body,'article','','record');
        el(panel,'strong',row.service+' · '+row.tool+' · '+row.target);
        note(panel,new Date(row.at*1000).toLocaleString('de-DE'));
        const checked=field(panel,'Ich habe das Ergebnis geprüft.',false,'checkbox');
        const bar=actions(panel);
        for(const [outcome,label] of [['applied','Ausgeführt'],['missing','Nicht ausgeführt']]){
          button(bar,label,async()=>{
            if(!checked.checked)throw Error('Bitte die Prüfung des Zielzustands bestätigen.');
            if(window.confirm('„'+row.target+'“ als „'+label+'“ protokollieren?'))
              await change('reconcile',{id:row.id,checked:true,outcome});
          });
        }
      }
    }
    note(body,'Nach einem Profilwechsel bitte die Werkzeugfreigaben neu laden. Externe Konten müssen für die neuen Abfragen separat freigeschaltet werden.');
    const box=el(body,'details');
    el(box,'summary','Dienste und Rechte · '+state.profiles.length);
    const form=el(box,'div');
    for(const v of state.profiles){
      const row=actions(box);
      el(row,'strong',v.id+' · '+v.url);
      if(v.linked)note(row,v.changed?'Quelle geändert · Erneut verbinden':'Verknüpft · Nur lesen');
      else button(row,'Bearbeiten',()=>profile(form,v));
      button(row,'Profil entfernen',async()=>{
        if(window.confirm('Nur das Werkzeugprofil '+v.id+' entfernen?'))await change('remove',{id:v.id});
      });
    }
    if(Object.keys(state.sources||{}).some(s=>s.startsWith('queue/')))note(box,'Verknüpfte Warteschlangenprofile ergänzen Status, Warteschlange, Diagnose und Verlauf um lokale Prüfergebnisse. Die Werkzeugfreigabe gilt auch für diese Angaben.');
    for(const [source,item] of Object.entries(state.sources||{})){
      if(state.profiles.some(x=>x.kind===item.kind))continue;
      button(box,item.kind+' aus '+item.title+' verknüpfen · '+item.url,async()=>{
        if(window.confirm('Den vorhandenen Zugang für Leseabfragen über die Medienwerkzeuge verwenden?'))await change('connect',{source,signature:item.signature});
      });
    }
    const draft=window.BAhub74?.take('tools',form);
    if(draft&&Object.hasOwn(state.surface.services,draft.kind))
      profile(form,{kind:draft.kind,url:draft.url,suggestion:true});
    else profile(form);
    const inventory=el(box,'details');
    el(inventory,'summary','Dienste im Host-Inventar finden');
    note(inventory,'Container aus der Host-Freigabe oder eine eigene Liste auswerten. Pro Zeile Dienstname und Adresse mit Komma trennen, etwa jellyfin,http://192.168.1.5:8096. Keine Zugangsdaten eintragen. Erst der Verbindungstest ruft einen Dienst auf.');
    window.BAmcp31?.inventory({inventory,el,field,button,note,request,state,form,profile});
    const records=field(inventory,'Weitere Dienste','','textarea');
    const network=field(inventory,'IP-Bereich für die Liste (optional)');
    const candidates=el(inventory,'div');
    button(inventory,'Dienste zuordnen',async()=>{
      const rows=records.value.split(/\r?\n/).filter(v=>v.trim()).map(v=>v.split(',').map(col=>col.trim()));
      if(rows.length>300 || rows.some(row=>row.length!==2 || !/^[\w.-]{1,100}$/.test(row[0]) || !/^https?:\/\/[\w.\[\]:-]+\/?$/.test(row[1])))throw new Error('Nur Dienst und Basisadresse angeben.');
      const result=await request('inventory',{records:rows,network:network.value.trim()});
      candidates.replaceChildren();
      if(!result.candidates.length)note(candidates,'Kein passender Eintrag. Host-Freigabe und Bereich prüfen.');
      for(const row of result.candidates){
        const existing=state.profiles.some(v=>v.kind===row.kind);
        if(existing && !state.surface.services[row.kind].multi){note(candidates,row.kind+' ist bereits eingerichtet.');continue;}
        button(candidates,row.origin+' · '+row.kind+' · '+row.url,()=>{profile(form,{...row,suggestion:true});form.scrollIntoView?.();});
      }
    });
    const yaml=el(box,'details');
    el(yaml,'summary','YAML bearbeiten');
    note(yaml,'Enthält Profile und Archivregeln ohne geheime Werte. Verknüpfte Dienste und vorhandene Zugangsdaten bleiben erhalten. Zum Entfernen einzelner Profile das Formular verwenden.');
    const editor=field(yaml,'Konfiguration','','textarea');
    editor.rows=18;
    const open=field(yaml,'YAML-Datei zur Bearbeitung öffnen','','file');
    open.accept='.yml,.yaml';
    const bar=actions(yaml),preview=el(yaml,'div');
    editor.oninput=()=>preview.replaceChildren();
    open.onchange=async()=>{
      const file=open.files?.[0];if(!file)return;
      preview.replaceChildren();
      if(file.size>48000){note(preview,'Maximal 48 KB auswählen.');return;}
      editor.value=await file.text();editor.oninput();
      note(preview,'Datei geöffnet. Änderungen werden erst nach Prüfung und Bestätigung angewendet.');
    };
    button(bar,'YAML-Datei speichern',async()=>{
      if(!editor.value)throw Error('Zuerst eine Konfiguration laden.');
      const a=el(bar,'a'),blob=URL.createObjectURL(new Blob([editor.value],{type:'application/yaml'}));
      a.href=blob;a.download='books-audio-medien.yaml';a.click();a.remove();
      setTimeout(()=>URL.revokeObjectURL(blob),5000);
    });
    el(yaml,'a','Ohne JavaScript bearbeiten').href='/media';
    button(bar,'YAML laden',async()=>{
      if(editor.value&&!window.confirm('Unveröffentlichte Änderungen im Eingabefeld verwerfen?'))return;
      editor.value=(await request('yaml')).yaml;editor.oninput();
    });
    button(bar,'YAML prüfen',async()=>{
      preview.replaceChildren();
      const source=editor.value;
      const answer=await request('validateYaml',{yaml:source});
      if(source!==editor.value)return;
      el(preview,'pre',answer.summary);
      const agree=field(preview,'Adressen, Schlüsselverweise und Rechte geprüft',false,'checkbox');
      button(preview,'Geprüfte Konfiguration anwenden',async()=>{
        if(!agree.checked||source!==editor.value)throw Error('Bitte die aktuelle Vorschau bestätigen.');
        await change('applyYaml',{yaml:source,proof:answer.proof,agree:true});
      },'primary');
    });
    const servers=state.profiles.filter(v=>['jellyfin','emby','plex'].includes(v.kind));
    if(servers.length>1){
      const primary=choice(box,'Primärer Medienserver',servers.map(v=>[v.kind,v.kind]),state.primary);
      button(box,'Auswahl speichern',()=>change('primary',{primary:primary.value}));
    }
    archive(body);
    if(state.enabled)explorer(body);
    const history=el(body,'details');el(history,'summary','Letzte Aufrufe · '+state.events.length);
    const query=field(history,'Datum, Dienst, Werkzeug, Ziel oder Ergebnis filtern','','search');
    const list=el(history,'div');
    query.oninput=()=>{
      list.replaceChildren();
      const term=query.value.trim().toLocaleLowerCase('de');
      for(const e of state.events){
        const text=[new Date(e.at*1000).toLocaleString('de-DE'),e.actor,e.service,e.tool,e.target,e.status].filter(Boolean).join(' · ');
        if(text.toLocaleLowerCase('de').includes(term))note(list,text);
      }
      if(!list.childElementCount)note(list,'Keine passenden Aufrufe.');
    };
    query.oninput();
    {
    const audit=el(body,'details');
    el(audit,'summary','Änderungsarchiv und Dienstprotokoll');
    const bar=grid(audit);
    const area=choice(bar,'Quelle',[['audit','Änderungen'],['logs','Letzte 5.000 Aufrufe']]);
    const level=choice(bar,'Mindeststufe',[['trace','Alle'],['warn','Warnungen und Fehler'],['error','Nur Fehler']]);
    const search=field(bar,'Werkzeug, Konto oder Inhalt','','search');
    const target=el(audit,'div');
    const page=async(options)=>{
      const {records,before}=await request(options.area,{query:options.query});
      target.replaceChildren();
      if(!records.length)note(target,'Keine Treffer auf dieser Seite.');
      for(const row of records){
        const entry=el(target,'details');
        const d=new Date(typeof row.at==='number'?row.at*1000:row.at);
        el(entry,'summary',[d.toLocaleString('de-DE'),row.actor||row.fields?.actor,row.tool||row.fields?.tool,
          row.status||row.message,row.service||row.app,row.target].filter(Boolean).join(' · '));
        el(entry,'pre',JSON.stringify(row,null,2));
      }
      if(before)button(target,'Ältere Änderungen',()=>page({...options,query:{...options.query,before}}));
    };
    button(bar,'Durchsuchen',()=>page({area:area.value,query:{level:level.value,filter:search.value,limit:40}}));
    }
  }
  card.ontoggle=async()=>{
    if(!card.open||state||active)return;
    active=true;
    try{state=await request('state');draw();}
    catch(e){note(body,e.message);}
    finally{active=false;}
  };
  if(window.BAopenMediaTools23){
    delete window.BAopenMediaTools23;
    card.open=true;
    card.scrollIntoView?.({block:'start'});
  }
};
