const source = document.getElementById("chart-data");
if (source) {
  const data = JSON.parse(source.textContent);
  function context(id) {
    const canvas = document.getElementById(id);
    const width = canvas.clientWidth || 500;
    const height = Number(canvas.getAttribute("height"));
    canvas.width = width * devicePixelRatio;
    canvas.height = height * devicePixelRatio;
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(devicePixelRatio, devicePixelRatio);
    ctx.font = "12px Segoe UI, sans-serif";
    return { ctx, width, height };
  }
  function line(id, values, maximum, unit) {
    const { ctx, width, height } = context(id);
    const left = 58, right = width - 18, top = 20, bottom = height - 33;
    ctx.fillStyle = "#697f8a";
    ctx.strokeStyle = "#e3eaed";
    for (let step = 0; step < 5; step++) {
      const y = top + (bottom - top) * step / 4;
      ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
      const value = maximum * (1 - step / 4);
      ctx.fillText(unit === "Б" ? Math.round(value).toLocaleString("ru-RU") : value.toFixed(0), 2, y + 4);
    }
    if (!values.length) {
      ctx.fillText("Нет сохранённых измерений", left + 10, (top + bottom) / 2);
      return;
    }
    const points = values.map((value, i) => [
      left + (right - left) * i / Math.max(values.length - 1, 1),
      bottom - (bottom - top) * value / (maximum || 1)
    ]);
    ctx.strokeStyle = "#137d70"; ctx.lineWidth = 2.5;
    ctx.beginPath();
    points.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
    ctx.stroke();
    ctx.fillStyle = "#137d70";
    points.forEach(([x, y]) => { ctx.beginPath(); ctx.arc(x, y, 3.5, 0, 7); ctx.fill(); });
    ctx.fillStyle = "#697f8a";
    ctx.fillText(new Date(data.history[0].at).toLocaleDateString("ru-RU"), left, height - 8);
    if (values.length > 1) ctx.fillText(new Date(data.history.at(-1).at).toLocaleDateString("ru-RU"), Math.max(left, right - 70), height - 8);
  }
  const { ctx, width } = context("category-chart");
  const max = Math.max(...data.categories.map(item => item[1]), 1);
  data.categories.slice(0, 5).forEach(([name, value], i) => {
    const y = 16 + i * 38;
    ctx.fillStyle = "#47616e";
    ctx.fillText(name.slice(0, 34), 0, y);
    ctx.fillStyle = "#e9eff1"; ctx.fillRect(0, y + 7, width - 15, 11);
    ctx.fillStyle = "#2c927f"; ctx.fillRect(0, y + 7, (width - 15) * value / max, 11);
  });
  line("history-chart", data.history.map(row => row.index ?? 0), 100, "");
  const volume = data.history.map(row => row.bytes);
  line("volume-chart", volume, Math.max(...volume, 1), "Б");
}
