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
    add(tools,'summary','Warteschlangen und Bereinigung · '+state.issues.length+' Hinweise');
    hint(tools,state.client+' · '+state.category+' · '+state.count+' Downloads · '+date(state.last));
    if(state.duplicates) hint(tools,state.duplicates+' mehrdeutige Download-IDs ausgenommen.');
    if(state.issues.length) hint(tools,'Die Einzelprüfung liest den aktuellen Auftrag bei Lidarr. Zurückstellen stoppt nur die lokale Musikverarbeitung.');
    for(const item of state.issues){
      const causes=item.flags.map(name=>name+(item.votes?.[name]?' ('+item.votes[name]+')':''));
      const speed=item.speed==null?'':' · '+item.speed+' KiB/s';
      const text=item.title+' · '+causes.join(', ')+' · '+item.strikes+' von '+cfg.strikes+' Prüfungen'+speed;
      const row=add(tools,'div','','record');
      add(row,'p',text+(item.category_verified?'':' · Kategorie unbestätigt'),item.strikes>=cfg.strikes?'notice':'help');
      if(item.id && item.strikes>=cfg.strikes) {
        const detail=add(row,'div');
        button(row,'Einzelprüfung und Vorschlag',async()=>{
          detail.replaceChildren();
          const r=await call('proposal',{id:item.id});
          hint(detail,r.client+' · '+r.category+' · '+r.title+' · '+r.status);
          if(r.offer)hint(detail,'Bestätigte Herkunft · '+r.offer.artist+' · '+r.offer.album+' · '+r.offer.indexer);
          if(r.block_review)hint(detail,'Die Herkunft für eine Sperre ist noch nicht ausreichend bestätigt.');
          for(const decision of r.actions) {
            if(decision==='block'){
              button(detail,'In Lidarr sperren und aus der Warteschlange nehmen',async()=>{
                if(!confirm('„'+r.title+'“ aus der Lidarr-Warteschlange nehmen und in Lidarr sperren? Die Dateien bleiben im Client. Es wird keine Ersatzsuche gestartet.'))return;
                await call('handoff',{id:r.id,token:r.token,decision,confirm:true});
                detail.replaceChildren();hint(detail,'Sperre bestätigt. Im Musikauftrag kannst du sie aufheben oder eine Ersatzsuche starten.');
              });
              continue;
            }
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
    const controls=add(tools,'div','','card-actions'), output=add(tools,'div');
    const list=f=>f.value.split(',').map(s=>s.trim()).filter(Boolean);
    const refresh=async(action,data)=>{
      const result=await call(action,data); draw(result); root.querySelector('details').open=true;
    };
    button(controls,'Speichern',()=>refresh('save',{enabled:enabled.checked,strikes:+strikes.value,eta_hours:+eta.value,orphans_days:+days.value,
      patterns:list(patterns),exceptions:list(exceptions)}));
    for(const [operation,label] of [['storage','Eingang auf Hardlinks und Restdateien prüfen'],
          ['storage_live','Mit aktuellen Client- und Lidarr-Aufträgen vergleichen']])button(controls,label,async()=>{
      output.replaceChildren();
      const d=await call(operation);
      if(operation==='storage_live')hint(output,d.client_entries+' Clienteinträge · '+d.protected+' berücksichtigte Eingänge');
      hint(output,(d.partial?'Teilprüfung · ':'')+d.count+' Einträge · '+d.links+' mehrfach verlinkt · '+d.unlinked+
        ' einfach verlinkt · '+d.excluded+' ausgenommen · '+gb(d.volume)+' Dateigröße · '+gb(d.free)+' frei');
      hint(output,'Mehrfach verlinkte Dateien zählen je Pfad. Ein einfacher Link allein belegt keine verwaiste Datei. Es wird nichts gelöscht.');
      for(const row of d.findings) hint(output,row.reason+' · '+row.path);
    });
  };
  draw(await call('status'));
};
