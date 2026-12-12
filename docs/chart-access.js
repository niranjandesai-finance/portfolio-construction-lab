// Make the same data points available without a pointer. Chart options,
// series, formatting and the normal pointer tooltip stay with each model.
(() => {
  const readout = document.createElement('span');
  readout.setAttribute('role', 'status');
  readout.style.cssText = 'position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)';
  document.body.append(readout);
  const prepare = () => {
    document.querySelectorAll('canvas:not([tabindex])').forEach(canvas => {
      const chart = window.Chart?.getChart?.(canvas);
      if (!chart?.options.plugins.tooltip?.enabled || !canvas.offsetWidth) return;
      canvas.tabIndex = 0;
      canvas.setAttribute('aria-description', 'Use left and right arrows to read values. Use up and down arrows to change series.');
      canvas.title = 'Arrow keys explore data points and series';
    });
  };
  prepare();
  new MutationObserver(prepare).observe(document.querySelector('main') || document.body,
    { subtree: true, childList: true, attributes: true, attributeFilter: ['hidden', 'class'] });
  document.addEventListener('keydown', event => {
    if (!(event.target instanceof HTMLCanvasElement) || event.altKey || event.metaKey || event.ctrlKey) return;
    const chart = window.Chart?.getChart?.(event.target);
    if (!chart?.tooltip || !['ArrowRight','ArrowLeft','ArrowUp','ArrowDown','Escape'].includes(event.key)) return;
    event.preventDefault();
    if (event.key === 'Escape') {
      chart.tooltip.setActiveElements([], {x: 0, y: 0});
      chart.update('none');
      return;
    }
    const series = chart.getSortedVisibleDatasetMetas().filter(meta => meta.data.length);
    if (!series.length) return;
    const current = chart.tooltip.getActiveElements()[0];
    const row = Math.max(0, series.findIndex(meta => meta.index === current?.datasetIndex));
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    const meta = series[(row + step + series.length) % series.length];
    const delta = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    let index = current ? Math.min(meta.data.length - 1, current.index + delta) : 0;
    while (meta.data[index]?.skip) index += delta || 1;
    const point = meta.data[index];
    if (!point) return;
    chart.tooltip.setActiveElements([{datasetIndex: meta.index, index}], point.getCenterPoint());
    chart.update('none');
    readout.textContent = [...(chart.tooltip.title || []), ...(chart.tooltip.body || []).flatMap(item => item.lines)].join(', ');
  });
  document.addEventListener('focusout', event => {
    if (!(event.target instanceof HTMLCanvasElement)) return;
    const chart = window.Chart?.getChart?.(event.target);
    if (chart?.tooltip) {
      chart.tooltip.setActiveElements([], {x:0, y:0});
      chart.update('none');
    }
  });
})();
