(() => {
  const panel = document.createElement('div');
  panel.style.cssText = 'max-width:1080px;margin:16px auto;padding:16px;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px';
  const label = document.createElement('span');
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = 'Update now';
  label.setAttribute('role', 'status');
  panel.append(label, button);
  const header = document.querySelector('header');
  async function read() {
    try {
      const response = await fetch('/api/update', {cache:'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (!data.version) return;
      if (!panel.isConnected) {
        const slot = document.getElementById('updatePanel');
        if (slot) slot.append(panel);
        else if (header) header.after(panel);
        else document.body.append(panel);
      }
      const when = new Date(data.checked*1000).toLocaleString('en-GB',
        {timeZone:'Europe/London',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'});
      const delayed = Date.now()/1000-data.checked > 900;
      label.textContent = 'Version '+data.version+' · '+(delayed?'Update check overdue':data.message)+' · '+when+' UK';
    } catch {
      label.textContent = 'Monitor unavailable. Retrying…';
    }
  }
  button.onclick = async () => {
    button.disabled = true;
    try {
      const response = await fetch('/api/update', {method:'POST',headers:{'X-Fox-Update':'check'}});
      label.textContent = response.ok ? 'Checking for updates…' : 'Unable to request update';
    } catch {
      label.textContent = 'Connection interrupted. Retrying status…';
    }
    setTimeout(() => {button.disabled=false; read();}, 10000);
  };
  read();
  setInterval(read, 30000);
})();
