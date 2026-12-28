/* Extensions use the existing, authenticated account and worker requests. */
window.BAmcp31 = (() => {
  'use strict';
  let signingOut=false, pending=false;
  const by=id=>document.getElementById(id);
  by('logout-button')?.addEventListener('click',()=>{signingOut=true;});
  function auto(begin){
    if(signingOut||pending)return;
    pending=true;
    begin('start',{kind:'automatic31'}).catch(()=>{
      const node=by('auth-error');
      if(node)node.textContent='Direktzugang nicht möglich. Bitte manuell anmelden.';
    });
  }
  function direct({group,flag,cfg,add}){
    add(group,'p','Der Direktzugang gilt nur bei direkter Verbindung von einzeln freigegebenen privaten IP-Adressen (/32 oder /128). Geräte an diesen Adressen erhalten ohne Passwort Zugriff auf die Verwaltung. Ein zweiter Faktor bleibt erforderlich. Änderungen am Konto erfordern weiterhin das Passwort.');
    return flag(group,'Automatisch ohne Passwort anmelden',cfg.automatic31);
  }
  function keys({section,button,add,input,flag,credentials,base}){
    if(!base.keys31)return;
    const box=section('Benannte Verwaltungsschlüssel');
    add(box,'p','Zum Erstellen und Widerrufen das aktuelle Passwort und ggf. den zweiten Faktor oben eingeben. Ein neuer Schlüssel wird genau einmal angezeigt.');
    const area=add(box,'div'), receipt=add(box,'div');
    function draw(state){
      area.replaceChildren();
      async function change(values){
        receipt.replaceChildren();
        const response=await api('/api/account',{action:'keys31',revision:state.revision,confirm:true,...credentials(),...values});
        if(response.key){
          const field=input(receipt,'Einmaliger Schlüssel','password',response.key);
          field.readOnly=true;
          button(receipt,'Anzeigen',()=>{field.type='text';field.select();});
          button(receipt,'Schließen',()=>receipt.replaceChildren());
        }
        draw((await api('/api/account',{action:'state'})).keys31);
      }
      const roles={read:'Lesen',stats:'Statistik',manage:'Verwalten'};
      for(const row of state.keys){
        const line=add(area,'div');
        add(line,'p',row.name+' · '+roles[row.role]+' · '+row.fingerprint+' · '+(row.expired?'Abgelaufen':'Bis '+new Date(row.expires*1000).toLocaleString('de-DE')));
        button(line,'Widerrufen',()=>change({change:'remove',name:row.name}));
      }
      const grid=add(area,'div','','schedule-fields');
      const name=input(grid,'Name','text'),role=add(add(grid,'label','Rolle'),'select');
      for(const [id,title] of Object.entries(roles))add(role,'option',title).value=id;
      const days=input(grid,'Tage (1–365)','number',30);
      button(area,'Schlüssel erstellen',()=>change({change:'add',name:name.value,role:role.value,days:+days.value}));
      const allow=flag(area,'Verwaltung per /api/v1/key für Lese- und Statistikschlüssel erlauben',state.api);
      add(area,'p','Nur Inhaber eines Verwaltungsschlüssels dürfen diese API verwenden. Verwaltungsschlüssel selbst lassen sich ausschließlich hier ändern.');
      button(area,'API-Freigabe speichern',()=>change({change:'switch',enabled:allow.checked}));
    }
    draw(base.keys31);
  }
  // Convert literal addresses only. No browser DNS, remote URL or file upload.
  function ip33(text) {
    if(typeof text!=='string'||text.length>64||!/^[a-fA-F0-9:.]+$/.test(text))throw Error('IP-Adresse prüfen.');
    let bits=32,parts;
    if(text.includes(':')){
      bits=128;
      const split=text.split('::');
      const left=split[0]?split[0].split(':'):[], right=split[1]?split[1].split(':'):[];
      const n=left.length+right.length;
      if(split.length>2||(split.length===1?n!==8:n>=8))throw Error('IPv6-Adresse prüfen.');
      parts=left.concat(Array(8-n).fill('0'),right);
      if(!parts.every(x=>/^[a-fA-F0-9]{1,4}$/.test(x)))throw Error('IPv6-Adresse prüfen.');
    }else{
      parts=text.split('.');
      if(parts.length!==4||!parts.every(x=>/^(0|[1-9][0-9]{0,2})$/.test(x)&&Number(x)<256))throw Error('IPv4-Adresse prüfen.');
    }
    const value=parts.reduce((v,p)=>(v<<BigInt(bits===32?8:16))+BigInt(parseInt(p,bits===32?10:16)),0n);
    return {bits,value};
  }
  function networks33(text){
    const networks=text.trim().split(/[\s,]+/);
    if(!text.trim()||networks.length>16)throw Error('Ein bis 16 private CIDR-Netze angeben.');
    return networks.map(raw=>{
      const [address,prefix,...extra]=raw.split('/');
      const {bits,value}=ip33(address);
      if(extra.length||!/^[0-9]{1,3}$/.test(prefix)||+prefix>bits)throw Error('Netzpräfix prüfen.');
      const size=1n<<BigInt(bits-Number(prefix)), last=value+size-1n;
      const privateNet=bits===32 ? ((value>=0x0a000000n&&last<=0x0affffffn)||
        (value>=0xac100000n&&last<=0xac1fffffn)||(value>=0xc0a80000n&&last<=0xc0a8ffffn))
        : (value>>121n)===126n&&(last>>121n)===126n;
      if(value%size||!privateNet)throw Error('Bitte die Netzadresse eines privaten Netzes angeben.');
      return {raw,bits,value,last,edges:bits===32&&size>2n};
    });
  }
  function project33(docs,nets){
    const records=[],seen=new Set();
    let skipped=0;
    const valid=s=>typeof s==='string'&&/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,126}$/.test(s);
    function include(name,address,aliases=[],port,tls=false){
      if(typeof address!=='string')throw Error('Adresse fehlt.');
      const [ip,prefix,...extra]=address.split('/');
      const {bits,value}=ip33(ip);
      if(extra.length||prefix!==undefined&&(!/^[0-9]{1,3}$/.test(prefix)||+prefix>bits))throw Error('Adresspräfix prüfen.');
      if(!nets.some(n=>n.bits===bits&&(n.edges?value>n.value&&value<n.last:value>=n.value&&value<=n.last))){
        skipped++;return;
      }
      if(!valid(name)||!Array.isArray(aliases)||aliases.length>16||!aliases.every(valid)||
        typeof tls!=='boolean'||port!=null&&(!Number.isInteger(port)||port<1||port>65535))throw Error('Namen, Aliase und Ports prüfen.');
      // Construct a strict projection, never copy nested Docker fields or raw documents.
      const item={name,address:ip};
      if(aliases.length)item.aliases=aliases.filter(a=>a!==name&&!/^[a-f0-9]{64}$/i.test(a));
      if(port!=null)item.port=port;
      if(tls)item.tls=true;
      const id=JSON.stringify(item);
      if(!seen.has(id)){seen.add(id);records.push(item);}
      if(records.length>1000)throw Error('Bitte einen kleineren Netzbereich wählen.');
    }
    for(const doc of Array.isArray(docs)?docs:(docs?.rows||[docs])){
      if(doc&&Object.hasOwn(doc,'Containers')){
        for(const row of Object.values(doc.Containers||{})){
          for(const key of ['IPv4Address','IPv6Address'])if(row[key])
            include(row.Name?.replace(/^\//,''),row[key],row.Aliases||row.DNSNames||[]);
        }
      }else if(doc?.address)include(doc.name,doc.address,doc.aliases,doc.port,doc.tls);
      else throw Error('Ein Docker-Netzwerkexport oder eine Liste mit Namen und Adressen ist erforderlich.');
    }
    return {records,skipped};
  }
  function passive33({inventory,el,field,button,note,request,form,profile}){
    const box=el(inventory,'details');
    el(box,'summary','Docker-Inventar ohne Netzwerkzugriff');
    note(box,'Liest einen Export von docker network inspect oder eine Liste mit Namen und Adressen. Keine Dienstabfrage. Für neue Verbindungen erst den Entwurf prüfen.');
    const area=el(box,'div');
    const read=async()=>draw(await request('inventory31',{passive33:'read'}));
    button(box,'Passives Inventar laden',read);
    function draw(s,previous){
      area.replaceChildren();
      const net=field(area,'Private IPv4- und IPv6-Netze (CIDR, durch Komma getrennt)',s.networks.join(', '));
      const interval=field(area,'docker.json erneut lesen nach Sekunden (0 für einmalig)',s.interval,'number');
      const raw=field(area,'Lokalen Netzwerkexport auswählen','','file');
      raw.accept='.json,application/json';
      const projected=el(area,'div');
      const results=el(area,'div');
      const records=s.candidates;
      const mapping=new Map();
      const names=new Set(records.map(r=>r.name));
      const changed=()=>{if(save)save.disabled=true;};
      let save;
      net.oninput=interval.oninput=changed;
      function edit(target,name){
        if(mapping.has(name))return;
        const old=s.rules.find(r=>r.name===name);
        const select=el(el(target,'label','Zuordnung für '+name),'select');
        const choices=[['','Automatisch'],['ignore','Ausblenden'],
          ...Object.keys(s.defaults).sort().map(k=>[k,'Dienst · '+k]),
          ...s.profiles.map(k=>['profile:'+k,'Profil · '+k])];
        if(old&&!choices.some(([key])=>key===old.target))choices.push([old.target,'Profil fehlt · '+old.target.slice(8)]);
        for(const [key,title] of choices)el(select,'option',title).value=key;
        select.value=old?.target||'';
        const port=field(target,'Port für '+name+' (leer für Vorgabe)',old?.port||'','number');
        const tls=field(target,'HTTPS für '+name,!!old?.tls,'checkbox');
        const toggle=()=>{port.disabled=tls.disabled=!Object.hasOwn(s.defaults,select.value);};
        toggle();
        select.onchange=()=>{toggle();changed();};
        port.oninput=tls.onchange=changed;
        mapping.set(name,()=>({name,target:select.value,port:port.disabled||!port.value?null:+port.value,tls:!tls.disabled&&tls.checked}));
      }
      async function review(source,chosen){
        const rules=Array.from(mapping.values(),fn=>fn()).filter(r=>r.target);
        const args={inventoryRevision:s.revision,networks:networks33(net.value).map(n=>n.raw),
          source,interval:source==='docker'?Number(interval.value):0,rules};
        if(chosen)args.records=chosen;
        if(JSON.stringify(args).length>60000)throw Error('Auswahl zu groß. Bitte weniger Adressen auswählen.');
        draw(await request('inventory31',{...args,passive33:'review'}),args);
      }
      raw.onchange=()=>{changed();projected.replaceChildren();};
      button(area,'Export im Browser bereinigen',async()=>{
        changed();projected.replaceChildren();
        const file=raw.files?.[0], cidrs=net.value;
        if(!file||file.size>4194304)throw Error('Bitte eine JSON-Datei bis 4 MiB auswählen.');
        let data;
        try{data=JSON.parse(await file.text());}catch{throw Error('Die Datei enthält kein gültiges JSON.');}
        if(file!==raw.files?.[0]||cidrs!==net.value)return;
        const view=project33(data,networks33(cidrs));
        note(projected,view.records.length+' Adressen im Netz · '+view.skipped+' außerhalb. Nur die angezeigten ausgewählten Daten werden zur Prüfung gesendet. Namen auf vertrauliche Angaben prüfen.');
        if(!view.records.length)return;
        const all=field(projected,'Alle angezeigten Adressen auswählen',false,'checkbox');
        const lines=view.records.map(r=>[r,field(projected,[r.name,r.address,...(r.aliases||[]),r.port,r.tls?'HTTPS':''].filter(Boolean).join(' · '),false,'checkbox')]);
        all.onchange=()=>lines.forEach(([,c])=>{c.checked=all.checked;});
        button(projected,'Bereinigte Auswahl prüfen',()=>{
          if(net.value!==cidrs)throw Error('Netze geändert. Bitte Export erneut bereinigen.');
          const selected=lines.filter(([,c])=>c.checked).map(([row])=>row);
          if(!selected.length)throw Error('Bitte mindestens eine Adresse auswählen.');
          return review('file',selected);
        });
      });
      button(area,'Eingebundene docker.json prüfen',()=>review('docker'));
      if(s.source){
        note(results,(s.proof?'Vorschau':'Gespeicherter Stand')+' · '+records.length+' Einträge · '+(s.skipped||0)+' Adressen außerhalb des Bereichs'+(s.checked?' · '+new Date(s.checked*1000).toLocaleString('de-DE'):''));
        if(s.failure)note(results,'Letztes Einlesen fehlgeschlagen. Hier erscheint der letzte gültige Stand.');
        const states={added:'Bereits eingerichtet',assigned:'Manuell verknüpft',missing:'Zugeordnetes Profil fehlt',configured:'Anderes Profil bereits eingerichtet',new:'Neu','maybe-second':'Weitere Instanz möglich',ignored:'Ausgeblendet',unknown:'Dienst wählen',ambiguous:'Mehrdeutig · bitte zuordnen'};
        for(const r of records){
          const line=el(results,'details');
          el(line,'summary',[r.name,r.kind,states[r.status],r.instanceId].filter(Boolean).join(' · '));
          note(line,[...r.addresses,...r.aliases].join(' · '));
          edit(line,r.name);
          if(!s.proof&&!s.failure&&['new','maybe-second'].includes(r.status))for(const url of r.urls)
            button(line,'Profilentwurf öffnen · '+url,()=>{profile(form,{kind:r.kind,url,suggestion:true});form.scrollIntoView?.();});
        }
        for(const r of s.rules)if(!names.has(r.name))edit(results,r.name);
        button(results,'Zuordnungen erneut prüfen',()=>review(s.source,previous?.records));
        if(s.proof){
          note(results,'Speichern ersetzt den bisherigen Inventarstand und seine Regeln. Verbindungsprofile bleiben unverändert. Änderungen vor dem Speichern erneut prüfen.');
          save=button(results,'Geprüftes Inventar speichern',async()=>{
            if(!window.confirm('Den geprüften Inventarstand und seine Zuordnungen übernehmen?'))return;
            draw(await request('directory31',{...previous,proof:s.proof,passive33:'save',confirmed:true}));
          });
        }
        if(s.revision&&!s.proof)button(results,'Inventar und Regeln entfernen',async()=>{
          if(!window.confirm('Nur die Inventardaten und Zuordnungen entfernen? Verbindungen bleiben erhalten.'))return;
          draw(await request('directory31',{inventoryRevision:s.revision,passive33:'clear',confirmed:true}));
        });
      }
    }
  }
  function inventory({inventory,el,field,button,note,request,state,form,profile}){
    passive33({inventory,el,field,button,note,request,form,profile});
    const box=el(inventory,'details');
    el(box,'summary','Automatische Erkennung im privaten Netz');
    const area=el(box,'div');
    function draw(s){
      area.replaceChildren();
      const enabled=field(area,'Diensteliste regelmäßig aktualisieren',s.enabled,'checkbox');
      note(area,'Die Verzeichnisse unter /service-inventory sind optional. Neue Profile werden erst nach deiner Auswahl und Prüfung gespeichert.');
      const docker=field(area,'Docker-Netzwerke (docker.json)',s.sources.includes('docker'),'checkbox');
      const dns=field(area,'DNS-SD (dnssd.json)',s.sources.includes('dnssd'),'checkbox');
      const active=field(area,'Docker-DNS für ausgewählte Dienste abfragen',s.sources.includes('docker_dns'),'checkbox');
      const names=el(area,'div');
      names.hidden=!active.checked;
      active.onchange=()=>{names.hidden=!active.checked};
      note(names,'Wähle bis zu 12 bekannte Namen im gemeinsamen Docker-Netz. Nur Adressen im eingetragenen Netz werden angezeigt. Der Port ist ein Vorschlag. Es wird keine Verbindung zum Dienst aufgebaut.');
      const aliases=(s.catalog||[]).map(name=>[name,field(names,name,!!s.aliases?.includes(name),'checkbox')]);
      note(names,'Docker kann unbekannte Namen an seinen übergeordneten DNS-Server weiterleiten.');
      const consent=field(names,'Die ausgewählten Namen dürfen über Docker-DNS aufgelöst werden',false,'checkbox');
      const network=field(area,'Freigegebenes privates Netz (CIDR)',s.network);
      const interval=field(area,'Prüfintervall in Sekunden (60–86400)',s.interval,'number');
      const accepted=field(area,'Verzeichnisse und Netzbereich geprüft',false,'checkbox');
      button(area,'Regel speichern',async()=>draw(await request('directory31',{
        inventoryRevision:s.revision,enabled:enabled.checked,confirmed:accepted.checked,
        sources:[...(docker.checked?['docker']:[]),...(dns.checked?['dnssd']:[]),...(active.checked?['docker_dns']:[])],
        dnsConsent:active.checked&&consent.checked,aliases:active.checked?aliases.filter(([,f])=>f.checked).map(([name])=>name):[],
        network:network.value.trim(),interval:+interval.value})));
      if(s.enabled)button(area,'Erneut einlesen',async()=>draw(await request('inventory31',{refresh:true})));
      if(s.checked)note(area,'Letzte Prüfung '+new Date(s.checked*1000).toLocaleString('de-DE')+' · '+s.candidates.length+' Treffer');
      if(s.failures?.length)note(area,'Quelle nicht verfügbar oder ungültig · '+s.failures.join(', '));
      if(s.failures?.includes('Docker-DNS'))note(area,'Docker-DNS erfordert den Resolver 127.0.0.11 im Container. Prüfe das gemeinsame Docker-Netz.');
      for(const [name,reason] of Object.entries(s.issues||{}))note(area,name+' · '+reason);
      for(const item of s.candidates){
        const title=item.origin+' · '+item.kind+' · '+item.url;
        if(['added','configured'].includes(item.status))note(area,title+' · Bereits eingerichtet');
        else button(area,title+(item.status==='maybe-second'?' · Weitere Instanz':''),()=>{
          profile(form,{...item,suggestion:true});form.scrollIntoView?.();
        });
      }
    }
    button(box,'Freigabe und Ergebnisse laden',async()=>draw(await request('inventory31')));
  }
  function oauth({m,auth,form,inputs,e,field,help,button,checks,call}){
    const p=m.oauth||{};
    const outcome=e(auth,'p');
    button(auth,'Schlüsseldienst vor dem Speichern testen',async()=>{
      const r=await call('mcp.oauthTest31',{issuer:form.issuer.value.trim(),jwks_uri:form.jwks_uri.value.trim()});
      const status={ok:'Schlüsseldienst erreichbar',unreachable:'Nicht erreichbar',redirect:'Weiterleitung abgewiesen',
        http:'HTTP-Fehler','too-large':'Antwort über 1 MiB','not-json':'Ungültige JSON-Antwort',
        'no-keys':'Keine Schlüssel','no-usable-keys':'Keine geeigneten Signaturschlüssel'};
      outcome.textContent=[status[r.outcome]||'Prüfung fehlgeschlagen',...r.keys.map(k=>k.kid+' · '+k.alg+' · '+(k.usable?'geeignet':'abgelehnt'))].join(' / ');
    });
    const pane=e(auth,'details');e(pane,'summary','Schreibrechte für OAuth');
    help(pane,'Ein Schreib-Scope umfasst auch Lesen. Der Lösch-Scope umfasst Schreiben. Jeder Zugriff bleibt auf die gewählten Werkzeuge begrenzt. Für automatische OAuth-Erkennung den externen TLS-Host unten eintragen. Erst nach Freigabe einer konkreten Aktion in der Vorschau darf das Konto diese ausführen.');
    const write=field(pane,'Schreib-Scope',p.write_scope||'arr-mcp:write');
    const remove=field(pane,'Lösch-Scope',p.delete_scope||'arr-mcp:destructive');
    const days=field(pane,'Schreibrechte in Tagen (1–3650)',30,'number');
    const selected=checks(pane,Object.fromEntries((m.mutations||[]).map(k=>[k,k])),p.actions||[]);
    const permit=field(pane,'Ausgewählte Aktionen freigeben',false,'checkbox');
    const proof=field(pane,'Für Löschaktionen LÖSCHEN eingeben');
    return ()=>{
      const actions=selected();
      return {write_scope:write.value.trim(),delete_scope:remove.value.trim(),actions,
        days:+days.value,allow_once:permit.checked,deletion:actions.some(a=>m.deletions.includes(a)),confirm_delete:proof.value};
    };
  }
  function grant({mcp,request,data,result,target,verify,agree,button,field,el,out,choice,note,current,reload}){
    const clients=[...(mcp.accounts||[]),...(mcp.oauth?[mcp.oauth]:[])].filter(a=>
      mcp.external&&a.actions?.includes(data.name)&&a.expires*1000>Date.now());
    if(!clients.length)return;
    const box=el(out,'details');
    el(box,'summary','Externe Ausführung nach eigener Vorschau erlauben');
    note(box,'Gilt nur für dieses Werkzeug, Ziel, Eingaben und dieselbe Wirkung. Der Assistent muss jede Aktion zuerst prüfen und den einmalig gültigen Bestätigungscode mitsenden. Löschungen bleiben auf eine Ausführung begrenzt.');
    const owner=choice(box,'Konto',clients.map(a=>[a.name,a.name]),clients[0].name);
    const minutes=field(box,'Dauer in Minuten (1–1440)',15,'number');
    const destructive=mcp.deletions.includes(data.name);
    const proof=destructive?field(box,'LÖSCHEN zur Bestätigung eingeben'):null;
    const uses=destructive?null:field(box,'Maximale Ausführungen (1–10)',1,'number');
    button(box,'Genau diese Aktion freigeben',async()=>{
      if(!current()||verify.value!==target||!agree.checked)throw Error('Ziel und Auswirkungen bestätigen.');
      await request('authorize31',{...data,target,agree:true,ticket:result.ticket,account:owner.value,
        uses:uses?+uses.value:1,minutes:+minutes.value,confirm_delete:proof?.value||''});
      await reload();
    });
  }
  function active({m,accounts,button,help,call,reload}){
    for(const grant of m.grants31||[]){
      help(accounts,grant.account+' · '+grant.name+' · '+grant.service+' · '+grant.target+' · noch '+grant.left+' bis '+new Date(grant.until*1000).toLocaleString('de-DE'));
      button(accounts,'Aktion widerrufen',async()=>{await call('arr.revoke31',{id:grant.id});await reload();});
    }
  }
  return {auto,direct,keys,inventory,grant,oauth,active};
})();
