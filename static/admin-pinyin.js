(() => {
  const name = document.getElementById('admin-nickname');
  const pinyin = document.getElementById('admin-pinyin');
  let generation = 0;
  pinyin.addEventListener('input', () => generation++);
  name.addEventListener('input', async () => {
    const current = ++generation;
    if (!name.value.trim()) {
      pinyin.value = '';
      return;
    }
    const url = new URL(pinyin.dataset.url, location.href);
    url.searchParams.set('nickname', name.value.trim());
    try {
      const response = await fetch(url);
      if (!response.ok) return;
      const value = await response.json();
      if (generation === current) pinyin.value = value.pinyin;
    } catch {
      // Keep the editable pinyin field available if the request fails.
    }
  });
})();
