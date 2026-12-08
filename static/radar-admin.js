(() => {
  const tools = document.getElementById('radar-admin-tools');
  const dialog = document.getElementById('radar-admin-dialog');
  const form = document.getElementById('radar-admin-form');
  const signedIn = tools.dataset.authenticated === 'yes';
  const originalFetch = window.fetch.bind(window);
  const show = () => { if (!dialog.open) dialog.showModal(); };
  document.getElementById('radar-admin-open')?.addEventListener('click', show);
  document.getElementById('radar-admin-close').addEventListener('click', () => dialog.close());
  if (location.hash === '#radar-admin-login' && !signedIn) show();
  if (location.hash === '#radar-forbidden') window.alert('此操作仅限超级管理员。');

  window.addEventListener('submit', event => {
    const element = event.target;
    if (signedIn || !(element instanceof HTMLFormElement) || element === form || element.id === 'radar-registration' ||
        element.method.toLowerCase() !== 'post') return;
    const action = new URL(element.action, location.href);
    if (action.origin !== location.origin || action.pathname === tools.dataset.reportUrl) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    show();
  }, true);

  window.fetch = async (...args) => {
    const response = await originalFetch(...args);
    if (response.headers.get('X-Radar-Admin-Required') === '1') show();
    if (response.headers.get('X-Radar-Super-Required') === '1') window.alert('此操作仅限超级管理员。');
    return response;
  };

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const message = document.getElementById('radar-admin-message');
    try {
      const response = await originalFetch(form.action, {method: 'POST', body: new FormData(form)});
      const result = await response.json();
      if (result.ok) {
        window.location.reload();
      } else {
        if (result.setup) document.getElementById('radar-admin-setup').hidden = false;
        message.textContent = result.message;
      }
    } catch {
      message.textContent = '登录服务暂不可用，请稍后重试。';
    }
  });

  const logout = document.getElementById('radar-admin-logout');
  logout?.addEventListener('click', async () => {
    const response = await originalFetch(logout.dataset.url, {method: 'POST'});
    if (response.ok) window.location.reload();
  });
})();
