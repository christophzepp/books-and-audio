/* Private service panels. Keep approvals in memory only, scoped to this page visit. */
(() => {
  'use strict';
  let generation = 0, timer;
  function reset() {
    generation++;
    clearTimeout(timer);
    for (const id of ['tracking26','cardcal26']) $(id)?.replaceChildren();
    window.BAdav26?.reset();
    window.BAlivetv26?.reset();
    window.BApodcast27?.reset();
  }
  function add(parent, tag, value, cls) {
    const node=element(tag,cls,value);
    parent.append(node);
    return node;
  }
  function act(parent,label,fn,primary=false) {
    const n=add(parent,'button',label,primary?'primary':'secondary');
    n.type='button';
    n.onclick=fn;
    return n;
  }
  function tick(parent,label,on=false) {
    const box=add(parent,'label','','checkbox-label');
    const input=add(box,'input');
    input.type='checkbox';
    input.checked=on;
    add(box,'span',label);
    return input;
  }
  function metrics(section, cells) {
    const list=add(section,'dl','','service26-values');
    for (const [label,value] of cells) {
      const field=add(list,'div');
      add(field,'dt',label);
      add(field,'dd',value ?? '–');
    }
  }
  function panel(root, eyebrow, title, status, tone) {
    const section=add(root,'section','','panel service26');
    const head=add(section,'div','','panel-head');
    const info=add(head,'div');
    add(info,'p',eyebrow,'eyebrow');
    add(info,'h2',title);
    head.append(badge(status,tone));
    return section;
  }
  function tracking(root,d,send) {
    const flag=!d.available?'Im Stack deaktiviert':d.enabled?
      !d.ready?'Prüfung nötig':d.fetch72?.failures?'Abruffehler':d.running?'Läuft':'Wird gestartet':d.running?'Wird angehalten':'Inaktiv';
    const box=panel(root,'BOOKS-AUDIO-TRACKING','PinePods → GPodder → Floppy',flag,
      d.enabled && d.running && d.ready && !d.fetch72?.failures?'good':d.available&&(!d.ready||d.fetch72?.failures)?'warning':'');
    if(d.fetch72?.last) add(box,'p','Floppy-Abruf · '+formatDate(d.fetch72.last)+
      (d.fetch72.failures?' · '+d.fetch72.failures+' Fehlversuche in Folge · HTTP '+d.fetch72.code:' · erfolgreich'),
      d.fetch72.failures?'warning':'muted');
    if(d.reason) add(box,'p',d.reason,'muted').setAttribute('role','status');
    if(!d.available) add(box,'p','Für die Übernahme zuerst den bisherigen Dienst anhalten, den Zustand sichern und BA_TRACKING im gemeinsamen Stack einschalten. Die Zustellhistorie lässt sich weiter separat einbinden.','help');
    if(d.mode) {
      metrics(box,[
        ['Quelle',d.mode==='native-state'?'PinePods-Hörstände':'GPodder-Aktionen'],
        ['Bestätigt bis',formatDate(d.acknowledged)],['Letzter Abruf',formatDate(d.last_poll)],
        ['Ausstehende Aktionen',d.pending_actions],['Offene Ereignisse',d.outstanding_events],
        ['Davon blockiert',d.blocked]
      ]);
      add(box,'p','Floppy ruft die Änderungen unter '+d.endpoint+' ab. Eine Transportbestätigung belegt noch keinen Eintrag in Floppy.','help');
    }
    const actions=add(box,'div','','card-actions');
    act(actions,'Status aktualisieren',()=>send('status'));
    if(d.enabled) {
      act(actions,'Tracking anhalten',async()=>{
        if(await confirmation('Tracking anhalten?','Floppy erhält bis zur erneuten Freigabe keine neuen Zustellungen. Der gespeicherte Stand bleibt erhalten.','Anhalten')) {
          await send('disable',{confirm:true});
        }
      });
    } else if (d.available && !d.running) {
      act(actions,'Übernahme prüfen',()=>send('preview'),!d.token);
      if(d.ready && d.token) {
        const area=add(box,'div','','service26-approval');
        add(area,'h3',d.initial?'Neue Vergleichsbasis':'Vorhandenen Stand fortsetzen');
        add(area,'p',d.initial?'Die erste Aufnahme versendet keine alten Hörereignisse. Falls du einen bisherigen Dienst übernimmst, brich hier ab und überprüfe die Einbindung der Datenbank.':
          'Start am '+formatDate(d.baseline)+'. Bereits bestätigte Zustellungen und offene Antworten bleiben erhalten.');
        const approved=tick(area,'Ich habe den bisherigen Dienst gestoppt und den Zustand gesichert.');
        const enable=act(area,d.initial?'Nur neue Ereignisse freigeben':'Stand übernehmen und starten',
          ()=>approved.checked && send('enable',{confirm:true,token:d.token}),true);
        enable.disabled=true;
        approved.onchange=()=>{enable.disabled=!approved.checked;};
      }
    }
  }

  const modes={check:'Prüfung',once:'Abgleich',sync:'Abgleich'};
  const states={ok:'Erfolgreich',review:'Prüfung nötig',error:'Fehler'};
  const counters={
    hub_lists:'Listen in Nextcloud',hub_tasks:'Aufgaben in Nextcloud',up_to_date:'Aktuell',
    would_create_peer_lists:'Neue Ziellisten geplant',would_create_peer_task:'Neue Zielaufgaben geplant',
    would_create_hub_task:'Neue Nextcloud-Aufgaben geplant',would_update_hub:'Änderungen in Nextcloud geplant',
    would_update_peer:'Änderungen am Ziel geplant',created_peer_tasks:'Am Ziel erstellt',
    created_hub_tasks:'In Nextcloud erstellt',updated_hub:'In Nextcloud bearbeitet',updated_peer:'Am Ziel bearbeitet',
    pending_deletions:'Löschungen in Prüfung',would_delete_tasks:'Löschkandidaten',held_deletions:'Zurückgehalten',
    deleted_tasks:'Abgeglichene Löschungen',absent_both:'Beidseitig entfernt'
  };
  const targets={nextcloud:'Nextcloud',opentodo:'OpenTodo',vikunja:'Vikunja'};
  const names={title:'Titel',description:'Beschreibung',done:'Erledigung',completed:'Erledigung',
    due:'Fälligkeit',priority:'Priorität',deletion:'Löschung',status:'Status'};
  function labels(values,translations) {
    return values.map(value=>Object.hasOwn(translations,value)?translations[value]:value).join(', ');
  }
  function reviewTasks(box,d,send) {
    if(!d.detailsAvailable || !d.enabled || d.busy || d.queued) return false;
    const area=add(box,'div','','service26-approval');
    const revision=d.revision;
    add(area,'h3','Löschungen und Konflikte prüfen');
    if(!d.items) {
      add(area,'p','Die Vorschau enthält private Listen- und Aufgabennamen. Sie ist bis '+formatDate(d.detailsUntil)+' verfügbar.','help');
      act(area,'Betroffene Aufgaben anzeigen',()=>send('details',{revision,confirm:true}));
      return false;
    }
    const items=add(area,'ul','','service26-review');
    for(const entry of d.items) {
      const row=add(items,'li');
      const deleting=entry.kind==='deletion';
      add(row,'strong',entry.title||'Aufgabe ohne Titel');
      add(row,'div',(entry.list||'Liste ohne Namen')+' · '+(deleting?'Löschen in ':'Konflikt zwischen ')+labels(entry.targets,targets));
      if(entry.fields?.length) add(row,'div',labels(entry.fields,names),'help');
    }
    if(d.conflicts>200) add(area,'p','Hier sind die ersten 200 Konflikte aufgeführt.','help');
    act(area,'Namen ausblenden',()=>send('state'));
    return d.items.length===d.deleteCount && d.items.every(item=>item.kind==='deletion' && item.targets.length>0);
  }
  function tasks(root,d,send) {
    const busy=!!(d.busy||d.queued);
    const flag=busy?'In Arbeit':!d.enabled?'Inaktiv':!d.ready||!d.checked?'Prüfung nötig':d.automatic?'Automatisch':'Manuell';
    const box=panel(root,'PRIVATE AUFGABEN','Nextcloud · OpenTodo · Vikunja',flag,
      d.enabled&&d.checked&&d.ready?'good':d.enabled&&!busy?'warning':'');
    add(box,'p','Titel, Beschreibung, Erledigung, Fälligkeit und Priorität über Nextcloud abgleichen.','muted');
    if(d.reason) add(box,'p',d.reason,'help').setAttribute('role','status');
    if(d.autoStopped71) add(box,'p','Automatik nach einem Fehler gestoppt. Lauf prüfen und nach erfolgreicher Prüfung erneut freigeben.','notice error').setAttribute('role','alert');
    if(d.ready || d.enabled) {
      metrics(box,[['Zuordnungen',d.mappings],['Verknüpfungen',d.links],['Ausstehend',d.pending],['Konflikte',d.conflicts],
        ['Letzte Prüfung',formatDate(d.checkedAt)],['Nächster Lauf',d.automatic&&d.next?formatDate(d.next):'–']]);
    }
    const actions=add(box,'div','','card-actions');
    act(actions,'Status aktualisieren',()=>send('state'));
    const revision=d.revision;
    if(d.enabled) {
      if(d.ready && !busy) {
        act(actions,'Ohne Übertragung prüfen',()=>send('check',{revision,confirm:true}),!d.checked);
        if(d.checked) act(actions,'Jetzt abgleichen',async()=>{
          if(await confirmation('Aufgaben jetzt abgleichen?',d.deletions?'Geprüfte Änderungen einschließlich der separat freigegebenen Löschungen übertragen.':'Geprüfte Änderungen übertragen. Löschungen bleiben gesperrt.','Abgleichen')) {
            await send('once',{revision,confirm:true});
          }
        },true);
      }
      act(actions,'Dienst deaktivieren',async()=>{
        if(await confirmation('Aufgabenabgleich deaktivieren?','Neue Aufträge aussetzen und den bisherigen Stand behalten.','Deaktivieren')) {
          await send('settings',{revision,enabled:false,confirm:true});
        }
      });
    }
    const reviewed=reviewTasks(box,d,send);
    if(d.ready && !busy) {
      const area=add(box,'div','','service26-approval');
      add(area,'h3',d.enabled?'Zeitplan und Freigaben':'Zustand übernehmen');
      if(!d.enabled) add(area,'p',d.legacyAutomatic?
        'Die bisherige Automatik war aktiv. Nach der Übernahme ist zuerst eine Prüfung ohne Übertragung nötig.':
        'Der Dienst startet im manuellen Modus. Prüfe den Bestand, bevor du Änderungen überträgst.');
      const fields=add(area,'div','','list-tools');
      const interval=add(add(fields,'label','Intervall in Sekunden'),'input');
      Object.assign(interval,{type:'number',min:'30',max:'86400',step:'1',required:true,value:String(d.interval||300)});
      const automatic=tick(fields,'Automatisch abgleichen',!!(d.enabled && d.checked && d.automatic));
      automatic.disabled=!d.enabled||!d.checked;
      const backup=tick(area,'Der bisherige Dienst ist gestoppt und die geprüfte Sicherung liegt vor.');
      let phrase;
      if(reviewed && d.enabled && d.checked && d.deleteReady && d.deleteCount>0 && d.deleteCount<=3) {
        const extra=add(area,'details','','podcast-settings');
        add(extra,'summary','Geprüfte Löschungen freigeben ('+d.deleteCount+')');
        add(extra,'p','Nur für die zuletzt geprüften Aufgaben. Leerlassen, um Löschungen zu sperren.');
        phrase=add(add(extra,'label','Zur Freigabe LÖSCHUNGEN ABGLEICHEN eingeben'),'input');
        phrase.autocomplete='off';
      }
      add(area,'p',d.deletions?'Eine begrenzte Löschfreigabe liegt vor. Ohne erneute Eingabe sperrt Speichern die Löschungen.':'Löschungen sind gesperrt.','help');
      const submit=act(area,d.enabled?'Zeitplan speichern':'Für Prüfung aktivieren',async()=>{
        if(!backup.checked || !interval.reportValidity()) return;
        const payload={revision,enabled:true,automatic:automatic.checked,interval:+interval.value,confirm:true,exclusive:true,backup:true};
        if(phrase?.value) {
          phrase.setCustomValidity(phrase.value==='LÖSCHUNGEN ABGLEICHEN'?'':'Bitte die Bestätigung vollständig eingeben.');
          if(!phrase.reportValidity()) return;
          Object.assign(payload,{deletions:true,deleteLimit:d.deleteCount,deletePhrase:phrase.value});
        }
        if((payload.deletions||payload.automatic) && !await confirmation('Freigaben übernehmen?',
          (payload.automatic?'Automatischer Abgleich alle '+payload.interval+' Sekunden. ':'Manueller Abgleich. ')+
          (payload.deletions?'Bis zu '+payload.deleteLimit+' geprüfte Aufgaben werden nach erneuter Prüfung auf den verbundenen Diensten gelöscht.':'Löschungen bleiben gesperrt.'),'Freigeben')) return;
        await send('settings',payload);
      },true);
      submit.disabled=true;
      backup.onchange=()=>{submit.disabled=!backup.checked;};
    }
    if(d.last?.at) {
      const report=add(root,'section','','panel service26');
      add(report,'h2','Letzter Lauf');
      const summary=run=>[formatDate(run.at),modes[run.action]||'Abgleich',states[run.status]||'Status prüfen'].join(' · ');
      add(report,'p',summary(d.last));
      metrics(report,Object.entries(d.last.counts||{}).filter(([k])=>Object.hasOwn(counters,k)).map(([k,v])=>[counters[k],v]));
      if(d.last.issues?.length) {
        add(report,'h3','Bitte prüfen');
        for(const issue of d.last.issues) {
          add(report,'p',[labels([issue.peer],targets),issue.code,labels(issue.fields||[],names)].filter(Boolean).join(' · '),'help');
        }
      }
      if(d.runs?.length) {
        const log=add(report,'details','','podcast-settings');
        add(log,'summary','Verlauf anzeigen');
        for(const run of d.runs) add(log,'p',summary(run),'help');
      }
    }
  }
  async function open(page) {
    reset();
    if(!state.authenticated) return;
    if(page==='livetv26') return window.BAlivetv26?.open();
    if(page==='podcasts') return window.BApodcast27?.open();
    if(page!=='cardcal26' && page!=='deliveries') return;
    const token=generation, isTask=page==='cardcal26';
    if(isTask) window.BAdav26?.open();
    const id=isTask?'cardcal26':'tracking26', read=isTask?'state':'status';
    const root=$(id);
    const current=()=>generation===token && state.authenticated && state.page===page;
    let sending=false, attempts=0, version=0, taskState;
    async function send(action,body={},previous=version) {
      if(!current() || sending || previous!==version) return;
      clearTimeout(timer);
      sending=true;
      version++;
      const trigger=version;
      const post=(op,data)=>send(op,data,trigger);
      root.replaceChildren();
      add(root,'p',action===read?'Status wird geladen …':'Anfrage wird geprüft …','muted').setAttribute('role','status');
      try {
        const data=await api('/api/'+id+'/'+action,body);
        if(!current()) return;
        root.replaceChildren();
        if(isTask && action==='details') {
          const left=Math.min(900000,taskState.detailsUntil*1000-Date.now());
          if(data.revision!==taskState.revision || !Array.isArray(data.items) || !data.items.length || !(left>0))
            throw new Error('Die Vorschau ist abgelaufen. Bitte erneut prüfen.');
          tasks(root,{...taskState,items:data.items},post);
          timer=setTimeout(()=>post(read,{}),left);
          return;
        }
        if(isTask) taskState=data;
        (isTask?tasks:tracking)(root,data,post);
        if(action!==read) attempts=0;
        const transitioning=isTask?(data.queued||data.busy||['check','once'].includes(action)):
          data.available && data.ready && data.running!==data.enabled || action==='disable';
        if(transitioning && ++attempts<=30) timer=setTimeout(()=>post(read,{}),attempts<4?2000:5000);
      } catch(error) {
        if(!current()) return;
        root.replaceChildren();
        const box=panel(root,isTask?'PRIVATE AUFGABEN':'BOOKS-AUDIO-TRACKING',isTask?'Aufgabenabgleich':'Floppy-Tracking','Prüfen','warning');
        add(box,'p',error.message,'notice error').setAttribute('role','alert');
        if(action!==read) add(box,'p','Vor einer Wiederholung den aktuellen Stand prüfen.','help');
        act(box,'Status aktualisieren',()=>post(read,{}));
      } finally {sending=false;}
    }
    return send(read);
  }
  window.BAservices26={open,reset};
})();
