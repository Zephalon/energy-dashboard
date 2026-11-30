// Shared Chart.js theming. Colors come from CSS tokens in theme.css, so the look is defined in one place.
window.chartTheme = (() => {
  const token = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const alpha = (hex, opacity) => (opacity >= 1 ? hex : hex + Math.round(opacity * 255).toString(16).padStart(2, "0"));
  // German number format with a typographic minus sign
  const format = (v, digits = 0) =>
    v.toLocaleString("de-DE", { minimumFractionDigits: digits, maximumFractionDigits: digits }).replace("-", "−");

  const tooltip = () => {
    const text = token("--chart-tooltip-text");
    return {
      backgroundColor: token("--chart-tooltip-bg"),
      borderColor: token("--chart-tooltip-border"),
      borderWidth: 1,
      cornerRadius: 0,
      titleColor: text,
      bodyColor: text,
      footerColor: text,
    };
  };

  // Hollow ring markers for line charts
  const ringPoints = () => ({ pointBackgroundColor: token("--chart-point-bg"), pointBorderWidth: 1.5 });

  // Calls build() (returns chart instances) once the web font is loaded.
  // Returns render() so page scripts can redraw on their own state changes.
  const mount = (build) => {
    let instances = [];
    const render = () => {
      instances.forEach((c) => c.destroy());
      const { defaults } = Chart;
      defaults.font.family = getComputedStyle(document.body).fontFamily;
      defaults.font.size = 13;
      defaults.color = token("--chart-text");
      defaults.borderColor = token("--chart-grid");
      defaults.scale.border.dash = [1, 3]; // dotted grid lines
      defaults.elements.line.borderWidth = 2;
      defaults.datasets.bar.maxBarThickness = 28;
      Object.assign(defaults.plugins.legend.labels, { boxWidth: 10, boxHeight: 10 });
      instances = build();
    };

    document.fonts.load(`1em ${getComputedStyle(document.body).fontFamily}`).finally(render);
    return render;
  };

  return { token, alpha, format, tooltip, ringPoints, mount };
})();
