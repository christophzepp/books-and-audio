/* Uses the existing verified selection and the same authenticated music API as the import studio. */
window.BAbeets31=function(parent,api,selected){
  'use strict';
  function el(root,tag,text='',cls=''){
    const e=document.createElement(tag);e.className=cls;e.textContent=text;root.append(e);return e;
  }
  const box=el(parent,'details','','podcast-settings');
  el(box,'summary','Weitere Ablagen, Beets und Bestandspflege');
  const message=el(box,'p','','help');message.setAttribute('role','status');
  const body=el(box,'div');
  function button(root,title,fn){
    const b=el(root,'button',title,'secondary');b.type='button';
    b.onclick=async()=>{
      if(b.disabled)return;
      b.disabled=true;message.textContent='';
      try{await fn();}catch(e){message.textContent=e?.message||'Prüfung nicht bestätigt';}
      finally{b.disabled=false;}
    };
  }
  function section(title){
    const s=el(body,'fieldset');el(s,'legend',title);return s;
  }
  function draw(d){
    body.replaceChildren();
    const fields={},c=d.config;
    const field=(root,key,label,options)=>{
      const x=el(root,'label',label),v=c[key],e=el(x,options?'select':'input');fields[key]=e;
      if(options){
        for(const [id,title] of Object.entries(options))el(e,'option',title).value=id;
      }else e.type=typeof v==='number'?'number':typeof v==='boolean'?'checkbox':'text';
      if(typeof v==='boolean')e.checked=v;
      else e.value=Array.isArray(v)?v.join(', '):v;
    };
    const call=(op,data={})=>api(op,{...data,revision:d.revision,confirm:true});
    function action(root,label,op,data={},question=label+'?'){
      button(root,label,async()=>{
        if(!confirm(question))return;
        await call(op,typeof data==='function'?data():data);
        await refresh();message.textContent='Gespeichert. Aktueller Stand unten.';
      });
    }
    const a=section('Start und Zielordner');
    field(a,'enabled','Aufträge und geplante Bestandspflege zulassen');
    field(a,'mode','Zusätzlicher Beets-Import',{internal:'Nur integriert',docker:'Freigegebener Docker-Container',helper:'Beets-Helfer'});
    el(a,'p',d.roots.length?'Unter Profil und Importregeln als Ziel z. B. Eingang => @'+d.roots[0]+'/Alben eintragen. Freigegeben sind '+d.roots.join(', ')+'.':'Keine zusätzlichen Ablagen am Host freigegeben.','help');
    const rules=section('Externe Arbeitskopien');
    field(rules,'duplicate','Dubletten',{skip:'Überspringen',keep:'Beide behalten'});
    field(rules,'match','Mindestübereinstimmung in Prozent (50–100)');
    field(rules,'countries','Bevorzugte Länder, durch Kommas getrennt');
    field(rules,'media','Bevorzugte Medien, durch Kommas getrennt');
    field(rules,'ignored','Ausgeschlossene Medien, durch Kommas getrennt');
    field(rules,'timeout','Zeitlimit in Sekunden (30–180)');
    field(rules,'wait','Auf freien Helfer warten, Minuten (0–60)');
    const m=section('Dateien im bestehenden Musikkatalog');
    field(m,'root','Freigegebener Bestand',Object.fromEntries([['','Kein Bestand'],...d.roots.map(x=>[x,x])]));
    field(m,'retag','Eindeutige MusicBrainz-Tags bestehender Titel aktualisieren');
    field(m,'hours','Abstand in Stunden (0 für manuell, höchstens 720)');
    field(m,'lyrics','Liedtexte nachpflegen');
    field(m,'days','Abstand in Tagen (7–365)');
    field(m,'replace','Bestehende Textdateien nach Sicherung ersetzen');
    field(m,'embed','Fehlende Texte zusätzlich in Audiodateien einbetten');
    el(m,'p','Nur innerhalb des Medienfensters mit freigegebenen Online-Quellen. Gilt für den gesamten gewählten Bestand. Die Liedtextpflege startet beim Aktivieren.','help');
    action(body,'Einstellungen speichern','save',()=>{
      const config={};
      for(const [k,e] of Object.entries(fields)){
        const v=c[k];
        config[k]=typeof v==='boolean'?e.checked:typeof v==='number'?Number(e.value):
          Array.isArray(v)?e.value.split(',').map(s=>s.trim()).filter(Boolean):e.value;
      }
      return {config};
    },'Regeln und Schreibrechte wie ausgewählt aktivieren?');
    if(c.enabled && c.mode!=='internal'){
      button(body,'Verbindung testen',async()=>{message.textContent=(await call('probe')).busy?'Beets ist belegt.':'Verbindung und Profil bestätigt.';});
      action(body,'Markierte Eingänge extern importieren','import',()=>({ids:selected()}),'Nur geprüfte Kopien zur Verarbeitung an Beets übergeben?');
      action(body,'Fehlende Beets-Einträge bereinigen','update',{},'Externen Katalog nach Sicherung mit beet update -M aktualisieren?');
    }
    const log=section('Aufträge und Ergebnisse');
    for(const [name,title] of [['retag','Metadaten'],['lyrics','Liedtexte']]){
      if(c.enabled&&c[name])action(log,title+' jetzt vormerken',name);
      const s=d.scans[name];
      if(s)el(log,'p',title+' · '+(s.end?'Fertig':'Vorgemerkt')+' · '+s.done+' geprüft, '+s.changed+' geändert, '+s.skipped+' unverändert, '+s.errors+' Fehler. '+(s.error||''));
    }
    const states={queued:'Wartet',uncertain:'Ergebnis offen',stale:'Konfiguration geändert',busy:'Belegt',accepted:'Aufruf bestätigt',failed:'Fehlgeschlagen',cancelled:'Abgebrochen',done:'Gesichert und geschrieben',prepared:'Überprüfung nötig',restored:'Zurückgenommen'};
    for(const j of d.queue){
      el(log,'p',(j.op==='import'?'Import':'Bereinigung')+' · '+new Date(j.at*1000).toLocaleString('de')+' · '+states[j.state]);
      if(j.state==='queued')action(log,'Auftrag abbrechen','cancel',{id:j.id});
    }
    for(const r of d.receipts){
      el(log,'p',r.name+' · '+new Date(r.at*1000).toLocaleString('de')+' · '+states[r.state]);
      if(r.state!=='restored')action(log,'Änderung zurücknehmen','undo',{id:r.id},'Diesen Stand wiederherstellen? Neu erzeugte Begleitdateien werden nur im unveränderten Zustand entfernt.');
    }
    const runtime=section('Lokale Werkzeuge');
    el(runtime,'p','Beim Start freigegeben · Python-Pakete '+(d.python?'ja':'nein')+' · Systempakete '+(d.system?'ja':'nein'));
    el(runtime,'p',d.templates.length?'In der Titelvorlage verwendbar · '+d.templates.map(x=>'@'+x).join(', '):'Keine zusätzlichen Python-Vorlagen freigegeben.');
    el(runtime,'p','Nach Aktivierung der Beets-Konsole ist sie auch direkt im laufenden Container verfügbar.');
    el(runtime,'code','docker compose exec books-audio python /app/care32_console.py');
  }
  async function refresh(){draw(await api('status'));}
  button(box,'Einstellungen und Verlauf laden',refresh);
};

