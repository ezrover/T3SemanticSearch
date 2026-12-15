const menu = document.getElementById('menu'), nav = document.getElementById('nav');
menu.onclick = () => menu.setAttribute('aria-expanded', nav.classList.toggle('open'));

const q = document.getElementById('q'), box = document.getElementById('results');
q.oninput = () => {
  const term = q.value.trim().toLowerCase();
  box.replaceChildren();
  if (term.length < 2) return;
  const hits = window.SEARCH.filter(p => (p.t + ' ' + p.x).toLowerCase().includes(term));
  for (const p of hits.slice(0, 8)) {
    const a = document.createElement('a'), s = document.createElement('small');
    const i = Math.max(0, p.x.toLowerCase().indexOf(term) - 40);
    a.href = p.u;
    a.textContent = p.t;
    s.textContent = p.x.slice(i, i + 120);
    a.append(s);
    box.append(a);
  }
  if (!hits.length) box.textContent = 'No results';
};
document.addEventListener('keydown', e => { if (e.key === 'Escape') { q.value = ''; box.replaceChildren(); } });

for (const pre of document.querySelectorAll('pre')) {
  const b = document.createElement('button'), text = pre.textContent;
  b.className = 'copy';
  b.textContent = 'Copy';
  b.onclick = () => navigator.clipboard.writeText(text).then(() => {
    b.textContent = 'Copied';
    setTimeout(() => b.textContent = 'Copy', 1500);
  });
  pre.append(b);
}
