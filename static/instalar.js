// Somente o painel. A sessão e os dados continuam sob controle do servidor.
(() => {
  const standalone = matchMedia('(display-mode: standalone)');
  const guides = document.querySelectorAll('.install-guide');
  let promptEvent;
  function update() {
    for (const guide of guides) {
      guide.hidden = standalone.matches || navigator.standalone === true;
      guide.querySelector('button').hidden = !promptEvent;
    }
  }
  for (const guide of guides) {
    guide.querySelector('button').onclick = async () => {
      const event = promptEvent;
      if (!event) return;
      promptEvent = null;
      update();
      try { await event.prompt(); }
      catch { guide.open = true; }
    };
  }
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    promptEvent = event;
    update();
  });
  window.addEventListener('appinstalled', () => {
    promptEvent = null;
    guides.forEach(g => g.hidden = true);
  });
  standalone.addEventListener?.('change', update);
  update();

  // Atualiza a operação sem recarregar formulários em edição.
  function resume() {
    if (!document.hidden && !document.getElementById('dashboard').hidden) refresh();
  }
  document.addEventListener('visibilitychange', resume);
  window.addEventListener('online', resume);
})();
