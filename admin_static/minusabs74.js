/* Native MinusPod delivery. Server settings and approvals live for this visit only. */
(() => {
  'use strict';
  const base = '/api/minusabs74/';
  const fields = {
    enabled:'Neue fertige Folgen übergeben', syncSubscribed:'Abonnierte Podcasts', syncYoutube:'YouTube',
    syncLocal:'Lokale Feeds', updateMaxEpisodes:'Grenze auch an bestehende Podcasts senden',
    enforceEpisodeLimit:'Ältere zugestellte Folgen samt Dateien nach jeweiligem ABS-Limit löschen',
    removeOnDelete:'Nach Feed-Löschung auch den ABS-Katalogeintrag entfernen'
  };
  const names = {access:'MinusPod-Zugang', target:'ABS-Adminzugang', clear:'Schlüssel entfernen',
    settings:'Übergabeeinstellungen', feed:'Downloadregeln', sync:'Synchronisation'};
  const states = {off:'Ausgeschaltet',blocked:'Blockiert',error:'Fehler',pending:'Ausstehend',idle:'Eingerichtet'};
  const modes = {keep:'Abruf unverändert lassen', push:'Nur MinusPod übergibt', abs:'Nur ABS ruft RSS ab', manual:'Nur manuell'};
  const kinds = {subscribed:'Abo', youtube:'YouTube', local:'Lokal'};
  let generation = 0, active, timer;
  function add(root, tag, value, cls) {
    const node=element(tag, cls, value);
    root.append(node);
    return node;
  }
  function details(root, title) {
    const box=add(root,'details','','podcast-settings');
    add(box,'summary',title);
    return box;
  }
  function button(root, text, action, primary=false) {
    const node=add(root,'button',text,primary?'primary':'secondary');
    node.type='button';
    node.onclick=action;
    return node;
  }
  function field(root, title, type='text', value='') {
    const input=add(add(root,'label',title),'input');
    input.type=type;
    input.autocomplete=type==='password'?'new-password':'off';
    input.spellcheck=false;
    input.value=value;
    if(type==='number') Object.assign(input,{min:0,max:1000,step:1,required:true});
    return input;
  }
  function tick(root, title, checked=false) {
    const row=add(root,'label','','checkbox-label');
    const input=add(row,'input');
    input.type='checkbox';
    input.checked=checked;
    add(row,'span',title);
    return input;
  }
  function select(root, title, items, value) {
    const node=add(add(root,'label',title),'select');
    choices(node,items,value);
    return node;
  }
  function choices(node,items,value) {
    node.replaceChildren();
    for(const [key,text] of Object.entries(items)) add(node,'option',text).value=key;
    node.value=value;
  }
  function cards(root, data) {
    const list=add(root,'dl','','service26-values');
    for(const [title,value] of data) {
      const row=add(list,'div');
      add(row,'dt',title);
      add(row,'dd',value??'–');
    }
  }
  function date(value) {
    return value?new Date(value).toLocaleString('de-DE'):'Noch kein Nachweis';
  }

  window.initMinusAbs74=async root=>{
    const id=++generation;
    clearTimeout(timer);
    active?.replaceChildren();
    active=root;
    if(!root) return;
    let busy=false, pending, lastData;
    const live=()=>id===generation && root.isConnected && state.authenticated && state.page==='podcasts';
    if(!live())return;
    const box=add(root,'section','','panel service26');
    const head=add(box,'div','','panel-head');
    const heading=add(head,'div');
    add(heading,'p','AUDIOÜBERGABE','eyebrow');
    add(heading,'h2','MinusPod → Audiobookshelf');
    const flag=badge('Lädt …','');
    head.append(flag);
    add(box,'p','MinusPod meldet fertige Folgen an. Audiobookshelf (ABS) lädt das Audio über die geschützte Feedadresse. Der Hörstand wird getrennt abgeglichen.','muted');
    const message=add(box,'p','','help');
    message.setAttribute('role','status');
    const body=add(box,'div');
    const approval=add(box,'div','','service26-approval');
    approval.hidden=true;
    function clear() {
      clearTimeout(timer);
      pending=null;
      approval.replaceChildren();
      approval.hidden=true;
    }
    function text(value,error=false) {
      message.textContent=value;
      message.className=error?'notice error':'help';
    }
    function feedback(value,error=false) {
      text(value,error);
      message.scrollIntoView?.({block:'nearest'});
    }
    function status(value, cls='') {
      flag.className='badge '+cls;
      flag.textContent=value;
    }
    async function perform(task) {
      if(busy||!live())return;
      busy=true;
      text('Prüfung läuft …');
      const controls=[...box.querySelectorAll('button:enabled,input:enabled,select:enabled')];
      controls.forEach(n=>n.disabled=true);
      box.setAttribute('aria-busy','true');
      try { await task(); }
      catch(error) {
        if(live()) {
          status('Prüfung nötig','warning');
          feedback(error.message || 'Anfrage fehlgeschlagen.',true);
        }
      } finally {
        controls.forEach(n=>{if(n.isConnected)n.disabled=false;});
        busy=false;
        box.removeAttribute('aria-busy');
      }
    }
    async function load(compare=false,notice='') {
      clear();
      const data=await api(base+'refresh',{compare});
      if(!live())return;
      render(data);
      text(notice);
    }
    body.oninput=()=>{clear(); text('Ungespeicherte Eingaben. Nur die jeweils geprüfte Auswahl wird übernommen.');};
    function test(proposal) {
      return perform(async()=>{
        clear();
        const result=await api(base+'test',{proposal});
        if(!live())return;
        if(!result.tested)throw new Error('Zugang nicht bestätigt.');
        feedback((proposal.kind==='access'?'MinusPod-API erreichbar und angemeldet.':'ABS-Adminzugang von MinusPod bestätigt.')+
          ' Noch nichts gespeichert.');
      });
    }
    function review(proposal) {
      return perform(async()=>{
        clear();
        const {preview}=await api(base+'preview',{proposal});
        if(!live())return;
        text('');
        pending={proposal,token:preview.token};
        approval.hidden=false;
        add(approval,'h3','Auswirkungen prüfen');
        for(const line of preview.lines) add(approval,'p',line);
        for(const warning of preview.warnings) add(approval,'p',warning,'warning');
        const risk=preview.warnings.length?tick(approval,'Ich habe die Auswirkungen geprüft und gebe sie frei.'):null;
        const buttons=add(approval,'div','','card-actions');
        const submit=button(buttons,proposal.kind==='sync'?'Lauf jetzt freigeben':'Änderung freigeben',async()=>{
          if(!pending || pending.token!==preview.token || (risk&&!risk.checked))return;
          return perform(async()=>{
            const payload={...pending,confirm:true,acceptRisk:!!risk};
            clear();
            const endpoint=proposal.kind==='sync'?'sync':'apply';
            let result;
            try { result=await api(base+endpoint,payload); }
            catch(err) {
              if(!live())return;
              try {
                const state=await api(base+'state',{});
                if(live())render(state);
              } catch { /* Preserve original receipt error. */ }
              throw err;
            }
            if(!live())return;
            render(result);
            const note=proposal.kind==='ack'?'Prüfung quittiert.':result.last?.ok===false?
              'Lauf nicht abgeschlossen. Details im letzten Ergebnis.':'Freigabe verarbeitet.';
            text(note);
            if(result.configured) {
              try {await load(proposal.kind==='feed'||proposal.kind==='sync',note);}
              catch {if(live())text(note+' Stand bitte erneut abrufen.',true);}
            }
            if(live())head.scrollIntoView?.({block:'nearest'});
          });
        },true);
        if(risk) {
          submit.disabled=true;
          risk.onchange=()=>{submit.disabled=!risk.checked;};
        }
        button(buttons,'Abbrechen',()=>{clear();text('Keine Änderung vorgenommen.');});
        timer=setTimeout(()=>{if(live()){clear();text('Die fünf Minuten gültige Vorschau ist abgelaufen.');}},300000);
        approval.scrollIntoView?.({block:'nearest'});
      });
    }
    function credentials(parent, data, own) {
      const group=details(parent,own?'Eigener MinusPod-API-Zugang':'ABS-Adminzugang in MinusPod');
      group.open=own?!data.configured:!data.settings.apiKeyConfigured;
      add(group,'p',own?'Dieser Zugang gilt nur für die Audioübergabe und funktioniert unabhängig von PinePods. Ohne eigenen Zugang wird das aktive MinusPod-Profil verwendet.':
        'Den eigenen ABS-Adminschlüssel nur an MinusPod übermitteln. Das persönliche Konto für Hörstände bleibt getrennt. Leere Felder behalten die bisherigen Werte bei.','help');
      if(!own && data.server)add(group,'p','In MinusPod gespeicherter Server · '+data.server);
      const grid=add(group,'div','','schedule-fields');
      const url=field(grid,own?'MinusPod-Server-URL':'ABS-Server-URL aus Sicht von MinusPod','url');
      url.placeholder=own?'https://minuspod.example.org':'https://abs.example.org';
      const secret=field(grid,own?'MinusPod-API-Token':'Neuer ABS-Adminschlüssel','password');
      secret.maxLength=8192;
      add(group,'p','Bei HTTP werden Zugangsdaten im Netz unverschlüsselt übertragen. Die endgültige Serveradresse ohne Weiterleitung verwenden.','help');
      const value=()=>own?{kind:'access',url:url.value.trim(),secret:secret.value}:
        {kind:'target',serverUrl:url.value.trim(),apiKey:secret.value,revision:data.revision};
      const controls=add(group,'div','','card-actions');
      button(controls,'Zugang testen',()=>test(value()));
      button(controls,'Zugang prüfen und vormerken',()=>review(value()));
      if(own&&data.dedicated)button(controls,'Eigenen Zugang entfernen',()=>review({kind:'forget'}));
      if(!own&&!data.settings.enabled&&data.settings.apiKeyConfigured)
        button(controls,'Adminschlüssel entfernen',()=>review({kind:'clear',revision:data.revision}));
    }
    function settings(parent,data) {
      const cfg=data.settings;
      const group=details(parent,'Bibliothek, Quellen und Aufbewahrung');
      const inputs={};
      inputs.enabled=tick(group,fields.enabled,cfg.enabled);
      add(group,'p','Nur Folgen, deren Verarbeitung nach dem Einschalten endet, werden übergeben. Neue Podcasts können in ABS mit eigenem Autodownload angelegt werden.','help');
      const grid=add(group,'div','','schedule-fields');
      const libraries={'':'Auswählen'};
      for(const [key,lib] of Object.entries(data.libraries))libraries[key]=lib.name+' · '+key;
      if(cfg.libraryId&&!libraries[cfg.libraryId])libraries[cfg.libraryId]='Unbestätigt · '+cfg.libraryId;
      const library=select(grid,'Podcastbibliothek',libraries,cfg.libraryId);
      const folder=select(grid,'Ordner-ID',{},'');
      function folders() {
        const ids=data.libraries[library.value]?.folders||[];
        const items={'':'Auswählen'};
        for(const id of ids)items[id]=id;
        const saved=library.value===cfg.libraryId?cfg.folderId:'';
        if(saved&&!items[saved])items[saved]='Unbestätigt · '+saved;
        choices(folder,items,saved||(ids.length===1?ids[0]:''));
      }
      library.onchange=folders;
      folders();
      const address=select(grid,'Feedadresse',{local:'MinusPod-Basisadresse',remote:'Culvert-Fernzugriff'},cfg.address);
      const keep=field(grid,'Folgen je Podcast · 0 bis 1000','number',cfg.maxEpisodesToKeep);
      add(group,'h3','Freigegebene Quellen');
      for(const [key,title] of Object.entries(fields))if(key!=='enabled')inputs[key]=tick(group,title,cfg[key]);
      add(group,'p','0 bedeutet unbegrenzt. Beim Anlegen kann ABS die Vorgabe ignorieren. Beim Löschen zugestellter Folgen gilt die jeweilige ABS-Grenze. Auch ungehörte Dateien können entfallen.','help');
      button(group,'Einstellungen prüfen',()=>{
        if(!keep.reportValidity())return;
        const values=Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.checked]));
        return review({kind:'settings',revision:data.revision,settings:{...values,libraryId:library.value,
          folderId:folder.value,address:address.value,maxEpisodesToKeep:+keep.value}});
      });
    }
    function absOnly(parent,report) {
      add(parent,'h3','RSS-Abruf in Audiobookshelf');
      cards(parent,[['Podcasts',report.total],['ABS-Autodownload an',report.automatic],
        ['Mögliche Doppelabrufe',report.possible],['Mehrfache Episoden im Katalog',report.duplicate],
        ['Ungeprüft',report.unknown]]);
      if(report.partial)add(parent,'p','Teilprüfung. Einzelne Podcasts konnten nicht vollständig gelesen werden.','warning');
      add(parent,'p','Ein MinusPod-Feed oder eine frühere Folge von MinusPod kann mit dem automatischen RSS-Abruf zusammenfallen. ABS zeigt weder die aktuelle Direktübergabe noch den Auslöser eines Downloads. Auch mehrere Katalogeinträge belegen keinen doppelten Download.','help');
      if(report.possible)add(parent,'p','Prüfe zuerst in MinusPod, ob dieser Podcast direkt an diese ABS-Bibliothek übergeben wird. Nur dann den ABS-Autodownload für diesen Podcast ausschalten.','warning');
      const filter=select(parent,'Podcasts anzeigen',{all:'Alle',possible:'Mögliche Doppelabrufe',
        duplicate:'Mehrfache Episoden im Katalog',partial:'Unvollständig geprüft'},report.possible?'possible':'all');
      const list=add(parent,'ul','','service26-review');
      function show() {
        list.replaceChildren();
        for(const row of report.rows) {
          if(filter.value!=='all'&&!row[filter.value])continue;
          const parts=[row.title,'ABS-Autodownload '+(row.auto===null?'ungeprüft':row.auto?'an':'aus')];
          if(row.feed)parts.push('MinusPod-Feed');
          if(row.episodes)parts.push(row.episodes+' Folgen mit MinusPod-Adresse');
          if(row.possible)parts.push('Doppelabruf möglich');
          if(row.duplicate)parts.push(row.duplicate+' Episoden mehrfach im Katalog');
          if(row.partial&&row.auto!==null)parts.push('Feed oder Folgenliste unvollständig');
          add(list,'li',parts.join(' · '));
        }
        if(!list.children.length)add(list,'li','Keine Podcasts in dieser Auswahl.','muted');
      }
      filter.onchange=show;
      show();
    }
    function comparison(parent,data) {
      const report=data.report;
      add(parent,'h3','Downloadkontrolle');
      cards(parent,[['MinusPod-Feeds',report.feeds],['In ABS geprüft',report.checked],['Doppelte Automatik',report.overlap],
        ['Ohne feste Zuordnung',report.noPin],['Ohne ABS-Limit',report.unlimited],['Audio im Katalog',report.audio],
        ['In der Warteschlange',report.queued],['Ohne Audionachweis',report.unverified],['Mehrfache Episoden',report.duplicate]]);
      if(report.partial)add(parent,'p','Teilprüfung. Einzelne Feeds oder Episoden konnten nicht ausgewertet werden.','warning');
      if(report.overlap)add(parent,'p','MinusPod-Übergabe und ABS-Autodownload sind für dieselben Feeds eingestellt. Ein doppelter Download ist damit nicht belegt. Bei funktionierender Direktübergabe „Nur MinusPod übergibt“ prüfen.','warning');
      add(parent,'p',report.missing+' Feeds ohne zugehöriges ABS-Abo · '+report.ambiguous+
        ' uneindeutige Adressen · '+report.unmatched+' weitere ABS-Feeds ohne MinusPod-Treffer.','help');
      add(parent,'p','Verglichen werden verarbeitete Folgen über Feed- und Episodenkennung mit einer positiven Dateigröße im ABS-Katalog. MinusPod liefert kein Einzeljournal. Alte, entfernte oder noch nicht übergebene Folgen und abweichende Culvert-Kennungen können ohne Nachweis bleiben.','help');
      add(parent,'p','Fehlende Zuordnungen für den Hörstand unter MinusPod → Feeds zuordnen prüfen. Downloadregeln benötigen zusätzlich Schreibrechte im persönlichen ABS-Profil.','help');
      const filter=select(parent,'Feeds anzeigen',{all:'Alle',overlap:'Doppelte Automatik',noPin:'Ohne feste Zuordnung',
        unlimited:'Ohne ABS-Limit',problem:'Zuordnung oder Audio prüfen'},'all');
      const list=add(parent,'div');
      function show() {
        clear();
        list.replaceChildren();
        const selected=report.rows.filter(row=>filter.value==='all'||(filter.value==='overlap'&&row.overlap)||
          (filter.value==='noPin'&&row.pin===false&&row.kind==='subscribed')||(filter.value==='unlimited'&&row.limit===0)||
          (filter.value==='problem'&&(row.problem||row.duplicate||row.unverified||row.wrongAddress)));
        if(!selected.length)add(list,'p','Keine Feeds in dieser Auswahl.','muted');
        for(const row of selected) {
          const notes=[];
          if(row.overlap)notes.push('Doppelte Automatik');
          if(row.pin===false&&row.kind==='subscribed')notes.push('Zuordnung fehlt');
          if(row.wrongAddress)notes.push('Adresswahl prüfen');
          if(row.problem||row.duplicate)notes.push('Prüfen');
          const line=details(list,[row.title,...notes].join(' · '));
          if(row.problem)add(line,'p',row.problem,'warning');
          add(line,'p',kinds[row.kind]+' · MinusPod '+(row.excluded?'ausgeschlossen':row.push?'aktiv':'inaktiv')+
            (row.auto===undefined?'':' · ABS-Autodownload '+(row.auto?'an':'aus')+' · Grenze '+(row.limit||'unbegrenzt')));
          if(row.audio!==undefined)add(line,'p',row.audio+' von '+row.ready+' Folgen mit Audio · '+row.queued+
            ' vorgemerkt · '+row.unverified+' ohne Nachweis · '+row.duplicate+' mehrfach','help');
          if(row.sample?.length) {
            const episodes=details(line,'Folgen prüfen ('+row.sample.length+' von '+row.ready+')');
            const rows=add(episodes,'ul','','service26-review');
            for(const episode of row.sample)add(rows,'li',episode.title+' · '+episode.state);
          }
          if(row.downloading)add(line,'p','Laufende oder vorgemerkte Downloads zuerst abwarten.','warning');
          if(!row.editable)continue;
          const grid=add(line,'div','','schedule-fields');
          const mode=select(grid,'Automatischer Download',modes,'keep');
          const limit=field(grid,'ABS-Aufbewahrung · 0 bis 1000','number',row.limit);
          if(row.canUpdate===false) {
            add(line,'p','ABS erlaubt nur Lesen. Nur den MinusPod-Ausschluss ändern oder die ABS-Berechtigungen prüfen.','warning');
            limit.disabled=true;
            for(const opt of mode.options) if(opt.value!=='keep')opt.disabled=(opt.value==='abs')!==row.auto;
          }
          button(line,'Regeln für diesen Feed prüfen',()=>{
            if(limit.reportValidity())return review({kind:'feed',id:row.id,revision:data.revision,
              feedRevision:row.revision,mode:mode.value,limit:+limit.value});
          });
        }
      }
      filter.onchange=show;
      show();
    }
    function render(data) {
      clear();
      body.replaceChildren();
      lastData=data;
      const s=data.status,cfg=data.settings;
      const check=data.absReport;
      status(data.pending?'Bestätigung offen':check?(check.partial?'ABS teilweise geprüft':'ABS geprüft'):
        !data.configured?'MinusPod-Zugang fehlt':!s?'Noch nicht geprüft':
        data.libraryIssue||s.issue||data.comparisonIssue?'Prüfung nötig':states[s.state],
        data.pending||(check?check.partial||check.possible||check.duplicate:
          !data.configured||data.libraryIssue||s?.issue||data.comparisonIssue||data.report?.overlap)?'warning':'');
      if(data.pending) {
        add(body,'p',names[data.pending.kind]+' nicht bestätigt. Bitte beide Dienste prüfen. Es erfolgt keine automatische Wiederholung.','warning');
        for(const line of data.pending.lines||[])add(body,'p',line,'help');
        button(body,'Nach eigener Prüfung quittieren',()=>review({kind:'ack'}));
      }
      if(data.paused)add(body,'p','Books & Audio ist pausiert. Die native Automatik in MinusPod läuft unabhängig davon.','warning');
      if(data.host)add(body,'p',(data.dedicated?'Eigener Zugang':'MinusPod-Profil')+' · '+data.host,'help');
      if(data.last) {
        const r=data.last;
        add(body,'p',names[r.kind]+' · '+date(r.at*1000)+' · '+(r.ok?'Bestätigt':r.issue),r.ok?'help':'warning');
        if(r.kind==='sync')add(body,'p','Lauf '+(r.ran?'gestartet':'nicht gestartet')+' · '+r.created+' neu · '+r.pushed+
          ' übergeben · '+r.updated+' geändert · '+r.removed+' entfernt · '+r.trimmed+' Folgen gelöscht.','help');
      }
      const actions=add(body,'div','','card-actions');
      button(actions,'ABS-Autodownload prüfen',()=>perform(async()=>{
        clear();
        const result=await api(base+'refresh',{absOnly:true});
        if(live()){render(result);text('Nur Audiobookshelf gelesen. Keine Einstellungen geändert.');}
      }),!data.configured);
      if(data.configured) {
        button(actions,'Status abrufen',()=>perform(()=>load()),true);
        button(actions,'Downloads vergleichen',()=>perform(()=>load(true)));
      }
      add(body,'p','Die ABS-Prüfung liest nur deine persönliche Podcastbibliothek. Dafür ist kein MinusPod-Zugang erforderlich.','help');
      if(check)absOnly(body,check);
      if(s) {
        if(s.issue)add(body,'p',s.issue,'warning');
        if(data.libraryIssue)add(body,'p',data.libraryIssue,'warning');
        if(data.comparisonIssue)add(body,'p',data.comparisonIssue,'warning');
        cards(body,[['Übergabe',states[s.state]],['Podcasts',s.podcasts],['Übergeben oder vorhanden',s.episodes],
          ['Letzter Erfolg',date(s.lastSuccessAt)],['Eingeschaltet seit',date(s.enabledAt)],['Feed-Schlüssel',cfg.feedAuthEnabled?'Aktiv':'Aus']]);
        if(s.nextAttemptAt)add(body,'p','Nächster Versuch · '+date(s.nextAttemptAt));
        if(cfg.enabled&&!data.pending&&!data.paused&&!data.libraryIssue)
          button(body,'Einmaligen Lauf prüfen',()=>review({kind:'sync',revision:data.revision}));
      }
      credentials(body,data,true);
      if(s) {
        credentials(body,data,false);
        settings(body,data);
        if(data.report)comparison(body,data);
      }
    }
    await perform(async()=>{
      const initial=await api(base+'state',{});
      if(live()){render(initial);text('');}
    });
    if(live()&&!lastData)button(body,'Erneut laden',()=>window.initMinusAbs74(root));
  };
})();
