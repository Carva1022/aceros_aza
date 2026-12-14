async function actualizarPanel() {
  const msg=document.getElementById('live-msg');
  try {
    const r=await fetch('/',{cache:'no-store',headers:{'X-Requested-With':'XMLHttpRequest'},signal:AbortSignal.timeout(8000)});
    if(r.redirected){location.replace('/login');return;}
    const panel=new DOMParser().parseFromString(await r.text(),'text/html').getElementById('current-panel');
    if(!r.ok || !panel)throw Error();
    document.getElementById('current-panel').replaceWith(panel);
    msg.textContent='Última consulta '+new Date().toLocaleTimeString()+' · cada 5 segundos';
  }catch{msg.textContent='Sin conexión. Se muestran datos anteriores.';}
  setTimeout(actualizarPanel,5000);
}
setTimeout(actualizarPanel,5000);
