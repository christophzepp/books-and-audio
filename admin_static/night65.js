/* Host-managed, serial plan. Edges can only require additional positive evidence. */
window.BAnight65 = function(root, data, call, render) {
  'use strict';
  const n = data.night65;
  const add = (p, tag, text='', cls='') => {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = cls;
    p.append(node);
    return node;
  };
  const time = stamp => new Date(stamp * 1000).toLocaleTimeString('de-DE', {
    timeZone:'Europe/Berlin', hour:'2-digit', minute:'2-digit'
  });
  const date = stamp => new Date(stamp * 1000).toLocaleDateString('de-DE', {timeZone:'Europe/Berlin'});
  const length = seconds => seconds >= 60 ? Math.ceil(seconds/60)+' Min.' : seconds+' Sek.';
  const label = {
    ta_metadata:'TubeArchivist · Metadaten', ta_thumbnails:'TubeArchivist · Bilder', tdarr_video:'Tdarr · Videos',
    jellyfin_library:'Jellyfin · Bibliothek', jellyfin_intros:'Jellyfin · Intros', jellyfin_chapters:'Jellyfin · Kapitel',
    jellyfin_trickplay:'Jellyfin · Vorschaubilder', jellyfin_segments:'Jellyfin · Segmente',
    bazarr_health:'Bazarr · Systemtest', bazarr_movies:'Bazarr · Filme', bazarr_series:'Bazarr · Serien',
    bazarr_missing_movies:'Bazarr · Fehlende Filmuntertitel', bazarr_missing_series:'Bazarr · Fehlende Serienuntertitel',
    bazarr_upgrades:'Bazarr · Verbesserungen', bookorbit_audiobooks:'BookOrbit · Hörbücher', bookorbit_books:'BookOrbit · Bücher'
  };
  const name = key => label[key] || key[0].toUpperCase()+key.slice(1).replace('_files',' · Ordner');
  const results = {
    verified:'Bestätigt', unverified:'Beleg offen', running:'Läuft oder wartet', uncertain:'Ausführung unklar',
    deferred:'Zurückgestellt', blocked:'Blockiert', failed:'Fehlgeschlagen', completed:'Bestätigt', not_run:'Planmäßig entfallen'
  };
  const panel = add(root,'section','','panel');
  add(panel,'h2','Laufzeit und Abhängigkeiten');
  if (n.error) {add(panel,'p',n.error,'notice'); return;}
  const measured = n.rows.filter(r=>r.samples).length;
  const verdict = n.stopped ? 'Lauf abgebrochen oder ungeklärt'
    : !n.ready ? 'Host nicht bereit' : data.config.paused ? 'Planung pausiert'
    : n.same && !n.active && ['running','deferred','blocked','failed','unverified'].includes(n.extras.neutarr_tail)
      ? 'Medienphasen beendet · Nachsuche '+results[n.extras.neutarr_tail]
    : n.same && !n.active ? 'Medienphasen beendet'
    : n.risks.length ? 'Zeitplan gefährdet' : n.playback || n.storage ? 'Freigabe offen' : 'Im Zeitfenster';
  add(panel,'p','Hauptlauf am '+date(n.start)+' · '+time(n.start)+' bis '+time(n.deadline)+' Uhr · Berliner Zeit','help');
  const metrics = add(panel,'div','','schedule-fields');
  for(const [title, value] of [
    [verdict, n.eta ? (n.same && !n.active ? 'Ende ' : 'Prognose ')+time(n.eta)+' Uhr' : 'Ende offen'],
    ['Zeitreserve',n.eta ? (n.eta > n.deadline ? '−' : '')+length(Math.abs(n.deadline-n.eta)) : 'Unbekannt'],
    ['Aus bisherigen Läufen', measured+' von '+n.rows.length+' Aufgaben']
  ]) {
    const item = add(metrics,'div');
    add(item,'div',title,'help');
    add(item,'strong',value);
  }
  if(n.risks.length) add(panel,'p',n.risks.length+' Aufgaben mit Fristrisiko oder offenem Ergebnis. Erste betroffene Aufgabe ist '+name(n.risks[0])+'.','notice');
  const findings = data.night69?.facts;
  if(findings?.first_issue && findings.receipts==='current'){
    const first=n.rows.find(row=>row.id.replaceAll('-','_')===findings.first_issue);
    if(first)add(panel,'p','Erste offene Phase im letzten Lauf · '+name(first.id)+' · '+(results[first.result]||'Beleg offen')+
      (first.cause?' · '+first.cause:''),'notice');
  }
  if(!n.same && findings)add(panel,'p','Die Prognose gilt für den nächsten Lauf. Die folgende Tabelle enthält auch die zuletzt gemeldeten Ergebnisse.','help');
  add(panel,'p','Die Prognose summiert die Dauer, die bei 80 % der belegten Läufe ausreichte. Ohne Messung gilt die Obergrenze. Ab drei Messungen passt der Host die Startreserve an. Wartezeiten können den Abschluss verschieben.','help');
  const guards = add(panel,'div','','connection-detail');
  for(const text of [
    n.playback ? 'Wiedergabe aktiv oder unklar' : 'Keine Wiedergabe gemeldet',
    n.storage ? 'Speicherfreigabe offen' : 'Keine Speicherwartung gemeldet',
    'Kopia 01:30'+(n.confirmed?' · bestätigt '+date(n.confirmed)+' '+time(n.confirmed):' · Beleg offen'),
    'SnapRAID 04:00', 'Tdarr bis 00:00'
  ]) add(guards,'span',text);
  const receipts = add(panel,'details','','record');
  const verified = n.rows.filter(r=>r.result==='verified').length;
  add(receipts,'summary','Ergebnisse vom '+date(n.observed)+' · '+verified+' bestätigt');
  add(receipts,'p','NeutArr vorab · '+(results[n.extras.neutarr_evening] || 'Beleg offen')+
    ' · Nachsuche nach Kopia · '+(results[n.extras.neutarr_tail] || 'Beleg offen')+'. Beide liegen außerhalb der Prognose.','help');
  const table = add(add(receipts,'div','','table-scroll'),'table','','book-table');
  const head = add(add(table,'thead'),'tr');
  for(const h of ['Aufgabe','Dauer · Messungen','Prognose','Start vor','Ergebnis · Istzeit']) add(head,'th',h).scope='col';
  const body = add(table,'tbody');
  for(const row of n.rows) {
    const line = add(body,'tr');
    add(line,'th',name(row.id)).scope='row';
    add(line,'td',length(row.seconds)+' · '+(row.samples || 'Obergrenze'));
    add(line,'td',row.begin ? time(row.begin)+' – '+time(row.finish) : '–',row.risk?'danger':'');
    add(line,'td',time(row.latest));
    const cell = add(line,'td');
    add(cell,'span',results[row.result] || 'Kein Beleg',row.result==='verified'?'badge good':'badge warning');
    if(row.elapsed) add(cell,'span',' '+length(row.elapsed));
    if(row.retried) add(cell,'div','Freigabe erneut geprüft','help');
    if(row.cause) add(cell,'div',row.cause,'help');
  }
  const editor = add(panel,'details','','record');
  const summary = add(editor,'summary');
  add(editor,'p','Wähle zuerst eine Voraussetzung und dann eine spätere Aufgabe. Der Pfeil verlangt einen bestätigten Erfolg. Zum Entfernen den Pfeil anklicken. Der Host liest die Änderungen beim nächsten Hauptlauf.','help');
  add(editor,'p','Die nummerierten Schritte zeigen den regulären Ablauf. Bei Wiedergabe kann der Host unabhängige Buchprüfungen vorziehen. Die Leerlaufprüfung von Tdarr bleibt verpflichtend.','help');
  if(n.pending) add(editor,'p','Der letzte Lauf hat diesen Stand noch nicht bestätigt.','notice');
  const stage = add(editor,'div');
  const status = add(editor,'p','','help');
  status.setAttribute('role','status');
  const nodes = add(editor,'div','','card-actions');
  const toolbar = add(editor,'div','','card-actions');
  const button = (parent,text,fn,cls='secondary')=>{
    const b = add(parent,'button',text,cls);
    b.type = 'button';
    b.onclick = fn;
    return b;
  };
  const original = JSON.stringify(n.edges);
  let graph = n.edges.slice(), from = null, saving = false;
  const reset = button(toolbar,'Änderungen verwerfen',()=>{graph=n.edges.slice();from=null;draw();});
  const save = button(toolbar,'Abhängigkeiten speichern',async()=>{
    if(saving || !n.ready) return;
    saving=true;
    draw();
    try {
      await call('dependencies65',{revision:data.revision,version:n.version,edges:graph});
      await render();
    } catch (error) {
      saving=false;
      draw();
      status.textContent=error.message;
    }
  },'primary');
  function draw(){
    summary.textContent='Abhängigkeiten bearbeiten · '+graph.length+' zusätzliche Verbindungen';
    stage.replaceChildren();
    nodes.replaceChildren();
    const arrows = add(stage,'div','','card-actions');
    if(!graph.length) add(arrows,'span','Bisher gelten nur die festen Hostregeln.','help');
    for(const [i,[a,b]] of graph.entries()){
      const arrow=button(arrows,name(a)+' → '+name(b)+'  ×',()=>{graph.splice(i,1);draw();});
      arrow.setAttribute('aria-label','Verbindung entfernen von '+name(a)+' nach '+name(b));
      arrow.title='Verbindung entfernen';
      arrow.disabled=saving;
    }
    status.textContent = saving?'Speichern …':from===null?'Voraussetzung auswählen.':
      name(n.rows[from].id)+' → Ziel auswählen. Erneut auf die Voraussetzung klicken, um abzubrechen.';
    for(const [i,row] of n.rows.entries()){
      const id=row.id;
      if(i) add(nodes,'span','→','muted').setAttribute('aria-hidden','true');
      const b=button(nodes,(i+1)+' · '+name(id),()=>{
        if(from===null) from=i;
        else {
          if(from!==i) graph.push([n.rows[from].id,id]);
          from=null;
        }
        draw();
        nodes.querySelectorAll('button')[i]?.focus();
      },from===i?'primary':'secondary');
      b.setAttribute('aria-pressed',String(i===from));
      b.disabled=saving||!n.ready||(from===null?i===n.rows.length-1||graph.length>=64:
        i!==from&&(i<from || id==='tdarr_video' || graph.some(([a,c])=>a===n.rows[from].id&&c===id)));
    }
    save.disabled=saving||!n.ready||JSON.stringify(graph)===original||from!==null;
    reset.disabled=saving||JSON.stringify(graph)===original&&from===null;
  }
  draw();
};
