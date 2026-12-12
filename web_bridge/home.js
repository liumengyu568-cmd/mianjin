(() => {
  const home=document.getElementById('home');
  const appliance = document.getElementById('appliance');
  const lever = document.getElementById('lever');
  const cancel = document.getElementById('cancel');
  const status = document.getElementById('status');
  let baking = false, timers = [];
  function resetBake() {
    timers.forEach(clearTimeout); timers = []; baking = false;
    appliance.dataset.state = 'idle';
    appliance.style.setProperty('--lever-travel', '0');
    lever.disabled = false; cancel.hidden = true; status.textContent = '';
  }
  lever.addEventListener('click', () => {
    if (baking) return;
    baking = true; lever.disabled = true; cancel.hidden = false;
    appliance.dataset.state = 'baking';
    appliance.style.setProperty('--lever-travel', '1');
    status.textContent = '正在烘烤面筋…';
    timers.push(setTimeout(() => {
      appliance.dataset.state = 'ready';
      appliance.style.setProperty('--lever-travel', '0');
      status.textContent = '烤好啦，正在出炉…';
    }, 3200));
    timers.push(setTimeout(() => {
      resetBake();
      document.getElementById('search-form').requestSubmit();
    }, 5000));
  });
  // Prevent Enter from skipping the animation while the handle is down.
  window.addEventListener('submit', e => {
    if (e.target.id === 'search-form' && baking) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  cancel.addEventListener('click', () => { resetBake(); status.textContent = '已取消'; });
  window.addEventListener('hashchange', resetBake);
  function draw(){
    if(home.hidden)return;
    const base=home.getBoundingClientRect();
    const box=id=>document.getElementById(id).getBoundingClientRect();
    const lever=box('lever'), knob=home.querySelector('.library-knob').getBoundingClientRect();
    const kx=knob.left-base.left+knob.width*.55,ky=knob.bottom-base.top+5;
    document.getElementById('guide-knob').setAttribute('d',`M ${kx-65} ${ky+42} Q ${kx-15} ${ky+65} ${kx+8} ${ky+36} Q ${kx+20} ${ky+20} ${kx} ${ky}`);
    const lx=lever.left-base.left+4,ly=lever.top-base.top+lever.height*.5;
    document.getElementById('guide-lever').setAttribute('d',`M ${lx-65} ${ly+90} Q ${lx-95} ${ly+58} ${lx-60} ${ly+45} Q ${lx-25} ${ly+40} ${lx-45} ${ly+15} Q ${lx-55} ${ly-3} ${lx-6} ${ly}`);
  }
  new ResizeObserver(draw).observe(home);
  window.addEventListener('hashchange',()=>requestAnimationFrame(draw));
  window.addEventListener('load',draw);draw();
})();
