// Shows a bar's numbers under the chart on hover or keyboard focus.
document.querySelectorAll('.chart').forEach((chart) => {
  const tip = chart.querySelector('.chart-tip');
  const original = tip ? tip.textContent : '';
  chart.querySelectorAll('[data-tip]').forEach((bar) => {
    const show = () => { if (tip) tip.textContent = bar.dataset.tip; };
    const hide = () => { if (tip) tip.textContent = original; };
    bar.addEventListener('mouseenter', show);
    bar.addEventListener('focus', show);
    bar.addEventListener('mouseleave', hide);
    bar.addEventListener('blur', hide);
  });
});
