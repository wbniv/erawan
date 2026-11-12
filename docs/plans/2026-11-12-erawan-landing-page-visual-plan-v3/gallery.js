const preference = matchMedia('(prefers-reduced-motion: reduce)');
let playing = !preference.matches;
let optedIn = false;
const toggle = document.querySelector('#motion');
const status = document.querySelector('#status');
const strength = document.querySelector('#strength');
const proposals = [...document.querySelectorAll('.proposal')];

function update() {
  const allowed = !preference.matches || optedIn;
  const running = playing && allowed;
  document.body.classList.toggle('motion-on', running);
  document.body.classList.toggle('motion-opt-in', optedIn);
  document.body.classList.toggle('tab-hidden', document.hidden);
  document.body.classList.toggle('subtle', strength.value === 'subtle');
  toggle.textContent = running ? 'Pause motion' : preference.matches && !optedIn ? 'Play motion for this preview' : 'Play motion';
  toggle.setAttribute('aria-pressed', String(running));
  const state = document.hidden ? 'Paused while this tab is hidden.' : running ? 'Playing visible proposals.' : preference.matches && !optedIn ? 'Reduced motion detected: still previews. Press Play to opt in for this page.' : 'Paused on the current frame.';
  const mode = strength.value === 'subtle' ? 'Subtle: original speed, travel and opacity.' : 'Emphasized preview: 4× speed, 3× travel and opacity.';
  status.textContent = `${state} ${mode}`;
}
toggle.addEventListener('click', () => {
  playing = !playing;
  if (playing && preference.matches) optedIn = true;
  update();
});
strength.addEventListener('change', update);
preference.addEventListener('change', () => {
  optedIn = false;
  playing = !preference.matches;
  update();
});
const observer = new IntersectionObserver(entries => {
  entries.forEach(e => e.target.classList.toggle('visible', e.isIntersecting));
}, {threshold: .05});
proposals.forEach(el => observer.observe(el));
document.addEventListener('visibilitychange', update);
document.querySelector('#shortlist').addEventListener('click', e => {
  const only = e.target.getAttribute('aria-pressed') !== 'true';
  e.target.setAttribute('aria-pressed', String(only));
  e.target.textContent = only ? 'Show all 40' : 'Show shortlist (5)';
  proposals.forEach(el => {el.hidden = only && el.dataset.pick !== 'true';});
});
function locate() {
  const target = document.getElementById(location.hash.slice(1));
  if (target?.classList.contains('proposal')) {
    proposals.forEach(el => {el.hidden = false;});
    document.querySelector('#shortlist').setAttribute('aria-pressed', 'false');
    document.querySelector('#shortlist').textContent = 'Show shortlist (5)';
    target.scrollIntoView();
  }
}
addEventListener('hashchange', locate);
update();
requestAnimationFrame(locate);
