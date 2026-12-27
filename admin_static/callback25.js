(async()=>{
  const params=new URLSearchParams(location.search);
  history.replaceState(null,'','/auth/callback');
  const proof=sessionStorage.getItem('ba.flow25');
  sessionStorage.removeItem('ba.flow25');
  const csrf=document.cookie.match(/(?:^|;\s*)sync_admin_csrf=([^;]+)/)?.[1];
  try{
    if(!csrf||!proof||params.get('error')) throw Error();
    const r=await fetch('/api/identity/finish',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({state:params.get('state'),code:params.get('code'),proof,iss:params.get('iss')||undefined})});
    if(!r.ok)throw Error();
    location.replace('/');
  }catch{
    document.body.textContent='Anmeldung fehlgeschlagen oder abgelaufen. ';
    const a=document.createElement('a');a.href='/';a.textContent='Zurück zur Anmeldung';document.body.append(a);
  }
})();
