(() => {
  'use strict';
  const sections = [...document.querySelectorAll('.local-tab')];
  function update() {
    const target = sections.find(section => '#' + section.id === location.hash) || sections[0];
    sections.forEach(section => { section.hidden = section !== target; });
    document.querySelectorAll('.nav a').forEach(link => {
      const active = link.hash === '#' + target.id;
      link.classList.toggle('active',active);
      if (active) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    });
    window.scrollTo({top:0,behavior:'instant'});
  }
  window.addEventListener('hashchange',update);
  update();
})();
