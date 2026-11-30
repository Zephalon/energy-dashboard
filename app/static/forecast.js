// Forecast charts over outdoor temperature: measured days as points, fitted curves as lines; extrapolated curve
// segments are dashed. Each canvas[data-forecast] names the id of its JSON data (see forecast._chart).
(() => {
  const canvases = document.querySelectorAll("canvas[data-forecast]");
  if (!canvases.length || !window.Chart || !window.chartTheme) return;

  const { token, alpha, format, tooltip, mount } = window.chartTheme;
  const configs = [...canvases].map((canvas) => [canvas, JSON.parse(document.getElementById(canvas.dataset.forecast).textContent)]);
  const DASH = [6, 4];
  const POINT_OPACITY = 0.45;
  const temp = (v) => `${format(v, 1)} °C`;

  const build = (canvas, { unit, yTitle, zero, xMin, xMax, series }) => {
    const datasets = series.flatMap((s) => {
      const color = token(`--series-${s.key}`);
      const extrapolated = (ctx) => s.curve[ctx.p0DataIndex].ext || s.curve[ctx.p1DataIndex].ext;
      return [
        {
          type: "line",
          label: `${s.label} Kennlinie`,
          data: s.curve,
          borderColor: color,
          backgroundColor: color,
          pointRadius: 0,
          pointHitRadius: 6,
          segment: { borderDash: (ctx) => (extrapolated(ctx) ? DASH : undefined) },
          order: 0,
        },
        {
          type: "scatter",
          label: `${s.label} gemessen`,
          data: s.points,
          backgroundColor: alpha(color, POINT_OPACITY),
          borderColor: alpha(color, POINT_OPACITY),
          pointRadius: 3,
          order: 1,
        },
      ];
    });

    return new Chart(canvas, {
      data: { datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "nearest", axis: "xy", intersect: false }, // the point under the cursor, not just the closest temperature
        plugins: {
          legend: { position: "top", align: "end" },
          tooltip: {
            ...tooltip(),
            callbacks: {
              title: (items) => items[0].raw.day ?? temp(items[0].parsed.x),
              label: (ctx) => {
                const value = `${ctx.dataset.label}: ${format(ctx.parsed.y, 1)} ${unit}`.trim();
                return ctx.raw.day ? `${value} bei ${temp(ctx.parsed.x)}` : value;
              },
            },
          },
        },
        scales: {
          x: {
            type: "linear",
            reverse: true, // warm left, cold right
            min: xMin,
            max: xMax,
            ticks: { stepSize: 5, callback: (v) => format(v) },
            title: { display: true, text: "Tagesmitteltemperatur °C" },
          },
          y: {
            beginAtZero: zero,
            ticks: { callback: (v) => format(v, Number.isInteger(v) ? 0 : 1) },
            title: { display: true, text: yTitle },
          },
        },
      },
    });
  };

  mount(() => configs.map(([canvas, data]) => build(canvas, data)));
})();
