(() => {
  'use strict';
  const sections = [...document.querySelectorAll('.local-tab')];
  const heading = document.querySelector('.page-head h1');
  const original = heading.textContent;
  const demo = original.includes('DEMO');
  function update() {
    const target = sections.find(section => '#' + section.id === location.hash) || sections[0];
    sections.forEach(section => { section.hidden = section !== target; });
    document.querySelectorAll('.nav a').forEach(link => {
      const active = link.hash === '#' + target.id;
      link.classList.toggle('active',active);
      if (active) {
        link.setAttribute('aria-current','page');
        heading.textContent = target.id === 'overview' ? original : link.textContent + (demo ? ' · DEMO' : '');
      }
      else link.removeAttribute('aria-current');
    });
    window.scrollTo({top:0,behavior:'instant'});
  }
  window.addEventListener('hashchange',update);
  update();
})();