/* Adapted from Beets-Flask terminal.tsx (MIT © 2024 F. Paul Spitzner, Sebastian B. Mohr).
   Transcript, keyboard interaction, selection and copy operate locally. Only structured
   Beets requests reach the authenticated API. No PTY, WebSocket or host commands. */
window.BAbeets32Console=function(parent,api,start,helpers){
  'use strict';
  const {panel,info,field,el,button,div}=helpers;
  const term=panel(parent,'Beets-Konsole');
  info(term,'Mit Eingabe ausführen, mit ↑ und ↓ blättern. Nur freigegebene Beets-Befehle. Der Verlauf bleibt in dieser Ansicht.');
  const quick=div(term,'card-actions'), output=div(term,'review-file');
  output.setAttribute('role','log');output.setAttribute('aria-live','polite');
  const prompt=field(term,'Befehl','help');prompt.autocomplete='off';prompt.spellcheck=false;
  const history=[];
  let position=0,cwd=start,pending=0;
  function show(line,data){
    const row=div(output);
    el(row,'strong',cwd+' › '+line);
    const pre=el(row,'pre',data.commands?data.commands.join('\n'):JSON.stringify(data,null,2));
    if(pre.style){pre.style.whiteSpace='pre-wrap';pre.style.overflowWrap='anywhere';}
    if(output.childElementCount>15)output.firstElementChild.remove();
    return row;
  }
  async function send(line){
    if(!line||pending)return;
    prompt.disabled=true; pending++;
    try{
      if(history.at(-1)!==line)history.push(line);
      if(history.length>50)history.shift();position=history.length;
      const response=await api('terminal',{line,cwd});
      const box=show(line,response);cwd=response.cwd||cwd;
      if(response.proof){
        const approve=button(box,'Angezeigten Import ausführen',async()=>{
          if(!confirm('Geprüften Import mit '+response.rows.length+' Aufnahmen ausführen?'))return;
          const result=await api('terminal',{line,cwd,proof:response.proof,confirm:true});
          show('Übernahme', result);approve.remove();
        });
      }
      prompt.value='';
    }catch(error){show(line,{Fehler:error.message||'Anfrage fehlgeschlagen'});}
    finally{pending--;prompt.disabled=false;prompt.focus();}
  }
  const go=button(term,'Befehl ausführen',()=>send(prompt.value.trim()));
  for(const [name,line] of [['Hilfe','help'],['Statistik','stats'],['Alben','list -a'],['Felder','fields'],
                              ['Formate','formats'],['Dubletten','duplicates'],['Eingänge','inbox']])
    button(quick,name,()=>send(line));
  button(quick,'Vorlagenhilfe',()=>send('help inline'));
  button(term,'Verlauf leeren',()=>{output.replaceChildren();history.length=0;position=0;prompt.value='';});
  prompt.onkeydown=e=>{
    if(e.key==='Enter'){e.preventDefault();go.click();return;}
    if(e.key==='ArrowUp'||e.key==='ArrowDown'){
      e.preventDefault();position=Math.max(0,Math.min(history.length,position+(e.key==='ArrowUp'?-1:1)));
      prompt.value=history[position]||'';
    }
    if(e.ctrlKey&&e.shiftKey&&e.key.toLowerCase()==='c'){
      const selection=window.getSelection();
      if(selection&&output.contains(selection.anchorNode)){
        e.preventDefault();navigator.clipboard?.writeText(selection.toString()).catch(()=>{});
      }
    }
  };
  info(term,'Lokale Beets-Konsole für den Betreiber auf dem Docker-Host');
  el(term,'code','docker compose exec books-audio python /app/care32_console.py');
  info(term,'Für freie Shellbefehle in einer separaten Testumgebung mit zwei Testaufnahmen öffne im entpackten Quellpaket ein lokales Terminal. Der Testcontainer hat kein Netz und keine eingebundenen Medien. Beim Beenden gehen seine Änderungen verloren.');
  el(term,'code','docker compose -p books-audio-test -f compose.test33.yaml run --build --rm probe terminal');
};


