(() => {
  const source = document.getElementById("chart-data");
  if (!source || !window.Chart || !window.chartTheme) return;

  const { token, alpha, format, tooltip, ringPoints, mount } = window.chartTheme;
  const { views, default: initial } = JSON.parse(source.textContent);
  const FORMATS = { // tick: axis digits, if fewer than in the tooltip
    kwh: { scale: 1, digits: 0 },
    pct: { scale: 100, digits: 0 },
    ratio: { scale: 1, digits: 1 },
    temp: { scale: 1, digits: 1, tick: 0 },
    irr: { scale: 1, digits: 1, tick: 0 },
  };
  const DENSE = 40; // hide points above this many labels, they would overlap
  const REFERENCE = { borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, pointHoverRadius: 0 }; // reference series
  const AXIS_WIDTH = 56; // fixed y axis width of a chart and its context chart, so both plot areas line up
  const canvases = document.querySelectorAll("canvas[data-chart]");
  const toggles = document.querySelectorAll("[data-resolution]");
  let view = initial; // "month" | "day"

  // Formatting for one plot ({kind, unit, digits?}); values are scaled before formatting.
  // digits overrides the decimals of the kind, but not those of the axis
  const formatter = ({ kind, unit, digits: own }) => {
    const { scale, digits, tick = digits } = FORMATS[kind];
    const fmt = (v) => format(v, own ?? digits);
    return { scale, tick, text: (name, v) => `${name}: ${fmt(v)} ${unit}`.trim() };
  };

  const render = mount(() => {
    const fill = Number(token("--chart-fill-opacity"));
    const { labels, charts } = views[view];
    const pointRadius = labels.length > DENSE ? 0 : 3;
    const points = ringPoints();
    const sum = (items) => items.reduce((total, item) => total + (item.parsed.y ?? 0), 0);

    // plot: a chart or its context ({kind, unit, series, digits?, stacked?, bar?}).
    // context: plot whose values are added to the tooltip; aligned: fixed y axis width; xTicks: show the x labels.
    const create = (canvas, plot, { context = null, aligned = false, xTicks = true } = {}) => {
      const { scale, tick, text } = formatter(plot);
      const extra = context && formatter(context);
      const signed = plot.kind === "temp"; // may go negative: no zero baseline, but a marked zero line
      return new Chart(canvas, {
        type: plot.bar ? "bar" : "line",
        data: {
          labels,
          datasets: plot.series.map((s) => {
            const color = token(`--series-${s.color}`);
            return {
              label: s.label,
              data: s.values.map((v) => (v === null ? null : v * scale)),
              backgroundColor: alpha(color, fill),
              borderColor: color,
              ...(plot.bar ? { borderWidth: Number(fill < 1) } : points), // outline translucent bars only
              pointRadius,
              pointHoverRadius: 4,
              spanGaps: false,
              ...(s.ref && REFERENCE),
            };
          }),
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: "index", intersect: false },
          plugins: {
            legend: { display: plot.series.length > 1, position: "top", align: "end" },
            tooltip: {
              ...tooltip(),
              callbacks: {
                label: (ctx) => (ctx.parsed.y === null ? null : text(ctx.dataset.label, ctx.parsed.y)),
                // Context values of the same day or month, e.g. the outdoor temperature next to the COP
                afterBody: (items) =>
                  context
                    ? context.series
                        .map((s) => [s.label, s.values[items[0].dataIndex]])
                        .filter(([, v]) => v !== null)
                        .map(([label, v]) => extra.text(label, v * extra.scale))
                    : [],
                footer: (items) => (plot.stacked ? text("Summe", sum(items)) : ""),
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              stacked: plot.stacked,
              ticks: { maxRotation: 0, autoSkipPadding: 16, ...(!xTicks && { color: "transparent" }) },
              // Hidden labels are still laid out (without height), so the side overhang matches the chart below
              ...(!xTicks && { afterFit: (axis) => { axis.height = 0; } }),
            },
            y: {
              stacked: plot.stacked,
              beginAtZero: !signed,
              suggestedMax: plot.kind === "pct" ? 100 : undefined,
              ticks: { precision: tick, callback: (v) => format(v, tick) },
              ...(signed && { grid: { color: (c) => (c.tick.value === 0 ? token("--chart-text") : token("--chart-grid")) } }),
              ...(aligned && { afterFit: (axis) => { axis.width = AXIS_WIDTH; } }),
            },
          },
        },
      });
    };

    return [...canvases].flatMap((canvas) => {
      const chart = charts[Number(canvas.dataset.chart)];
      const below = chart.context && document.querySelector(`canvas[data-chart-context="${canvas.dataset.chart}"]`);
      if (!below) return [create(canvas, chart)];
      // The context chart below carries the shared x labels
      return [
        create(canvas, chart, { context: chart.context, aligned: true, xTicks: false }),
        create(below, chart.context, { aligned: true }),
      ];
    });
  });

  // Resolution toggle: switch the view and redraw all charts
  toggles.forEach((button) =>
    button.addEventListener("click", () => {
      view = button.dataset.resolution;
      toggles.forEach((t) => t.setAttribute("aria-pressed", String(t === button)));
      render();
    })
  );
})();
