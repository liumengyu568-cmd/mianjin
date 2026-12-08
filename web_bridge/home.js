(() => {
  const home=document.getElementById('home');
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
