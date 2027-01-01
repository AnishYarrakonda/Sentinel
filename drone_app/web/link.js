'use strict';
/* The connection to the program on this computer. Every request carries the secret word that
   Terminal put in the address, so no other web page can send commands. */
window.makeLink = () => {
  const word = location.hash.slice(1) || sessionStorage.getItem('sentinel-word') || '';
  if (location.hash) {                       // keep it for a reload, but not in the address bar
    sessionStorage.setItem('sentinel-word', word);
    history.replaceState(null, '', location.pathname);
  }
  let on, lastSent = 0, lastNumber = 0, waiting = 0, lost = null;

  async function ask(what, data = {}) {
    const answer = await fetch('/do/' + what, {method: 'POST', body: JSON.stringify(data),
      headers: {'X-Sentinel': word, 'Content-Type': 'application/json'}, cache: 'no-store'});
    return answer.ok ? answer.json() : undefined;
  }
  async function listen() {
    const answer = await fetch('/news', {headers: {'X-Sentinel': word}, cache: 'no-store'});
    if (answer.status === 403) return 'wrong word';
    const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = '';
    for (;;) {
      const {value, done} = await reader.read();
      if (done) return 'ended';
      const lines = (rest + value).split('\n');
      rest = lines.pop();
      for (const text of lines) {
        if (!text) continue;
        const [kind, data] = JSON.parse(text);
        lost = null;
        kind === 'info' ? on.onInfo(data) : on.onFrame(data);
      }
    }
  }
  async function keepListening() {
    for (;;) {
      const why = await listen().catch(() => 'failed');
      if (why === 'wrong word') return on.onGone('This page is from an older start. Use the newest address from Terminal.');
      lost = lost || performance.now();
      if (performance.now() - lost > 1500) on.onGone('The program stopped. Look at Terminal.');
      await new Promise(done => setTimeout(done, 250));
    }
  }
  return {
    start(hooks) { on = hooks; keepListening(); },
    send: ask,
    /* The page really drew picture number n. The program lands the drone without this. */
    drawn(n) {
      const now = performance.now();
      if (n === lastNumber || now - lastSent < 80 || waiting > 3) return;
      lastNumber = n; lastSent = now; waiting++;
      ask('drawn', n).catch(() => {}).finally(() => waiting--);
    }};
};
