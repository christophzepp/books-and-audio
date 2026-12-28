(()=>{
  const by=id=>document.getElementById(id);
  async function begin(route,details){
    const value=await api('/api/identity/'+route,details);
    if(value.url){
      sessionStorage.setItem('ba.flow25',value.proof);
      location.assign(value.url);
    }else location.reload();
  }
  window.BAProviders25=result=>{
    const area=by('providers25');
    if(!area)return;
    area.replaceChildren();
    by('auth-submit').hidden=!!result.exclusive;
    for(const id of ['auth-password','auth-username'])by(id).parentNode.hidden=!!result.exclusive;
    if(!result.authenticated && result.providers?.automatic31 && window.BAmcp31)window.BAmcp31.auto(begin);
    for(const [kind,label] of Object.entries(result.providers||{})){
      if(kind==='automatic31')continue;
      const btn=document.createElement('button');area.append(btn);btn.className='secondary full';
      btn.textContent='Anmelden über '+label;
      btn.onclick=async()=>{
        btn.disabled=true;
        try{await begin('start',{kind,otp:by('auth-code24').value.trim()});}
        catch(e){by('auth-error').textContent=e.message;btn.disabled=false;}
      };
    }
    by('support25')?.remove();
    if(result.support){
      const a=document.createElement('a');a.id='support25';a.href='https://github.com/christophzepp/books-and-audio';
      a.rel='noopener noreferrer';a.target='_blank';a.textContent='Books & Audio unterstützen · GitHub';
      document.querySelector('.sidebar-bottom')?.prepend(a);
    }
  };
  window.BAAccount25=({base,password,code,dialog,message,add,input})=>{
    if(!base.identity)return;
    const cfg=base.identity;
    const section=title=>{const el=add(dialog,'details');add(el,'summary',title);return el};
    const credentials=()=>({password:password.value,code:code.value.trim()});
    const button=(el,title,run)=>{
      const b=add(el,'button',title,'secondary');
      b.onclick=async()=>{b.disabled=true;try{await run()}catch(e){message.hidden=false;message.textContent=e.message;message.scrollIntoView?.()}finally{b.disabled=false}};
    };
    const flag=(el,label,value=false)=>{const x=input(el,label,'checkbox');x.checked=value;return x};
    async function save(values){
      await api('/api/account',{action:'identity25',...credentials(),...values}); location.reload();
    }
    const files=section('Programmdateien');
    const result=add(files,'p','Die Prüfung liest Programmdateien und die Prüfliste der Installation. Medien bleiben unberührt.');
    button(files,'Integrität prüfen',async()=>{
      const check=await api('/api/integrity');
      result.textContent=check.ok?check.files+' Dateien stimmen mit dem Build überein.':check.count+' Abweichungen · '+check.changes.join(' · ');
    });
    const group=section('Sitzung und Netzwerk');
    const minutes=input(group,'Sitzungsdauer in Minuten (5 bis 43.200)','number',cfg.minutes);
    const banner=flag(group,'Unterstützungslink anzeigen',cfg.banner);
    const allow=input(group,'Zulässige IP-Netze (CIDR, leer für alle)','text',cfg.allow.join(', '));
    add(group,'p','Nur vertrauenswürdige private Netze freigeben. Ein Anmeldeproxy muss die Benutzerkennung selbst setzen und eingehende Header des Clients verwerfen. Ein zweiter Faktor bleibt erforderlich, wenn er eingerichtet ist.');
    const proxies=input(group,'Vertrauenswürdige Proxy-Netze (CIDR)','text',cfg.proxies.join(', '));
    const header=add(add(group,'label','Anmelde-Header'),'select');
    for(const h of ['','Remote-User','X-Forwarded-User','X-Auth-Request-User','X-Authenticated-User']){
      const opt=add(header,'option',h||'Keine Proxy-Anmeldung');opt.value=h;opt.selected=h===cfg.header;
    }
    const local=input(group,'Passwortlose Anmeldung aus diesen privaten Netzen (CIDR)','text',cfg.local.join(', '));
    const direct=window.BAmcp31?.direct({group,flag,cfg,add});
    const only=flag(group,'Ausschließlich OpenID Connect',cfg.only);only.disabled=!cfg.linked;
    const loopback=flag(group,'Ausschließlich lokaler Zugang ohne Anmeldepasswort',!!base.active32);
    loopback.disabled=!base.isolated32;
    if(cfg.loopback32&&!base.active32)add(group,'p','Die gespeicherte Freigabe ist inaktiv. Eine Änderung von Konto oder Passwort und ein anderer Anschluss erfordern eine neue Bestätigung. Durch Speichern ohne Haken löscht du die bisherige Freigabe.');
    add(group,'p',base.isolated32
      ? 'Nur auf einem privaten Einzelplatzrechner aktivieren. Alle lokalen Programme können den Zugang nutzen. Keine Weiterleitung oder Proxy-Anbindung einrichten. Andere Anmeldewege oben deaktivieren. Ein zweiter Faktor und die Passwortprüfung für Sicherheitsänderungen bleiben erhalten. Zum Zurücksetzen die Option abwählen und speichern.'
      : 'Der lokale Zugang ist inaktiv. Er setzt eine Bindung des Programms an 127.0.0.1 und einen direkten Aufruf über diese Adresse voraus. Eine lokale Docker-Portfreigabe allein genügt nicht.');
    const confirm=flag(group,'Ich habe die Anmeldewege und erlaubten Netze geprüft');
    button(group,'Speichern und alle Sitzungen beenden',()=>save({minutes:+minutes.value,banner:banner.checked,
      allow:allow.value,proxies:proxies.value,header:header.value,local:local.value,only:only.checked,automatic31:!!direct?.checked,loopback32:loopback.checked,confirm:confirm.checked}));
    const oidc=section('OpenID Connect und Plex');
    add(oidc,'p','Verknüpfungen erfordern HTTPS. Zur Bestätigung oben das aktuelle Passwort und ggf. einen neuen zweiten Faktor eingeben.');
    const fields={};
    for(const [k,text,value] of [['label','Anzeigename','OpenID Connect'],['issuer','Aussteller',''],['client','Client-ID',''],['secret','Client-Geheimnis (bei Bedarf)',''],['scope','Berechtigungen','openid profile'],['callback','Registrierte Rücksprungadresse',location.origin+'/auth/callback']])
      fields[k]=input(oidc,text,k==='secret'?'password':'text',cfg.oidc[k]||value);
    button(oidc,cfg.linked?'Identität erneut verknüpfen':'OpenID Connect verknüpfen',()=>begin('link',{kind:'oidc',...credentials(),
      ...Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,v.value]))}));
    button(oidc,cfg.plex?'Plex erneut verknüpfen':'Plex verknüpfen',()=>begin('link',{kind:'plex',...credentials()}));
    for(const k of ['oidc','plex'])if(k==='oidc'?cfg.linked:cfg.plex)
      button(oidc,k.toUpperCase()+' trennen und abmelden',()=>save({remove:k}));
    window.BAmcp31?.keys({section,button,add,input,flag,credentials,base});
    window.BABackup25?.({section,button,add,input,flag,credentials});
  };
})();
window.BABackup25=({section,button,add,input,credentials})=>{
  const box=section('Sicherungen und Konfigurationsarchive');
  const area=add(box,'div');
  const read=p=>api('/api/backup',p);
  const draw=data=>{
    area.replaceChildren();
    add(area,'p','Speicherort auf der NVMe im Zustandsordner unter backups25. Jede Datenbank wird einzeln konsistent gesichert. Die Konfigurationsarchive sind verschlüsselt. Schlüssel und Medien separat sichern. Für Änderungen das aktuelle Passwort und ggf. einen frischen zweiten Faktor eingeben.');
    const form=add(area,'div','','schedule-fields'),vars={};
    for(const [k,label] of [['database','Datenbanken alle x Stunden'],['settings','Einstellungen alle x Stunden'],['retain','Anzahl je Archivtyp']]){
      vars[k]=input(form,label,'number',data.config[k]);vars[k].min=0;vars[k].max=k==='retain'?200:8760;
    }
    add(area,'p','0 deaktiviert den jeweiligen Zeitplan. Bei Anzahl 0 bleiben alle Archive erhalten. Nach erfolgreicher Sicherung werden überzählige ältere Archive desselben Typs entfernt.');
    button(area,'Zeitplan speichern',async()=>draw(await read({action:'save',...credentials(),...Object.fromEntries(Object.entries(vars).map(([k,x])=>[k,+x.value]))})));
    for(const [kind,title] of [['database','Datenbanken'],['settings','Einstellungen']]){
      add(area,'h4',title+(data.stale[kind]?' · Sicherung überfällig':''));
      button(area,title+' jetzt sichern',async()=>draw(await read({action:'run',kind,...credentials()})));
      const list=add(area,'details');add(list,'summary','Archive ('+data.files[kind].length+')');
      for(const row of data.files[kind]){
        const el=add(list,'div');
        add(el,'p',new Date(row.modified*1000).toLocaleString('de-DE')+' · '+Math.ceil(row.size/1024)+' KiB · '+row.name);
        if(kind==='settings'){
          const preview=add(el,'ul');
          button(el,'Import simulieren',async()=>{
            const result=await read({action:'preview',file:row.name});
            preview.replaceChildren();
            for(const diff of result.diff)add(preview,'li',diff.name+' · '+diff.state);
          });
        }
      }
    }
  };
  button(box,'Archive und Zeitplan laden',async()=>draw(await read({action:'state'})));
};
