/* Deliberately separate from sync and approval commands. Only preview and advice are issued here. */
(() => {
  'use strict';
  const targets={
    overview:['admin.overview','Handlungsbedarf einordnen'],
    books:['books.match','Ausgabe und Lesestand vergleichen'],
    audiobooks:['audiobooks.match','Hörstand und Mitleseversion prüfen'],
    podcasts:['podcasts.match','Zuordnung und Hörstatus erklären'],
    deliveries:['podcasts.delivery','Zustellung an Floppy prüfen'],
    reviews:['admin.review','Freigabe einschätzen'],
    connections:['admin.connections','Verbindungen prüfen'],
    folders:['admin.folders','Ordnerprofile prüfen'],
    schedule:['admin.schedule','Zeitfenster vergleichen'],
    activity:['admin.activity','Medienzugriffe einordnen'],
    events:['admin.diagnose','Fehlermuster erklären']
  };
  const labels={
    title:'Titel',type:'Medienart',series:'Reihe',editions:'Weitere Ausgaben',status:'Status',seconds:'Position in Sekunden',
    context:'Hinweis',question:'Deine Frage',reason:'Grund',issue:'Auffälligkeit',code:'Meldung',evidence:'Belege',
    duration:'Länge in Sekunden',duration_delta:'Abweichung in Sekunden',completed:'Abgeschlossen',
    operation:'Bereiche',resource:'Profile',service:'Dienste',schedule:'Zeitplan',count:'Anzahl',
    errors:'Fehler',warnings:'Hinweise',diagnostics:'Weitere Diagnose',matches:'Übereinstimmungen',difference:'Dateivergleich'
  };
  const roles={primary:'Modell',fallback:'Ersatz',second:'Zweitmeinung'};
  let ask, dialog, focusTask;
  const make=(parent,tag,text='',cls='')=>{
    const node=element(tag,cls,text);
    parent.append(node);
    return node;
  };
  function action(parent,text,fn,cls='secondary'){
    const b=make(parent,'button',text,cls);
    b.type='button';
    b.onclick=fn;
    return b;
  }
  function cases(page){
    if(targets[page][0].startsWith('admin.') && page!=='reviews')
      return window.BAadminCases(page,state);
    return window.BAmediaCases(page,{
      status:state.status, openDeliveryState, deliverySelection:$('delivery-dialog').open?deliverySelection:null,
      episodeReview:$('episode-dialog').open?state.episodeReview:null,
      fileReview:$('review-dialog').open?state.review:null,
      bookStart:$('book-start-dialog').open?bookStart:null,
      bookIssues:page==='reviews'?blockedBooks():[], podcastIssues:page==='reviews'?podcastIssues():[]
    });
  }
  function present(node,data){
    if(Array.isArray(data)){
      const list=make(node,'ul');
      for(const row of data)present(make(list,'li'),row);
    }else if(data && typeof data==='object'){
      const dl=make(node,'dl','','case-facts');
      for(const [k,v] of Object.entries(data)){
        make(dl,'dt',labels[k]||k);
        present(make(dl,'dd'),v);
      }
    }else node.textContent=typeof data==='boolean'?(data?'Ja':'Nein'):String(data??'—');
  }
  function close(){
    if(!dialog)return;
    const old=dialog;
    dialog=null;
    old.close();
    old.remove();
  }
  function open(page,key){
    if(!state.authenticated||!ask||!Object.hasOwn(targets,page))return;
    close();
    const [task,headline]=targets[page];
    const rows=cases(page);
    const fixed=key!==undefined;
    const selected=fixed?rows.find(row=>row.key===String(key)):rows[0];
    const box=dialog=make(document.body,'dialog','','wide-dialog ba22 case-dialog');
    box.setAttribute('aria-labelledby','case-heading');
    const head=make(box,'div','','dialog-head'), heading=make(head,'div');
    make(heading,'p','KI-ANALYSE','eyebrow');
    make(heading,'h2',headline).id='case-heading';
    action(head,'×',close,'icon-button').setAttribute('aria-label','Schließen');
    box.onclose=()=>{if(dialog===box)dialog=null;box.remove();};
    const settings=()=>{
      close();
      for(const id of ['episode-dialog','book-start-dialog','delivery-dialog','review-dialog'])if($(id).open)$(id).close();
      focusTask=task;
      navigate('ai22');
    };
    if(fixed&&!selected){
      make(box,'p','Der Eintrag liegt nicht mehr vor. Bitte die Liste aktualisieren.','notice');
      box.showModal();
      return;
    }
    let choice=selected, revision=0;
    let select;
    if(!fixed && rows.length>1){
      select=make(make(box,'label','Eintrag auswählen'),'select');
      rows.forEach((row,i)=>{make(select,'option',row.label).value=String(i);});
      select.onchange=()=>{choice=rows[Number(select.value)];invalidate();};
    }else make(box,'h3',choice?.label||'Noch keine Daten für diese Ansicht. Du kannst eine eigene Frage stellen.');
    make(box,'p','Verwendet den angezeigten Stand. Die Analyse ändert weder Medien noch Hörstände oder Freigaben.','help');
    const question=make(make(box,'label',choice?'Frage ergänzen (optional)':'Deine Frage'),'textarea');
    question.maxLength=1000;
    question.placeholder='Bitte keine Zugangsdaten, Adressen oder Pfade eintragen.';
    const bar=make(box,'div','','card-actions');
    const preview=action(bar,'Datenvorschau',prepare,'primary');
    action(bar,'KI-Aufgabe einstellen',settings,'quiet');
    const output=make(box,'div');
    output.setAttribute('aria-live','polite');
    question.oninput=invalidate;
    function invalidate(){
      revision++;
      output.replaceChildren();
      preview.disabled=false;
    }
    const active=n=>n===revision&&dialog===box&&box.open&&state.authenticated;
    function warn(message){
      output.replaceChildren();
      make(output,'p',message,'notice').setAttribute('role','alert');
    }
    function currentData(){
      const text=question.value.trim();
      if(!choice)return text?{question:text}:null;
      const matches=cases(page).filter(item=>item.key===choice.key && item.task===task);
      if(matches.length!==1||matches[0].label!==choice.label)return null;
      return {...matches[0].data,...(text?{question:text}:{})};
    }
    const stale='Der Eintrag oder die Auswahl hat sich geändert. Bitte öffne eine neue Vorschau.';
    async function prepare(){
      if(preview.disabled||!active(revision))return;
      invalidate();
      const n=revision;
      const data=currentData();
      if(!data)return warn(choice?stale:'Bitte eine Frage eingeben.');
      preview.disabled=true;
      make(output,'p','Vorschau wird vorbereitet …','help');
      try{
        const result=await ask('case.preview',{task,data});
        if(!active(n))return;
        if(JSON.stringify(data)!==JSON.stringify(currentData()))return warn(stale);
        output.replaceChildren();
        if(result.empty || !result.preview_id)return warn('Es liegen keine freigegebenen Angaben vor.');
        make(output,'h3','Daten für die Analyse');
        present(output,result.data);
        const info=make(output,'details');
        make(info,'summary','Anweisung und genaue Daten anzeigen');
        make(info,'pre',result.system+'\n\n'+JSON.stringify(result.data,null,2));
        if(!result.enabled||!result.routes.some(r=>r.role!=='second')){
          make(output,'p',!result.enabled?'Wähle für diese Aufgabe zuerst ein Modell aus.':
            'Kein freigegebenes und getestetes Modell verfügbar. Bitte Modelltest und Datenfreigabe prüfen.','notice');
          action(output,'Aufgabe und Anbieter öffnen',settings);
          return;
        }
        const destinations=make(output,'div','','case-routes');
        if(page==='schedule' && !result.data.schedule && choice)
          make(destinations,'p','Uhrzeiten sind ausgeblendet. Für einen Zeitvergleich unter „KI-Aufgabe einstellen“ die Datenart „Dienste, Versionen und Zeitplan“ freigeben.');
        for(const route of result.routes)
          make(destinations,'p',roles[route.role]+' · '+route.provider+' · '+route.model+' · '+(route.local?'lokal':'extern'));
        make(output,'p','Nur die angezeigten Ziele kommen infrage. Anfragen können Kosten verursachen.','help');
        const send=action(output,'Analyse anfordern',async()=>{
          if(send.disabled||!active(n))return;
          if(JSON.stringify(data)!==JSON.stringify(currentData()))return warn(stale);
          send.disabled=true;
          preview.disabled=true;
          if(select)select.disabled=true;
          question.disabled=true;
          const answer=make(output,'div','','case-answer');
          make(answer,'p','Analyse läuft …');
          try{
            const r=await ask('case.advice',{task,data,preview_id:result.preview_id});
            if(!active(n))return;
            answer.replaceChildren();
            if(!r.ok)return warn(r.reason||'Keine Einschätzung verfügbar.');
            make(answer,'h3',r.cached?'Gespeicherte Einschätzung':'Einschätzung');
            make(answer,'p',r.provider+' · '+r.model+(r.route?.startsWith('fallback:')?' · Ersatzmodell':''),'help');
            if(JSON.stringify(data)!==JSON.stringify(currentData()))make(answer,'p','Der Stand hat sich inzwischen geändert. Diese Antwort bezieht sich auf die Vorschau.','notice');
            make(answer,'p',r.reason);
            if(r.warning)make(answer,'p',r.warning,'notice');
            if(r.second)make(answer,'p','Zweitmeinung · '+r.second.reason);
            if(r.review==='pending')make(answer,'p','Unter KI → Vorschläge zur Prüfung vorgemerkt.','help');
            answer.scrollIntoView?.({block:'nearest'});
          }catch(e){if(active(n))warn(e.message);}
          finally{
            if(active(n)){
              question.disabled=false;
              if(select)select.disabled=false;
              preview.disabled=false;
            }
          }
        },'primary');
        send.scrollIntoView?.({block:'nearest'});
      }catch(e){if(active(n))warn(e.message);}
      finally{if(active(n))preview.disabled=false;}
    }
    box.showModal();
  }
  window.BAassist={
    open,
    configure(task){
      close();
      focusTask=task;
      navigate('ai22');
    },
    pageFor:task=>Object.keys(targets).find(key=>targets[key][0]===task),
    reset(){close();ask=null;focusTask=null;},
    page(page,call){
      close();
      ask=call;
      const trigger=$('case-button');
      trigger.hidden=!Object.hasOwn(targets,page);
      trigger.onclick=()=>open(page);
      const focus=page==='ai22'?focusTask:null;
      focusTask=null;
      return focus;
    }
  };
})();
