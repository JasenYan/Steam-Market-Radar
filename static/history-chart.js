(() => {
  const canvas = document.getElementById('radar-history-canvas');
  if (!canvas) return;
  const context = canvas.getContext('2d');
  if (!context) return;
  const metric = document.getElementById('radar-history-metric');
  const tip = document.getElementById('radar-history-point');
  const legend = document.getElementById('radar-history-legend');
  const rows = JSON.parse(document.getElementById('radar-history-data').textContent)
    .map(([raw, time, players, reviews, cnreviews]) => ({
      time, players, reviews, cnreviews,
      stamp: Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw) ? raw : raw.replace(' ', 'T') + '+08:00')
    }))
    .filter(row => Number.isFinite(row.stamp))
    .sort((a, b) => a.stamp - b.stamp);
  const modes = {
    reviews: [['reviews', '总评价', '#74b5ff'], ['cnreviews', '简中评价', '#57d9ab']],
    players: [['players', '在线人数', '#74b5ff']]
  };
  const format = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 1});
  let points = [];
  let selected = -1;

  function draw() {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.font = '12px system-ui';
    const series = modes[metric.value];
    legend.replaceChildren(...series.map(([, label, color]) => {
      const item = document.createElement('span');
      item.style.cssText = 'display:inline-block;margin-right:12px;color:' + color;
      item.textContent = '● ' + label;
      return item;
    }));
    const data = rows.filter(row => series.some(([key]) => Number.isFinite(row[key])));
    points = [];
    selected = -1;
    tip.hidden = true;
    context.fillStyle = '#a8bfd7';
    if (!data.length) {
      context.fillText('暂无有效采样', 12, 28);
      return;
    }
    let maximum = 1;
    for (const row of data) {
      for (const [key] of series) if (Number.isFinite(row[key])) maximum = Math.max(maximum, row[key]);
    }
    const step = Math.pow(10, Math.floor(Math.log10(maximum / 4)));
    const tick = Math.ceil(maximum / (4 * step)) * step;
    const left = Math.max(40, context.measureText(format.format(tick * 4)).width + 14);
    const right = Math.max(left + 1, width - 18);
    const bottom = height - 28;
    const dayMs = 86400000;
    const firstDay = Date.parse(data[0].time.slice(0, 10) + 'T00:00:00Z');
    const lastDay = Date.parse(data.at(-1).time.slice(0, 10) + 'T00:00:00Z');
    const dayCount = Math.round((lastDay - firstDay) / dayMs) + 1;
    const offset = data[0].time.match(/([+-]\d{2}):?(\d{2})$/);
    const offsetMs = offset ? (Number(offset[1]) * 60 + (offset[1][0] === '-' ? -1 : 1) * Number(offset[2])) * 60000 : 28800000;
    const low = firstDay - offsetMs;
    const span = dayCount * dayMs;
    const x = row => left + (right - left) * (row.stamp - low) / span;
    const y = value => bottom - value / (tick * 4) * (bottom - 12);
    for (let i = 0; i <= 4; i++) {
      const line = y(i * tick);
      context.strokeStyle = '#304459';
      context.beginPath();
      context.moveTo(left, line);
      context.lineTo(right, line);
      context.stroke();
      context.fillText(format.format(i * tick), 0, line + 4);
    }
    const labelWidth = context.measureText('2026-12-07').width + 14;
    const stride = Math.max(1, Math.ceil(dayCount / Math.max(1, Math.floor((right - left) / labelWidth))));
    for (let i = 0; i < dayCount; i += stride) {
      const day = new Date(firstDay + i * dayMs).toISOString().slice(0, 10);
      const edge = left + (right - left) * i / dayCount;
      const middle = left + (right - left) * (i + .5) / dayCount;
      const textWidth = context.measureText(day).width;
      context.strokeStyle = '#304459';
      context.beginPath();
      context.moveTo(edge, bottom);
      context.lineTo(edge, bottom + 5);
      context.stroke();
      context.fillText(day, Math.max(left, Math.min(right - textWidth, middle - textWidth / 2)), height - 7);
    }
    for (const [key, label, color] of series) {
      const line = data.filter(row => Number.isFinite(row[key]))
        .map(row => ({x: x(row), y: y(row[key]), row, label, value: row[key]}));
      context.strokeStyle = color;
      context.lineWidth = 1.7;
      context.beginPath();
      line.forEach((point, index) => {
        if (index) context.lineTo(point.x, point.y);
        else context.moveTo(point.x, point.y);
      });
      context.stroke();
      context.fillStyle = color;
      for (const point of line) {
        context.beginPath();
        context.arc(point.x, point.y, 2.6, 0, Math.PI * 2);
        context.fill();
        points.push(point);
      }
    }
    points.sort((a, b) => a.x - b.x);
  }

  function show(index) {
    selected = index;
    const point = points[index];
    if (!point) {
      tip.hidden = true;
      return;
    }
    const values = modes[metric.value].filter(([key]) => Number.isFinite(point.row[key]))
      .map(([key, label]) => label + ' ' + format.format(point.row[key]));
    tip.textContent = point.row.time + '\n' + values.join(' · ');
    tip.hidden = false;
    tip.style.left = Math.max(0, Math.min(canvas.clientWidth - tip.offsetWidth, point.x + 10)) + 'px';
    tip.style.top = Math.max(0, point.y - tip.offsetHeight - 6) + 'px';
  }
  function locate(event) {
    const box = canvas.getBoundingClientRect();
    const x = event.clientX - box.left;
    const y = event.clientY - box.top;
    let nearest = -1;
    let distance = 14 * 14;
    points.forEach((point, index) => {
      const squared = (x - point.x) ** 2 + (y - point.y) ** 2;
      if (squared <= distance) {
        distance = squared;
        nearest = index;
      }
    });
    show(nearest);
  }
  canvas.addEventListener('pointermove', locate);
  canvas.addEventListener('pointerdown', locate);
  canvas.addEventListener('pointerleave', () => show(-1));
  canvas.addEventListener('blur', () => show(-1));
  canvas.addEventListener('keydown', event => {
    if (!points.length || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    show(selected < 0 ? 0 : Math.max(0, Math.min(points.length - 1, selected + (event.key === 'ArrowRight' ? 1 : -1))));
  });
  metric.addEventListener('change', draw);
  new ResizeObserver(draw).observe(canvas);
  draw();
})();
