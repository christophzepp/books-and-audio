/* Deferred, text-only rendering. No provider, catalogue or media request on load. */
window.BApipeline46 = function(parent,call) {
  'use strict';
  function node(root,tag,text='',cls=''){
    const e=document.createElement(tag);
    if(cls)e.className=cls;
    e.textContent=text;
    root.append(e);
    return e;
  }
  function fold(root,title,cls='podcast-settings'){
    const box=node(root,'details','',cls);
    node(box,'summary',title);
    return box;
  }
  const note=(root,text)=>node(root,'p',text,'help');
  const controls=root=>node(root,'div','','card-actions');
  const date=t=>t?new Date(t*1000).toLocaleString('de-DE'):'–';
  const root=fold(parent,'Musik automatisch prüfen und zuordnen','panel podcast-settings');
  root.id='ba-pipeline46';
  note(root,'Hier prüfst du die automatische Zuordnung für Lidarr, SABnzbd, Tidarr und eigene Eingänge. Alle Übernahmen durchlaufen zusätzlich die Importregeln und die Zielprüfung.');
  const body=node(root,'div');
  let dirty=false;
  function button(parent,title,fn){
    const button=node(parent,'button',title,'secondary');
    button.type='button';
    button.onclick=async()=>{
      button.disabled=true;
      try{await fn();}
      catch(error){node(parent,'p',error.message||'Aktion fehlgeschlagen','notice error').setAttribute('role','alert');}
      finally{button.disabled=false;}
    };
  }
  function check(root,text,value){
    const input=node(node(root,'label',text),'input');
    input.type='checkbox';
    input.checked=value;
    input.onchange=()=>{dirty=true;};
    return input;
  }
  const identity=fold(parent,'Musikerkennung · Dateinamen, Künstleraliase und Klangvergleich','panel podcast-settings');
  identity.id='ba-recognition52';
  note(identity,'Die KI sucht auch ohne Lidarr-Treffer nach Künstler und Titel. Ein Import benötigt zusätzlich einen eindeutigen Katalogtreffer, eine freie Position und eine geprüfte Tonspur.');
  const detail=node(identity,'div');
  function recognition(data) {
    detail.replaceChildren();
    const r=data.report||{};
    if(r.updated) {
      note(detail,'Letzte Archivprüfung · '+date(r.updated));
      note(detail,[r.total+' Dateien', r.answered+' KI-Antworten', r.cached+' aus dem Cache',
        r.unknown+' unklar',r.errors+' Fehler',r.samples+' Klangproben',r.hits+' mit Klangtreffer'].join(' · '));
      if(r.models?.length)note(detail,r.models.join(' · '));
    }
    note(detail,'Je Zeile einen Alias und den Hauptnamen mit = trennen. Beide Namen werden bei der Suche berücksichtigt. Automatische Vorschläge ändern diese Regeln nie.');
    const aliases=node(node(detail,'label','Künstleraliase'),'textarea');
    aliases.rows=5;
    aliases.placeholder='Künstleralias = Hauptname';
    aliases.value=Object.entries(data.aliases).map(([a,b])=>a+' = '+b).join('\n');
    const login=node(detail,'div','','schedule-fields');
    function secret(caption,set) {
      const field=node(node(login,'label',caption),'input');
      field.type='password'; field.autocomplete='new-password';
      field.placeholder=set?'Gespeichert · leer lassen zum Behalten':'Noch nicht hinterlegt';
      return field;
    }
    const app=secret('AcoustID · Anwendungsschlüssel',data.key_set);
    const user=secret('AcoustID · Nutzerschlüssel',data.user_set);
    const localCheck=(caption,value)=>{
      const input=node(node(detail,'label',caption),'input');
      input.type='checkbox';input.checked=value;
      return input;
    };
    const external=localCheck('AcoustID zusätzlich zum lokalen Vergleich abfragen',data.external);
    const forget=localCheck('Beide AcoustID-Schlüssel entfernen',false);
    note(detail,'Bei aktiver Abfrage erhält AcoustID einen akustischen Fingerabdruck und die Dauer. Die Aufnahme bleibt lokal. Die KI erhält nur freigegebene Metadaten. Die Namensfreigabe und das KI-Profil für Lidarr bleiben maßgeblich.');
    button(controls(detail),'Erkennung speichern',async()=>{
      const pairs=aliases.value.split(/\r?\n/).filter(s=>s.trim()).map(s=>s.split('=').map(x=>x.trim()));
      if(!confirm('Erkennungseinstellungen übernehmen?'))return;
      recognition(await call('recognition52_save',{aliases:pairs,revision:data.revision,external:external.checked,
        key:app.value,user_key:user.value,forget:forget.checked,confirmed:true}));
      note(detail,'Einstellungen gespeichert.');
    });
  }
  button(controls(identity),'Einstellungen und Archivbericht laden',async()=>{
    recognition(await call('recognition52_status',{}));
  });
  async function load(offset=0){
    if(!dirty||confirm('Ungespeicherte Eingaben verwerfen?'))show(await call('pipeline46_status',{offset}));
  }
  function show(data,message=''){
    dirty=false;
    body.replaceChildren();
    const s=data.summary,o=data.options;
    if(message)node(body,'p',message,'notice').setAttribute('role','status');
    if(s.stale)node(body,'p','Musikprofil oder Eingänge geändert. Rechte neu prüfen und bestätigen.','notice error');
    note(body,[s.records+' Prüfungen',s.waiting+' offen',s.verified+' bestätigt',s.duplicates+' mit Dublettenhinweis',
      s.albums+' Alben angelegt',s.recurring+' wiederholt auffällig',s.cached+' Bewertungen aus dem Cache'].join(' · '));
    if(s.next)note(body,'Früheste Wiedervorlage im Medienfenster ab '+date(s.next));
    async function modify(action,record,question,choice){
      if(dirty)throw new Error('Zuerst die Eingaben speichern oder die Ansicht neu laden.');
      if(!confirm(question))return;
      show(await call('pipeline46_'+action,{id:record.id,proof:record.proof,revision:data.revision,
        confirmed:true,offset:data.offset,...(choice?{choice}:{})}),'Änderung gespeichert.');
    }
    const form=node(body,'div','','schedule-fields');
    const enabled=check(form,'Automatische Neubewertung einschalten',o.enabled);
    const interval=node(node(form,'label','Erste Wiedervorlage in Sekunden'),'input');
    interval.type='number'; interval.min=300; interval.max=604800; interval.value=o.interval;
    interval.oninput=()=>{dirty=true;};
    const fingerprints=check(form,'Akustische Fingerabdrücke lokal vergleichen',o.fingerprints);
    const ai=check(form,'Ungeklärte Importe mit KI beurteilen',o.ai);
    note(body,'Fehlt ein eindeutiger Katalogtreffer, sucht die KI auch nach Künstleraliasen und Titeln. Dateinamen erfordern die Freigabe in der Importpflege. Die Vorschläge werden in Lidarr nachgeprüft.');
    const second=check(form,'Nur mit zweiter Meinung automatisch eingrenzen',o.second);
    const catalogue=check(form,'Fehlende Alben in Lidarr nachschlagen',o.catalogue);
    note(body,'Bei erneutem Fehler verdoppelt sich die Wartezeit bis höchstens sieben Tage. Das Intervall der Ordnerwächter und die Medienzeiten gelten weiterhin.');
    if(!data.global_fingerprints||!data.global_repairs)
      note(body,'Unter „Erkennung und Reparatur“ ausgeschaltet · '+[!data.global_fingerprints?'Fingerabdrücke':'',!data.global_repairs?'Reparaturen':''].filter(Boolean).join(' und '));
    if(data.model.error)note(body,data.model.error);
    for(const route of data.model.routes){
      note(body,[{primary:'Hauptmodell',second:'Zweitmeinung',fallback:'Ersatzmodell'}[route.role]||route.role,
        route.provider,route.model,route.local?'lokal':'extern'].join(' · '));
    }
    note(body,'In „KI“ die Modelle, Freigaben, Preisangaben und Budgets für Musik → Zuordnung und gegebenenfalls die Lidarr-Ausnahme einstellen. Eine zweite Meinung erfordert ein anderes Modell. Bei fehlender Freigabe bleiben die bisherigen lokalen Prüfungen aktiv.');
    node(body,'a','KI-Einstellungen und Kosten öffnen').href='#ai22';
    node(body,'h4','Rechte für automatische Importe');
    const permissions=node(body,'div','','schedule-fields');
    const repair=check(permissions,'Belegte Schäden auf Arbeitskopien reparieren',o.permissions.repair);
    const rename=check(permissions,'Ausgabe und Künstler auf MP3-Kopien berichtigen',o.permissions.rename);
    const permit=check(permissions,'Automatische Übernahme nach Importprüfung erlauben',o.permissions.import);
    const add=check(permissions,'Neue offizielle Alben überwachter Künstler überwacht anlegen',o.permissions.add);
    note(body,'Diese Rechte gelten auch bei ausgeschalteter Neubewertung. Die Namenskorrektur erfordert Reparaturrecht und aktivierte Tags. Neue Alben erfordern einen vollständigen Download mit eindeutigen Kennungen. Es wird keine Suchaktion ausgelöst.');
    note(body,'Die KI kann keine Löschung auslösen. Löschfreigaben und Sicherungen verwaltest du in „Papierkorb und Wiederherstellung“.');
    button(body,'Papierkorb und Wiederherstellung anzeigen',()=>{
      const section=document.getElementById('ba-recovery50');
      if(!section)throw new Error('Bereich noch nicht geladen.');
      section.open=true;
      section.scrollIntoView({block:'start'});
    });
    const panel=controls(body);
    button(panel,'Prüfregeln speichern',async()=>{
      const seconds=Number(interval.value);
      if(!Number.isInteger(seconds)||seconds<300||seconds>604800)throw new Error('300 bis 604800 Sekunden eingeben.');
      if(second.checked&&!ai.checked)throw new Error('Für die Zweitmeinung die Analyse einschalten.');
      if(add.checked&&(!catalogue.checked||!permit.checked))throw new Error('Katalogprüfung und Importrecht für neue Alben aktivieren.');
      const options={enabled:enabled.checked,interval:seconds,ai:ai.checked,second:second.checked,
        catalogue:catalogue.checked,fingerprints:fingerprints.checked,
        permissions:{repair:repair.checked,rename:rename.checked,import:permit.checked,add:add.checked}};
      if(!confirm('Diese Rechte für das aktuelle Musikprofil und seine Eingänge speichern?'+
          (ai.checked?' Die freigegebenen KI-Modelle können Kosten verursachen.':'')+
          (add.checked?' Neue, belegte Alben werden in Lidarr überwacht angelegt.':'')))return;
      show(await call('pipeline46_save',{revision:data.revision,confirmed:true,options}),'Prüfregeln gespeichert.');
    });
    button(panel,'Ansicht neu laden',()=>load());
    for(const [key,title] of [['sources','Betroffene Quellen'],['releases','Wiederkehrende Ausgaben'],['issues','Häufige Fehler']]){
      const entries=data.patterns[key];
      if(!entries.length)continue;
      const section=fold(body,title);
      for(const entry of entries)note(section,entry.name+' · '+entry.count+' Fälle');
    }
    if(data.rules.length){
      const section=fold(body,'Gespeicherte Entscheidungen · '+data.rules.length);
      for(const rule of data.rules){
        note(section,[rule.source,rule.title,rule.release].join(' · '));
        button(section,'Regel entfernen',()=>modify('forget',rule,'Diese Entscheidung vergessen?'));
      }
    }
    node(body,'h4','Zuletzt geprüfte Importe');
    if(!data.records.length)note(body,'Noch keine automatischen Bewertungen.');
    for(const item of data.records){
      const info=fold(body,[item.label,item.source,item.artist,item.title].filter(Boolean).join(' · '));
      note(info,[date(item.at),item.issue,item.probe,item.catalogue,item.hint,item.release].filter(Boolean).join(' · '));
      if(item.next)note(info,'Erneut prüfen ab '+date(item.next));
      const fp=item.fingerprint;
      if(fp)note(info,[(item.tracks||0)+' Titel',(item.repairs||0)+' korrigiert',
        (fp.indexed||0)+' Fingerabdrücke neu',(fp.cached||0)+' wiederverwendet',
        (fp.sample||0)+' ähnliche Ausschnitte',(item.duplicates||0)+' Dublettenhinweise',
        (fp.unavailable||fp.skipped)?'Fingerabdrücke teils nicht verfügbar':'',
        fp.index_error?'Medienindex nicht vollständig':''].filter(Boolean).join(' · '));
      const recognition=item.recognition;
      if(recognition){
        note(info,[recognition.processed+' von '+recognition.requested+' Titeln durch KI geprüft',
          recognition.identified+' Namensvorschläge',(recognition.albums||0)+' passende Ausgaben in Lidarr'].join(' · '));
        for(const song of recognition.tracks||[])note(info,[song.artist,song.title,song.album,'Lidarr #'+song.track].join(' · '));
        for(const hint of recognition.examples||[]){
          note(info,[hint.artist,hint.title,hint.album,hint.model,hint.cached?'Cache':'',hint.matches?hint.matches+' Klangtreffer':'',hint.reason].filter(Boolean).join(' · '));
        }
      }
      const a=item.ai;
      if(a?.model){
        note(info,[a.provider,a.model,Math.round(a.confidence*100)+' %',a.reason,a.warning].filter(Boolean).join(' · '));
        if(a.second)note(info,[a.second,a.second_reason].filter(Boolean).join(' · '));
        const basis={provider:'Anbieterbeleg',estimate:'nach Modellpreis berechnet',reserved:'reservierte Obergrenze',unknown:'Preis unbekannt',cache:'Cache'};
        if(a.cached)note(info,'Bewertung aus dem Cache.');
        else {
          const sources=(a.basis||[]).map(k=>basis[k]||basis.unknown);
          const cost=sources.includes(basis.unknown)||!Number.isFinite(a.cost)?'':a.cost.toLocaleString('de-DE',{maximumFractionDigits:8});
          note(info,[a.tokens+' erfasste Tokens',cost?'Kosten '+cost:'',...sources,'Alle Anfragen und Ersatzmodelle unter „KI“'].filter(Boolean).join(' · '));
        }
      }
      if(a?.error)note(info,a.error);
      if(item.cleanup)note(info,'Arbeitskopie manuell prüfen · '+item.cleanup);
      if(!item.retryable||!o.enabled||s.stale)continue;
      const actions=controls(info);
      button(actions,'Erneute Prüfung vormerken',()=>modify('retry',item,'Im nächsten zulässigen Medienfenster erneut prüfen?'));
      if(item.binding){
        button(actions,'Ausgabe immer manuell prüfen',()=>modify('rule',item,'Diese Ausgabe bei derselben Quelle künftig manuell prüfen?','hold'));
        if(item.kind==='watch')for(const choice of item.candidates||[]){
          if(!choice.exact)continue;
          button(actions,'Bevorzugen · '+choice.artist+' · '+choice.title+' · '+choice.edition,()=>modify('rule',item,
            'Diese Ausgabe bei derselben Quelle bevorzugen? Alle Prüfungen bleiben aktiv.',choice.id));
        }
      }
    }
    const pages=controls(body);
    if(data.offset>0)button(pages,'Vorherige Prüfungen',()=>load(Math.max(0,data.offset-25)));
    if(s.records>data.offset+25)button(pages,'Weitere Prüfungen',()=>load(data.offset+25));
  }
  button(body,'Prüfregeln und Verlauf laden',()=>load());
};
