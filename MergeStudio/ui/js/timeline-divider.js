(function () {
  const divider = document.getElementById('timeline-divider');
  if (!divider) return;
  const app = document.getElementById('app');
  const timeline = document.getElementById('timeline');
  const video = timeline.querySelector('.track--video');
  const ruler = timeline.querySelector('.timeline-ruler');
  const gap = 20;
  const fixedRows = ['title-bar', 'playback-bar', 'edit-bar'].map(id => document.getElementById(id));
  const tracks = [...timeline.querySelectorAll('.track')];
  const key = 'ms-timeline-height';
  let preferred = Number(localStorage.getItem(key)) || 0;
  let drag = null;

  function rowHeight(row) {
    if (!row.offsetHeight) return 0;
    const style = getComputedStyle(row);
    return row.getBoundingClientRect().height + (parseFloat(style.marginTop) || 0) + (parseFloat(style.marginBottom) || 0);
  }
  function layout() {
    const available = app.clientHeight - fixedRows.reduce((sum, row) => sum + rowHeight(row), 0);
    const max = Math.max(0, Math.floor(available - Math.min(120, available / 2)));
    const above = ruler.offsetHeight + (parseFloat(getComputedStyle(timeline).borderTopWidth) || 0);
    const main = video.offsetHeight;
    // 滑块的 auto 上边距是填充空间，不是轨道的最低高度。
    const below = tracks.filter(row => row !== video).reduce((sum, row) => sum + (
      row.classList.contains('track--scrollbar') ? row.offsetHeight : rowHeight(row)
    ), 0);
    const min = Math.min(Math.ceil(above + gap + main + below), max);
    return { min, max, above, main, below };
  }
  function apply() {
    if (!timeline.offsetHeight) return;
    const { min, max, above, main, below } = layout();
    const defaultHeight = parseFloat(getComputedStyle(timeline).getPropertyValue('--timeline-default-height'));
    const height = Math.max(min, Math.min(max, preferred || defaultHeight));
    const room = height - above - main - below;
    const centered = (height - main) / 2 - above;
    timeline.style.setProperty('--timeline-height', height + 'px');
    timeline.style.setProperty('--video-track-gap', Math.max(gap, Math.min(room, centered)) + 'px');
    const state = window.App?.state;
    if (state) window.Timeline?.updatePlayhead(state.currentFrame, state.totalFrames);
    divider.setAttribute('aria-valuemin', String(min));
    divider.setAttribute('aria-valuemax', String(max));
    divider.setAttribute('aria-valuenow', String(height));
  }
  function save() {
    if (preferred) localStorage.setItem(key, String(preferred));
    else localStorage.removeItem(key);
  }
  divider.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !timeline.offsetHeight || drag) return;
    const { min, max } = layout();
    drag = { id: event.pointerId, y: event.clientY, height: timeline.offsetHeight, min, max };
    divider.setPointerCapture(event.pointerId);
    divider.classList.add('is-dragging');
    event.preventDefault();
  });
  divider.addEventListener('pointermove', event => {
    if (drag?.id !== event.pointerId) return;
    const want = drag.height + drag.y - event.clientY;
    preferred = Math.max(drag.min, Math.min(drag.max, want));
    apply();
  });
  divider.addEventListener('lostpointercapture', event => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    divider.classList.remove('is-dragging');
    save();
  });
  divider.addEventListener('keydown', event => {
    if (!timeline.offsetHeight || !['ArrowUp', 'ArrowDown', 'Home'].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    preferred = event.key === 'Home' ? 0 : Math.max(1, timeline.offsetHeight + (event.key === 'ArrowUp' ? 12 : -12));
    apply();
    save();
  });
  divider.addEventListener('dblclick', () => { preferred = 0; apply(); save(); });
  if (window.ResizeObserver) {
    // 只观察独立尺寸，拖动写入的高度和间距不参与下次计算。
    let pending = false;
    const observer = new ResizeObserver(() => {
      if (pending) return;
      pending = true;
      requestAnimationFrame(() => { pending = false; apply(); });
    });
    for (const row of [app, ...fixedRows, ruler, ...tracks]) observer.observe(row);
  }
  apply();
})();
