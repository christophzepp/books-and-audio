/* Fetch only on demand. The browser sends receipt identifiers, never file paths. */
window.BArecovery50 = async function(root, call) {
  'use strict';
  function add(parent, tag, title='', cls='') {
    const node=document.createElement(tag);
    node.textContent=title;
    if(cls) node.className=cls;
    parent.append(node);
    return node;
  }
  const note=(parent,text)=>add(parent,'p',text,'help');
  const buttons=parent=>add(parent,'div','','card-actions');
  const date=t=>new Date(t*1000).toLocaleString('de-DE');
  function button(parent,title,fn) {
    const node=add(parent,'button',title,'secondary');
    node.type='button';
    node.onclick=fn;
  }
  const box=add(root,'details','','panel podcast-settings');
  box.id='ba-recovery50';
  add(box,'summary','Papierkorb und Wiederherstellung');
  const msg=add(box,'p');
  msg.setAttribute('role','status');
  const main=add(box,'div');
  let busy=false,loaded=false;
  async function run(action,params={}) {
    if(busy) return;
    busy=true;
    main.setAttribute('inert','');
    msg.className='help';
    msg.textContent='Prüfung läuft …';
    try {
      draw(await call('recovery50_'+action,params));
      loaded=true;
      msg.textContent=action==='status'?'':'Aktion gespeichert. Der aktuelle Stand steht unten.';
    } catch (e) {
      if(action!=='status') {
        try { draw(await call('recovery50_status',{})); } catch { main.replaceChildren(); }
      }
      msg.className='notice error';
      msg.textContent=e.message||'Aktion fehlgeschlagen';
    } finally {
      busy=false;
      main.removeAttribute('inert');
    }
  }
  box.ontoggle=()=>{ if(box.open&&!loaded) run('status'); };
  button(box,'Neu laden',()=>run('status'));
  const purge='ENDGÜLTIG LÖSCHEN';
  const ask=(why,word)=>window.prompt(why+'\nBitte „'+word+'“ eingeben.')===word;
  function settings(data) {
    const form=add(main,'form');
    const fields=add(form,'div','','schedule-fields');
    const inputs={};
    function field(key,title,lo,hi) {
      const label=add(fields,'label',title);
      const input=inputs[key]=add(label,'input');
      input.name=key;
      if(lo===undefined) {
        input.type='checkbox';
        input.checked=data.settings[key];
      } else {
        input.type='number';
        input.value=data.settings[key];
        input.min=lo;
        input.max=hi;
        input.step=1;
        input.required=true;
      }
    }
    field('enabled','Neue geprüfte Downloadkopien automatisch in den Papierkorb verschieben');
    field('auto_purge','Nach Ablauf und erneuter Prüfung automatisch endgültig löschen');
    field('retention_days','Aufbewahrung in Tagen',1,180);
    field('interval','Abstand in Sekunden',60,86400);
    field('max_files','Dateien pro Durchlauf',1,25);
    field('max_mb','MiB pro Durchlauf',1,4096);
    field('stop_after','Stopp nach so vielen Fehlern in Folge',1,5);
    let defer;
    if(data.can_defer){
      defer=add(add(fields,'label','Neuen leeren Musikeingang erst nach Abarbeitung der Warteschlange freischalten'),'input');
      defer.type='checkbox';
      defer.name='wait_for_idle';
    }
    function toggle() {
      if(defer) defer.disabled=!inputs.enabled.checked;
      inputs.auto_purge.disabled=!inputs.enabled.checked;
      if(inputs.auto_purge.disabled) inputs.auto_purge.checked=false;
    }
    inputs.enabled.onchange=toggle;
    toggle();
    note(form,'Zum Fortsetzen erneut freigeben. Kürzere Fristen verkürzen die bei der Verschiebung zugesagte Aufbewahrung nicht. Abschalten lässt den Papierkorb bestehen.');
    add(form,'button','Einstellungen übernehmen','primary').type='submit';
    form.onsubmit=e=>{
      e.preventDefault();
      const values={};
      for(const [key,input] of Object.entries(inputs)) values[key]=input.type==='checkbox'?input.checked:input.valueAsNumber;
      const word=values.enabled?(values.auto_purge?purge:'PAPIERKORB'):'';
      if(word&&!ask(values.auto_purge?
        'Auch bereits fällige Kopien im Papierkorb werden nach erfolgreicher Prüfung unwiderruflich entfernt.':
        'Nur neue und bereits vorgemerkte, bytegleiche Downloadkopien im freigegebenen Unterordner verschieben?',word)) return;
      const body={settings:values,revision:data.revision,confirm:word};
      if(values.enabled&&defer?.checked) body.wait_for_idle=true;
      run('configure',body);
    };
  }
  const labels={pending:'Vorgemerkt',stored:'Im Papierkorb',held:'Zurückgestellt',moving:'Verschiebung prüfen',
    restoring:'Wiederherstellung prüfen',purging:'Löschung prüfen',absent:'Verbleib ungeklärt',
    restored:'Wiederhergestellt',purged:'Gelöscht',dismissed:'Abgeschlossen ohne weitere Aktion'};
  function action(parent,row,key,title,question) {
    button(parent,title,()=>{
      const del=key==='purge';
      const text=(row.name||row.folder)+'\n'+question;
      if(del?!ask(text,purge):!window.confirm(text)) return;
      run(key,{id:row.id,signature:row.signature||row.proof,confirm:del?purge:true});
    });
  }
  function draw(data) {
    main.replaceChildren();
    const s=data.summary;
    add(main,'h3',s.paused?'Automatik angehalten':s.wait_for_idle?'Freigegeben · wartet auf Leerlauf':s.enabled?'Automatik aktiv':'Automatik aus');
    note(main,[s.pending+' vorgemerkt',s.trashed+' im Papierkorb',s.due+' fällig',s.held+' zurückgestellt',
      s.errors+' Fehler in Folge',data.skipped+' übersprungen'].join(' · '));
    if(s.wait_for_idle) note(main,'Die Freigabe wird nach der Warteschlange im Medienfenster erneut geprüft. Erst danach zählen neue Übernahmen.');
    if(s.reason) add(main,'p',s.reason,'notice error');
    if(data.next&&s.enabled&&!s.paused) note(main,'Nächste Bearbeitung frühestens am '+date(data.next)+' im Medienfenster.');
    note(main,data.mounted?'Freigegebener Download-Unterordner „'+data.scope+'“':
      'Kein bestätigter Schreibmount. Für die Automatik den Unterordner über compose.recovery50.yaml separat einbinden.');
    note(main,'Nur neue, belegte Lückenimporte. Geänderte Dateien, Torrents, aktive Aufträge und andere Dateien im Ordner bleiben erhalten.');
    settings(data);
    add(main,'h3','Dateien und Verlauf');
    if(!data.total) note(main,'Noch keine Vormerkungen.');
    for(const row of data.rows) {
      const card=add(main,'details');
      add(card,'summary',(labels[row.state]||row.state)+' · '+row.name);
      note(card,['Lidarr-Titel '+row.track,(row.size/1048576).toFixed(2)+' MiB',date(row.updated)].join(' · '));
      if(row.until&&['stored','held'].includes(row.state)) note(card,'Löschung frühestens am '+date(row.until));
      if(row.reason) note(card,row.reason);
      if(row.preserve) note(card,'Nach einem Wiederherstellungsversuch vom automatischen Leeren ausgenommen.');
      const ops=buttons(card);
      if(row.state==='held') action(ops,row,'retry','Erneut zulassen','Nach erneuter Prüfung fortsetzen?');
      if(row.state==='pending'||(row.state==='held'&&row.was==='pending'))
        action(ops,row,'dismiss','Vormerkung zurückziehen','Datei im Eingang belassen?');
      if(row.state==='absent') action(ops,row,'dismiss','Als ungeklärt abschließen','Beide Pfade fehlen. Ohne Löschbeleg abschließen?');
      if(['moving','restoring','purging'].includes(row.state))
        action(ops,row,'recheck','Unterbrechung prüfen','Aktuellen Dateistand lesen und zuordnen?');
      if(row.state==='stored') {
        action(ops,row,'restore','Wiederherstellen','An den ursprünglichen freien Platz zurücklegen?');
        if(row.due&&s.enabled&&!s.paused) action(ops,row,'purge','Endgültig löschen','Diese Kopie nach erneuter Prüfung unwiderruflich löschen?');
      }
    }
    const nav=buttons(main);
    if(data.offset>0) button(nav,'Zurück',()=>run('status',{offset:Math.max(0,data.offset-25)}));
    if(data.total) note(nav,(data.offset+1)+'–'+(data.offset+data.rows.length)+' von '+data.total);
    if(data.offset+data.rows.length<data.total) button(nav,'Weiter',()=>run('status',{offset:data.offset+25}));
    add(main,'h3','Gesicherte Änderungen rückgängig machen');
    note(main,'Hier stehen Qualitäts-Upgrades und gesicherte Metadatenänderungen des Importers. Neue Bibliothekstitel ohne Vorgängerversion bleiben erhalten. Korrekturen der Bibliothekspflege lassen sich dort zurücknehmen.');
    if(!data.upgrades.length&&!data.metadata.length) note(main,'Keine passenden Sicherungen verfügbar.');
    for(const row of data.upgrades) {
      note(main,row.name+' · '+row.count+' gesichert bis '+date(row.until));
      action(buttons(main),row,'rollback','Upgrade zurücknehmen','Gesicherte Vorgängerversion über Lidarr erneut importieren?');
    }
    for(const row of data.metadata) {
      note(main,row.folder+' · '+row.count+' gesichert');
      action(buttons(main),row,'metadata','Metadaten zurücksetzen','Gesicherte Arbeitskopien für diesen Ordner wiederherstellen?');
    }
  }
};
