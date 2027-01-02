/* Only project the already visible status. Never open a file, fetch a service or send an approval token. */
(() => {
  'use strict';
  const states={ok:'bereit',synced:'synchronisiert',blocked:'gesperrt',waiting:'wartet',paused:'pausiert',
    pending_review:'Prüfung nötig',review:'Prüfung nötig',unmatched:'keine Zuordnung',failed:'fehlgeschlagen',error:'Fehler'};
  const playback={not_started:'nicht begonnen',in_progress:'angefangen',finished:'abgeschlossen',completed:'abgeschlossen'};
  const peers={abs:'Audiobookshelf',jf:'Jellyfin',bo:'BookOrbit',pinepods:'PinePods',gpodder:'gPodder'};
  const assignment={disabled:'deaktiviert',waiting:'wartet',joining:'wird aufgenommen',enrolled:'aufgenommen',blocked:'gesperrt'};
  const stages={baseline:'Ausgangsstand ohne nachträglichen Import',no_event:'kein neues Hörereignis',
    ready:'wartet auf Auslieferung',blocked:'Auslieferung gesperrt',offered:'angeboten, Abruf noch nicht bestätigt',
    acknowledged:'Abruf bestätigt, Zielstand separat prüfen'};
  const deliveryCodes=new Set(('ready offered proof_wait target_unconfirmed legacy_blocked resolver_unavailable '+
    'native_episode_missing native_feed_changed native_position_too_short tracking_feed_unavailable tracking_invalid_feed '+
    'tracking_feed_too_large tracking_rss_identity_changed tracking_rss_identity_unresolved tracking_rss_identity_ambiguous '+
    'tracking_invalid_feed_identity tracking_invalid_feed_url tracking_invalid_feed_redirect tracking_feed_redirect_limit').split(' '));
  const pineCodes=new Set(('metadata_repair_pending media_check_scheduled feed_missing feed_ambiguous episode_missing episode_ambiguous '+
    'episode_identity_unresolved duration_mismatch media_identity_mismatch source_identity_missing source_identity_ambiguous '+
    'core_transfer_pending jellyfin_not_indexed variant_proof_required variant_proof_stale variant_identity_changed '+
    'variant_initial_status_conflict variant_concurrent_status_change variant_settle_wait variant_active_player '+
    'variant_pending_review variant_full_enrollment_review variant_status_disabled variant_local_position_conflict '+
    'variant_progress_missing variant_core_pending').split(' '));
  const lookup=(terms,key)=>typeof key==='string' && Object.hasOwn(terms,key) ? terms[key] : '';
  const validNumber=n=>Number.isFinite(n) && n>=0;
  const list=a=>Array.isArray(a) ? a : [];
  const privateLocation=/[\\@]|:\/\/|(?:^|[\s=:(])\/\S|\b\d{1,3}(?:\.\d{1,3}){3}\b|\bwww\.|\b_podcast:|\b\d+:\d+:\d+\b/i;
  const privateValue=/\b(?:bearer|password|passwort|api[ _-]?key|token|secret|authorization|cookie)\b|\b[a-z0-9_-]{32,}\b/i;
  function title(value) {
    if(typeof value!=='string' || value.length>350 || privateLocation.test(value) || privateValue.test(value))return '';
    return value.replace(/\s+/g,' ').trim();
  }
  // Classify failures locally. Exception messages may contain paths, service addresses and credentials.
  function reason(row) {
    if(row.initial_review)return 'Anfangsstand muss geprüft werden';
    const text=typeof row.reason==='string' ? row.reason.slice(0,600) : '';
    if(!text)return '';
    for(const [pattern,label] of [
      [/identity|identität|revision|source changed/i,'Identität oder Fassung prüfen'],
      [/duration|laufzeit|audiodauer/i,'Laufzeit prüfen'],
      [/conflict|konflikt|widerspr|concurrent/i,'Möglicher Konflikt der gespeicherten Stände'],
      [/mount|folder|ordner|pfad/i,'Einbindung oder Ordnerzuordnung prüfen'],
      [/duplicate|ambiguous|mehrdeutig|doppelt/i,'Zuordnung mehrdeutig'],
      [/unavailable|timeout|nicht erreichbar/i,'Verfügbarkeit prüfen'],
      [/missing|fehlt/i,'Fehlende Angaben oder Medien prüfen']
    ])if(pattern.test(text))return label;
    return 'Weitere Meldung vorhanden, Wortlaut nur lokal';
  }
  function base(row,type) {
    const data={type,status:lookup(states,row.status)||'Abgleichstatus unbekannt'};
    const name=title(row.title), explanation=reason(row);
    if(name)data.title=name;
    if(explanation)data.reason=explanation;
    if(row.item_blocked)data.issue='Einzelne Zuordnung gesperrt';
    const progress=lookup(playback,row.progress_status);
    if(progress)data.status+=' · Fortschritt '+progress;
    if(type==='E-Book'){
      const percent=row.position_percent ?? (validNumber(row.progress_fraction) ? row.progress_fraction*100 : null);
      if(validNumber(percent) && percent<=100)data.status+=' · Lesestand '+percent.toFixed(1)+' %';
    }else{
      const seconds=row.position?.seconds ?? row.position;
      if(validNumber(seconds))data.seconds=seconds;
    }
    return data;
  }
  function sameTitle(value) {
    return title(value).toLocaleLowerCase('de').normalize('NFKC')
      .replace(/\s*[([](?:e-?book|epub|hörbuch|ungekürzt|gekürzt)[)\]]$/,'').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  }
  const bookType=row=>row.type==='ebook' ? 'E-Book' : 'Hörbuch';
  function bookFacts(row,books,start,fileReview) {
    const data=base(row,bookType(row));
    if(row.has_readalong)data.status+=' · Mitleseversion vorhanden';
    const key=sameTitle(data.title);
    const editions=[];
    if(key)for(const other of books){
      if(other===row || (row.id!=null && other.id===row.id) || sameTitle(other.title)!==key)continue;
      editions.push({type:bookType(other),title:title(other.title)});
      if(editions.length===4)break;
    }
    if(editions.length)data.editions=editions;
    if(fileReview && row.type==='audiobook' && row.id!=null && fileReview.abs_id===row.id){
      // Difference values can contain whole file pins. Only count known field groups.
      const groups={source:'Original',overlay:'Mitleseversion',audio_identity:'Tonfassung'};
      const fields=list(fileReview.differences).map(d=>typeof d?.field==='string'?d.field.split('.')[0]:'');
      const reasons={deployment_blocked:'Dienstprüfung gesperrt',native_disabled:'Automatische Mitlesezuordnung deaktiviert',
        mapping_paused:'Zuordnung pausiert',pending_operation:'Übertragung offen',
        pending_coordinator:'Abgleich offen',future_evidence:'Dateinachweis liegt in der Zukunft'};
      data.status+=fileReview.can_approve===true?' · Dateiprüfung ohne Sperre, Entscheidung offen':' · Dateifreigabe gesperrt';
      data.difference=['Abweichende Merkmale '+fields.length,...Object.entries(groups).map(([field,label])=>
        label+' '+fields.filter(f=>f===field).length)].join(' · ');
      data.evidence=list(fileReview.files).slice(0,3).map(file=>({
        status:(lookup(groups,file.role)||'Datei')+(file.sha256?' · Prüfsumme vorhanden':' · Prüfsumme fehlt')
      }));
      if(fileReview.blockers?.length)data.issue=list(fileReview.blockers).slice(0,6)
        .map(row=>lookup(reasons,row?.code)||'Weitere Sperre').join(' · ');
    }
    if(start?.book?.id===row.id && row.id!=null && start.book.type===row.type){
      const rows=list(start.review?.states).filter(s=>lookup(peers,s.source)).slice(0,3);
      if(rows.length)data.evidence=rows.map(s=>{
        const item={service:peers[s.source],status:lookup(playback,s.status)||'unbekannt'};
        if(s.selectable===false)item.status+=' · Übernahme gesperrt';
        if(validNumber(s.position) && s.unit==='seconds')item.seconds=s.position;
        if(validNumber(s.position) && s.unit==='percent' && s.position<=100)item.status+=' · '+s.position+' %';
        return item;
      });
    }
    return data;
  }
  function podcastFacts(row,detail) {
    const data=base(row,'Podcastfolge');
    if(title(row.show))data.series=title(row.show);
    const services=list(row.participants).map(peer=>lookup(peers,peer)).filter(Boolean);
    if(services.length)data.service=[...new Set(services)].join(', ');
    if(lookup(assignment,row.pine_status))data.status+=' · Zusätzliche Zuordnung '+assignment[row.pine_status];
    if(row.pine_mode==='status_only')data.status+=' · Verschiedene Audiofassungen, nur Statusabgleich ohne gemeinsame Position';
    if(row.pine_mode==='position')data.status+=' · Position und Status';
    const codes=[row.pine_reason_code,row.pine_status_reason_code].filter(c=>pineCodes.has(c))
      .map(c=>c==='jellyfin_not_indexed'?'not_indexed':c);
    if(codes.length)data.code=codes.join(', ');
    if(detail?.id===row.id && row.id!=null){
      if(detail.needs_identity_review)data.issue='Zuordnung muss neu bestätigt werden';
      if(validNumber(detail.duration) && detail.duration>0 && validNumber(detail.pine_duration) && detail.pine_duration>0)
        data.duration_delta=Math.abs(detail.duration-detail.pine_duration);
      const evidence=[];
      for(const [key,service] of Object.entries(peers)){
        if(!Object.hasOwn(detail.states||{},key))continue;
        const missing=list(detail.missing).includes(key);
        const item={service,status:missing?'kein gespeicherter Stand':lookup(playback,detail.states[key])||'unbekannt'};
        if(!missing && Array.isArray(detail.sources) && !detail.sources.includes(key))item.status+=' · keine auswählbare Quelle';
        const length=key==='pinepods' ? detail.pine_duration : ['jf','abs'].includes(key) ? detail.duration : null;
        if(validNumber(length) && length>0)item.duration=length;
        evidence.push(item);
      }
      if(evidence.length)data.evidence=evidence;
    }
    return data;
  }
  function deliveryFacts(row,detail) {
    const data={type:'Podcastfolge',service:'PinePods → gPodder → Floppy',status:'Zustellung offen'};
    if(title(row.title))data.title=title(row.title);
    if(title(row.show))data.series=title(row.show);
    if(deliveryCodes.has(row.code))data.code=row.code;
    if([0,1,2].includes(row.poll_count))data.status+=' · '+['kein Abruf erfasst','ein Abruf','mindestens zwei Abrufe'][row.poll_count];
    if(detail){
      const {source={},event={},target={}}=detail;
      data.status='Übermittlung · '+(lookup(stages,event.stage)||'Stand unbekannt');
      if(deliveryCodes.has(event.reason))data.code=event.reason;
      const from={service:'PinePods',status:'Quellstand'};
      if(source.present_in_last_scan===false)from.status+=' · im letzten Bestand nicht gefunden';
      if(validNumber(source.position))from.seconds=source.position;
      if(validNumber(source.total) && source.total>0)from.duration=source.total;
      if(typeof source.completed==='boolean')from.completed=source.completed;
      const to={service:'Floppy',status:'Zielstand unbestätigt'};
      if(target?.state==='verified'){
        to.status='Zielstand bestätigt';
        if(validNumber(target.position))to.seconds=target.position;
        if(typeof target.completed==='boolean')to.completed=target.completed;
      }
      data.evidence=[from,to];
    }
    return data;
  }
  // Keep the large list cheap. Compare titles and project evidence only for the selected item.
  function entry(key,label,task,facts) {
    return {key:String(key),label,task,get data(){return facts();}};
  }
  const podcastLabel=row=>[title(row.show),title(row.title)||'Unbenannte Folge'].filter(Boolean).join(' · ');
  window.BAmediaCases=(page,input)=>{
    const books=list(input.status?.books);
    const podcastRows=list(input.status?.podcasts?.episodes);
    const start=input.bookStart, detail=input.episodeReview;
    const checked=data=>input.status?.stale ? {...data,warnings:'Rückmeldung veraltet, aktuellen Stand neu prüfen'} : data;
    const bookCase=(row,i,review=false)=>entry((review?'book:':'')+(row.id??i),
      bookType(row)+' · '+(title(row.title)||'Unbenannter Titel'),review?'admin.review':row.type==='ebook'?'books.match':'audiobooks.match',
      ()=>checked(bookFacts(row,books,start,input.fileReview)));
    const podcastCase=(row,i,review=false)=>entry((review?'podcast:':'')+(row.id??i),
      podcastLabel(row),review?'admin.review':'podcasts.match',()=>checked(podcastFacts(row,detail)));
    if(page==='reviews')return [
      ...list(input.bookIssues).map((row,i)=>bookCase(row,i,true)),
      ...list(input.podcastIssues).map((row,i)=>podcastCase(row,i,true))
    ];
    if(page==='books'||page==='audiobooks'){
      const rows=books.filter(row=>(row.type==='ebook')===(page==='books'));
      if(start?.book?.id && (start.book.type==='ebook')===(page==='books') && !rows.some(row=>row.id===start.book.id))rows.unshift(start.book);
      return rows.map((row,i)=>bookCase(row,i));
    }
    if(page==='podcasts'){
      const rows=podcastRows.map((row,i)=>podcastCase(row,i));
      if(detail?.id && !podcastRows.some(row=>row.id===detail.id))rows.unshift(podcastCase(detail,0));
      return rows;
    }
    if(page==='deliveries'){
      const selection=input.deliverySelection;
      const rows=new Map();
      if(selection?.id && selection.data?.state==='ok'){
        const item={...selection.data,title:selection.episode?.title||selection.data.title,show:selection.episode?.show||selection.data.show};
        rows.set(String(selection.id),entry(selection.id,podcastLabel(item),'podcasts.delivery',()=>deliveryFacts(item,item)));
      }
      for(const item of list(input.openDeliveryState?.rows)){
        const key=String(item.episode_id);
        if(item.episode_id && !rows.has(key))rows.set(key,entry(key,podcastLabel(item),'podcasts.delivery',()=>deliveryFacts(item)));
      }
      return [...rows.values()];
    }
    return [];
  };
})();
