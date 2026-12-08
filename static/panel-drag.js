(() => {
  const main = document.querySelector('main');
  if (!main) return;
  let drag;
  let suppressClick = false;
  main.addEventListener('pointerdown', event => {
    suppressClick = false;
    if (event.pointerType !== 'mouse' || event.button !== 0 ||
        event.target.closest('button,input,select,textarea,label,summary,[contenteditable],canvas')) return;
    let panel = event.target;
    while (panel && panel !== main) {
      if (panel.scrollWidth > panel.clientWidth + 2 && /auto|scroll/.test(getComputedStyle(panel).overflowX)) break;
      panel = panel.parentElement;
    }
    if (!panel || panel === main) return;
    drag = {panel, id:event.pointerId, x:event.clientX, y:event.clientY, start:panel.scrollLeft, active:false};
  });
  main.addEventListener('dragstart', event => {
    if (drag) event.preventDefault();
  });
  document.addEventListener('pointermove', event => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.active) {
      if (Math.abs(dy) > 8 && Math.abs(dy) >= Math.abs(dx)) { drag = null; return; }
      if (Math.abs(dx) < 7) return;
      drag.active = true;
      drag.panel.setPointerCapture(event.pointerId);
      drag.panel.classList.add('radar-panel-dragging');
    }
    event.preventDefault();
    drag.panel.scrollLeft = drag.start - dx;
  }, {passive:false});
  function finish(event) {
    if (!drag || event.pointerId !== drag.id) return;
    suppressClick = drag.active;
    drag.panel.classList.remove('radar-panel-dragging');
    drag = null;
  }
  document.addEventListener('pointerup', finish);
  document.addEventListener('pointercancel', finish);
  main.addEventListener('click', event => {
    if (!suppressClick || event.detail === 0) return;
    suppressClick = false;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
})();