window.BAbeets32Inline=function(parent,api,selected,base,changes,helpers){
  'use strict';
  const {panel,info,field,el,button,div,choose}=helpers;
  const pane=panel(parent,'Python-Ausdrücke für Tags');
  info(pane,'Nur ausgewählte Originale. Die Vorschau verändert keine Datei. Regeln lesen die gleichen Ausgangsfelder, bei mehreren Treffern gewinnt die letzte. Anschließend werden die zum Leeren markierten Felder entfernt.');
  const editor=div(pane),preview=div(pane);
  preview.setAttribute('role','status');
  let controls=[],settings,timer,sequence=0,busy=false,queued=false;
  const rules=()=>controls.map(({scope,target,when,expr})=>({scope:scope.value,field:target.value,when:when.value.trim(),value:expr.value.trim()}));
  function actions(){
    const opts=base();if(controls.length)opts.rules32=rules();return opts;
  }
  async function update(){
    clearTimeout(timer);
    const revision=++sequence,ids=selected();
    preview.replaceChildren();
    queued=false;
    if(!ids.length){info(preview,'Geprüfte Aufnahmen im Eingang markieren.');return;}
    info(preview,'Vorschau wird berechnet …');
    if(busy){queued=true;return;}
    busy=true;
    try{
      const options=actions();
      const data=await api('preview32',{ids,actions:options,changes:changes()});
      if(revision!==sequence)return;
      preview.replaceChildren();
      if(options.scrub)info(preview,'Tagbereinigung aktiv. Weitere eingebettete Felder außerhalb dieser Liste können in der Arbeitskopie entfallen.');
      info(preview,data.changed+' von '+data.rows.length+' Aufnahmen mit Tagänderungen');
      for(const row of data.rows){
        if(!Object.keys(row.diff).length)continue;
        el(preview,'strong',row.name);
        for(const [name,[before,after]] of Object.entries(row.diff))
          info(preview,name+' · '+(before||'∅')+' → '+(after||'∅'));
      }
    }catch(e){
      if(revision===sequence){preview.replaceChildren();info(preview,e.message||'Vorlage prüfen');}
    }finally{
      busy=false;
      if(queued)await update();
    }
  }
  function schedule(){
    clearTimeout(timer);sequence++;queued=false;
    preview.replaceChildren();
    if(pane.open&&settings)timer=setTimeout(update,420);
  }
  function draw(values){
    editor.replaceChildren();controls=[];
    const row=div(editor,'card-actions');
    const template=choose(row,'Profilvorlage',Object.fromEntries([['','Auswählen'],...Object.keys(settings.presets).map(k=>[k,k])]));
    button(row,'Vorlage laden',()=>{
      if(settings.presets[template.value])draw(settings.presets[template.value]);
    });
    const input=field(row,'Name für diese Vorlage');
    async function save(remove){
      const name=remove?template.value:input.value.trim();
      if(!name)throw Error('Vorlagenname angeben.');
      if(!confirm('Vorlage „'+name+'“ '+(remove?'entfernen':'speichern')+'?'))return;
      settings=await api('save32',{name,remove,rules:rules(),revision:settings.revision,confirm:true});
      draw(rules());
    }
    button(row,'Vorlage speichern',()=>save(false));
    button(row,'Vorlage entfernen',()=>save(true));
    const filter=field(editor,'Felder filtern'), fields=div(editor,'card-actions');
    let active;
    const matches=()=>{
      fields.replaceChildren();
      for(const key of settings.fields.filter(k=>k.includes(filter.value.toLowerCase()))){
        button(fields,key,()=>{
          if(!active)throw Error('Zuerst einen Ausdruck hinzufügen.');
          active.setRangeText(key,active.selectionStart,active.selectionEnd,'end');active.focus();schedule();
        });
      }
    };
    filter.oninput=matches;matches();
    info(editor,'Funktionen · '+settings.functions.join(', '));
    info(editor,'Textmethoden · '+settings.methods.join(', '));
    info(editor,'Titelregeln laufen je Aufnahme. Albumregeln lesen gemeinsame Felder einmal und setzen den Wert für alle markierten Titel derselben Ausgabe. Mit items erreichst du bis zu 80 Aufnahmen der Auswahl, auch bei Teilalben.');
    if(settings.multi)info(editor,'Mehrfachwerte · '+settings.multi.join(', '));
    info(editor,'Beispiel für einen Titel mit Nummer');
    el(editor,'code','f"{track:02d} - {title.strip()}" if track else title');
    info(editor,'Beispiel für einen nach Disc und Titelnummer sortierten Albumzugriff');
    el(editor,'code','sorted(items, key=lambda i: (i.disc, i.track))[0].title');
    if(values.length<8)button(editor,'Albumregel für beteiligte Interpreten',()=>{
      draw([...rules(),{scope:'album',field:'albumartist',when:'all(i.artist for i in items)',
        value:'", ".join(sorted({name for i in items for name in i.artists if name}, key=str.casefold))'}]);
    });
    for(const [i,rule] of values.entries()){
      const box=div(editor,'review-file');
      const scope=choose(box,'Geltungsbereich '+(i+1),{item:'Für jeden Titel',album:'Einmal je Album'});
      scope.value=rule.scope||'item';
      const target=choose(box,'Ziel '+(i+1),Object.fromEntries(settings.targets.map(k=>[k,k])));
      target.value=rule.field;
      const when=field(box,'Bedingung (leer gilt für alle)',rule.when);
      when.placeholder='format == "FLAC" and track > 0';
      const expr=field(box,'Python-Ausdruck',rule.value);
      for(const f of [when,expr]){
        f.spellcheck=false;f.maxLength=512;f.onfocus=()=>{active=f;};f.oninput=schedule;
      }
      scope.onchange=target.onchange=schedule;active=expr;
      controls.push({scope,target,when,expr});
      button(box,'Regel entfernen',()=>draw(rules().filter((_,j)=>i!==j)));
    }
    if(controls.length<8)button(editor,'Ausdruck hinzufügen',()=>{
      draw([...rules(),{field:'title',when:'',value:'title.strip()'}]);
    });
    button(editor,'Änderungen anzeigen',update);schedule();
  }
  button(pane,'Vorlagen und Felder öffnen',async()=>{
    settings=await api('inline32',{});
    draw(rules());
  });
  return {actions,schedule};
};

