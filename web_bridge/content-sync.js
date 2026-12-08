/* Sync all companies, including built-ins. Keep the active reader DOM intact. */
(() => {
  let busy=false,signature;
  const fingerprint=data=>JSON.stringify({companies:data.companies.map(({bake,...c})=>c),posts:data.posts});
  try{signature=fingerprint(JSON.parse(document.getElementById('content-data').textContent));}catch{}
  async function refresh(){
    if(busy||document.hidden||!window.MianjinContent)return;
    busy=true;
    try{
      const response=await fetch('/api/v2/content',{cache:'no-store'});
      if(!response.ok)return;
      const next=await response.json(), sig=fingerprint(next);
      if(sig!==signature){window.MianjinContent.update(next);signature=sig;document.dispatchEvent(new Event('mj-content-updated'));}
    }catch{}finally{busy=false;}
  }
  setInterval(refresh,5000);
  window.addEventListener('focus',refresh);
  window.addEventListener('hashchange',refresh);
  document.addEventListener('visibilitychange',refresh);
  refresh();
})();
