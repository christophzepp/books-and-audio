/* No media access while displaying the queue. */
window.BAcleanup22 = async function(root, call) {
  'use strict';
  const add=(parent,tag,text='',cls='')=>{
    const f=document.createElement(tag); f.textContent=text; f.className=cls; parent.append(f); return f;
  };
  const hint=(p,text)=>add(p,'p',text,'help');
  const date=t=>t?new Date(t*1000).toLocaleString('de-DE'):'Noch nicht geprüft';
  const gb=n=>(n/(1024**3)).toFixed(2)+' GiB';
  const draw=state=>{
    root.replaceChildren();
    const card=add(root,'section','','panel'), cfg=state.config;
    const tools=add(card,'details');
    add(tools,'summary','Warteschlangen und Cleanuparr · '+state.issues.length+' Hinweise');
    hint(tools,state.client+' · '+state.category+' · '+state.count+' Downloads · '+date(state.last));
    if(state.duplicates) hint(tools,state.duplicates+' mehrdeutige Download-IDs ausgenommen.');
    if(state.issues.length) hint(tools,'Die Einzelprüfung liest den aktuellen Auftrag bei Lidarr. Bei eingerichtetem Cleanuparr wird dort die Download-ID für die Fehlersuche abgefragt. Zurückstellen stoppt nur die lokale Musikverarbeitung.');
    for(const item of state.issues){
      const text=item.title+' · '+item.flags.join(', ')+' · '+item.strikes+' von '+cfg.strikes+' Prüfungen';
      const row=add(tools,'div','','record');
      add(row,'p',text+(item.category_verified?'':' · Kategorie unbestätigt'),item.strikes>=cfg.strikes?'notice':'help');
      if(item.id && item.strikes>=cfg.strikes) {
        const detail=add(row,'div');
        button(row,'Einzelprüfung und Vorschlag',async()=>{
          detail.replaceChildren();
          const r=await call('proposal',{id:item.id});
          hint(detail,r.client+' · '+r.category+' · '+r.title+' · '+r.status);
          if(r.external)hint(detail,'Cleanuparr · '+r.external.count+' Fehlermeldungen'+(r.external.busy?' · Konflikt, erneute Prüfung durch den Import gesperrt':''));
          for(const decision of r.actions) {
            const label=decision==='hold'?'Lokal zurückstellen':'Erneut zur Musikprüfung vormerken';
            const note=decision==='retry'&&r.auto?' Nach erfolgreicher Prüfung kann die bereits freigegebene Automatik den Import ausführen.':'';
            button(detail,label,async()=>{
              if(!confirm(label+'? '+r.title+' · '+r.client+' / '+r.category+'.'+note+' Keine Löschung im Downloadclient.'))return;
              const v=await call('handoff',{id:r.id,token:r.token,decision});
              detail.replaceChildren();
              hint(detail,v.status==='stopped'?'Lokale Verarbeitung zurückgestellt.':'Erneute Prüfung vorgemerkt. Den Fortschritt zeigt der Musikauftrag.');
            });
          }
        });
      }
    }
    function button(p,label,fn) {
      const b=add(p,'button',label,'secondary'); b.type='button';
      b.onclick=async()=>{
        b.disabled=true;
        try{await fn();}
        catch(e){add(p,'p',e.message||'Aktion fehlgeschlagen','notice error').setAttribute('role','alert');}
        finally{b.disabled=false;}
      };
    }
    function field(p,label,key,type='text') {
      const l=add(p,'label',label+' '), i=add(l,'input'); i.type=type;
      if(type==='checkbox'){i.checked=cfg[key]; l.prepend(i);}
      else i.value=Array.isArray(cfg[key])?cfg[key].join(', '):cfg[key]??'';
      if(type==='password') i.autocomplete='new-password';
      return i;
    }
    add(tools,'h4','Schwellen und Ausnahmen');
    hint(tools,'Die Diagnose nutzt den Lidarr-Abruf. Stillstand gilt nach '+state.stalled+' Sekunden. Überschrittene Schwellen lösen einen Hinweis aus. Die Audioprüfung bleibt vor jeder Übernahme aktiv.');
    const form=add(tools,'div','','schedule-fields');
    const enabled=field(form,'Hinweise aktivieren','enabled','checkbox');
    const strikes=field(form,'Auffällige Prüfungen in Folge','strikes','number');
    const eta=field(form,'Restlaufzeit ab Stunden','eta_hours','number');
    const days=field(form,'Verwaist ab Tagen','orphans_days','number');
    const patterns=field(form,'Dateimuster, durch Komma getrennt','patterns');
    const exceptions=field(form,'Ausnahmen, durch Komma getrennt','exceptions');
    add(tools,'h4','Optionaler Cleanuparr-Zugang');
    const provider=add(tools,'div','','schedule-fields');
    const url=field(provider,'Basis-URL','url');
    const local=field(provider,'Nur lokales Netz','local','checkbox');
    const key=field(provider,state.has_key?'Neuer API-Schlüssel (optional)':'API-Schlüssel','key','password');
    const controls=add(tools,'div','','card-actions'), output=add(tools,'div');
    const list=f=>f.value.split(',').map(s=>s.trim()).filter(Boolean);
    const refresh=async(action,data)=>{
      const result=await call(action,data); draw(result); root.querySelector('details').open=true;
    };
    button(controls,'Speichern',()=>refresh('save',{enabled:enabled.checked,url:url.value.trim(),local:local.checked,
      key:key.value,strikes:+strikes.value,eta_hours:+eta.value,orphans_days:+days.value,
      patterns:list(patterns),exceptions:list(exceptions)}));
    button(controls,'Eingang auf Hardlinks und Restdateien prüfen',async()=>{
      output.replaceChildren();
      const d=await call('storage');
      hint(output,(d.partial?'Teilprüfung · ':'')+d.count+' Einträge · '+d.links+' mehrfach verlinkt · '+d.unlinked+
        ' einfach verlinkt · '+d.excluded+' ausgenommen · '+gb(d.volume)+' Dateigröße · '+gb(d.free)+' frei');
      hint(output,'Mehrfach verlinkte Dateien zählen je Pfad. Ein einfacher Link allein belegt keine verwaiste Datei. Es wird nichts gelöscht.');
      for(const row of d.findings) hint(output,row.reason+' · '+row.path);
    });
    if(cfg.url){
      hint(tools,'Cleanuparr steuert globale Aufträge. Einmalige Testläufe sind nur im bestätigten Dry-Run-Modus zugelassen, damit die Musik-Kategorie keinen zweiten Bereinigungsdienst erhält.');
      button(controls,'Cleanuparr prüfen',async()=>{
        output.replaceChildren();
        const d=await call('inspect');
        add(output,'h4',d.dry?'Testmodus bestätigt':'Testmodus nicht bestätigt');
        for(const [name,info] of Object.entries(d.features))
          hint(output,name+' · '+(info?Object.entries(info).map(([k,v])=>k+' '+v).join(' · ')||'Erreichbar':'Nicht verfügbar'));
        for(const job of d.jobs){
          const row=add(output,'div','','issue-row');
          add(row,'span',[job.name||job.jobType,job.status,job.schedule,job.lastRunStatus,job.nextRunTime].filter(Boolean).join(' · '));
          const id=state.jobs.find(k=>k===job.jobType||k===job.name);
          if(id&&d.dry) button(row,'Testlauf prüfen',async()=>{
            const {token}=await call('preview',{job:id});
            if(!confirm(id+' einmal im Testmodus ausführen? Die Prüfung betrifft alle in Cleanuparr konfigurierten Kategorien.')) return;
            await call('trigger',{job:id,token}); hint(row,'An Cleanuparr übergeben. Ergebnis beim nächsten Abruf prüfen.');
          });
        }
        for(const [key,label] of [['events','Ereignisse'],['strikes/recent','Fehlerzähler']]){
          if(!d[key]?.length) continue;
          add(output,'h4',label);
          d[key].forEach(item=>hint(output,Object.values(item).join(' · ')));
        }
      });
    }
    for(const [job,info] of Object.entries(state.sent)) if(info.state==='unknown'){
      const box=add(tools,'div','','notice');
      hint(box,job+' · '+date(info.at)+' · Status unklar. In Cleanuparr prüfen.');
      button(box,'Prüfung bestätigen',()=>refresh('ack',{job,at:info.at}));
    }
  };
  draw(await call('status'));
};
