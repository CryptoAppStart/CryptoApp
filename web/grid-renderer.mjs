// Sequence axis: x is a brick or column number. Source times are used only in the tooltip.
export function createGridRenderer(canvas, tooltip, labels) {
  const ctx = canvas.getContext("2d");
  let model, end = 0, slots = 72, pointer, drag, pinned = false, frame = 0, geometry;
  const color = (name) => getComputedStyle(canvas).getPropertyValue(name).trim();
  const width = () => canvas.clientWidth;
  const height = () => canvas.clientHeight;

  function draw() {
    frame = 0;
    if (!model || !width() || !height()) return;
    const w = width(), h = height(), scale = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * scale) || canvas.height !== Math.round(h * scale)) {
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
    }
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const { items, math, settings, type, value, format } = model;
    const labelWidth = Math.min(114, Math.max(76, format(value).length * 7 + 20));
    const right = w - labelWidth, bottom = h - 27, top = 15;
    const stride = (right - 10) / slots;
    const leftIndex = end - slots;
    const x = (index) => 10 + (index - leftIndex + 0.5) * stride;
    const subset = items.slice(Math.max(0, Math.floor(leftIndex)), Math.ceil(end));
    const levels = subset.flatMap((item) => [item.from, item.to]);
    const marketFloor = value > 0 ? math.crossed(value, 1) : null;
    if (!pinned && marketFloor != null) levels.push(marketFloor, marketFloor + 1);
    const low = Math.min(...levels, ...(levels.length ? [] : [-1])) - 1;
    const high = Math.max(...levels, ...(levels.length ? [] : [1])) + 1;
    const step = (bottom - top) / (high - low);
    const y = (level) => bottom - (level - low) * step;
    const positions = new Map();
    geometry = { x, y, right, bottom, leftIndex, stride, positions };
    const line = (x0, y0, x1, y1) => {
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
    };
    ctx.font = "11px system-ui";
    ctx.textBaseline = "middle";
    const gridStep = Math.max(1, Math.ceil(34 / Math.max(step, Number.EPSILON)));
    for (let level = Math.ceil(low / gridStep) * gridStep; level <= high; level += gridStep) {
      ctx.strokeStyle = color("--grid");
      line(10, y(level), right, y(level));
      ctx.fillStyle = color("--muted");
      const price = math.price(level);
      if (price >= 0) ctx.fillText(format(price), right + 6, y(level));
    }
    ctx.save();
    ctx.beginPath(); ctx.rect(10, 0, right - 10, bottom); ctx.clip();
    subset.forEach((item, offset) => {
      const index = Math.max(0, Math.floor(leftIndex)) + offset;
      const px = x(index);
      positions.set(index, item);
      if (!item.historical && items[index - 1]?.historical) {
        ctx.strokeStyle = color("--muted");
        ctx.setLineDash([3, 4]);
        line(px - stride / 2, top, px - stride / 2, bottom);
        ctx.setLineDash([]);
      }
      const ink = item.direction > 0 ? settings.up : settings.down;
      ctx.globalAlpha = item.provisional ? 0.38 : 1;
      ctx.strokeStyle = ctx.fillStyle = ink;
      ctx.lineWidth = 1;
      const span = Math.max(1, Math.min(32, stride * 0.78));
      if (type === "renko") {
        const py = Math.min(y(item.from), y(item.to));
        const blockHeight = Math.max(1, step);
        const hollow = (item.direction > 0 ? settings.upStyle : settings.downStyle) === "hollow";
        const left = px - span / 2;
        if (!hollow) ctx.fillRect(left, py, span, blockHeight);
        // A hollow brick needs an outline to remain visible.
        if (hollow || settings.border) ctx.strokeRect(left, py, span, blockHeight);
        if (item.provisional) {
          ctx.setLineDash([3, 2]); ctx.strokeRect(left, py, span, blockHeight); ctx.setLineDash([]);
        }
      } else {
        const radius = Math.max(0.4, Math.min(span * 0.42, step * 0.43, 13));
        if (step < 1) line(px, y(item.from), px, y(item.to));
        else for (let level = item.from; ; level += item.direction) {
          const py = y(level);
          if (item.direction > 0) {
            line(px - radius, py - radius, px + radius, py + radius);
            line(px - radius, py + radius, px + radius, py - radius);
          } else {
            ctx.beginPath(); ctx.arc(px, py, radius, 0, Math.PI * 2); ctx.stroke();
          }
          if (level === item.to) break;
        }
      }
    });
    ctx.restore();
    ctx.globalAlpha = 1;
    if (marketFloor != null) {
      const a = math.price(marketFloor), b = math.price(marketFloor + 1);
      const fraction = b === a ? 0 : settings.mode === "percent" ? Math.log(value / a) / Math.log(b / a) : (value - a) / (b - a);
      const py = y(marketFloor + fraction);
      if (py >= top && py <= bottom) {
        ctx.strokeStyle = "#4374cf";
        ctx.setLineDash([5, 4]); line(10, py, right, py); ctx.setLineDash([]);
        ctx.fillStyle = "#4374cf";
        ctx.fillText(format(value), right + 6, py);
      }
    }
    ctx.fillStyle = color("--muted");
    ctx.fillText(labels, 11, h - 12);
    if (!items.length) ctx.fillText("Waiting for a confirmed move across the grid", 20, h / 2);
    if (pointer && pointer.x >= 10 && pointer.x < right && pointer.y < bottom) {
      ctx.setLineDash([3, 4]);
      ctx.strokeStyle = color("--muted");
      line(pointer.x, top, pointer.x, bottom); line(10, pointer.y, right, pointer.y);
      ctx.setLineDash([]);
      const index = Math.floor(leftIndex + (pointer.x - 10) / stride);
      const item = positions.get(index);
      tooltip.hidden = !item;
      if (item) {
        tooltip.textContent = model.describe(item);
        tooltip.style.left = Math.max(8, Math.min(pointer.x + 10, w - tooltip.offsetWidth - 8)) + "px";
        tooltip.style.top = Math.max(2, pointer.y - 45) + "px";
      }
    } else tooltip.hidden = true;
  }

  const render = () => { if (!frame) frame = requestAnimationFrame(draw); };
  const clamp = (value) => Math.min(model.items.length, Math.max(Math.min(slots, model.items.length), value));
  function fit() {
    slots = Math.max(8, Math.min(130, model?.items.length || 72));
    end = model?.items.length ?? 0;
    pinned = false;
    render();
  }
  function pan(change) {
    if (!model) return;
    pinned = true;
    end = clamp(end + change);
    render();
  }
  canvas.addEventListener("wheel", (event) => {
    if (!model || !geometry) return;
    event.preventDefault();
    if (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
      pan((event.deltaX || event.deltaY) / 25);
      return;
    }
    const fraction = Math.max(0, Math.min(1, (event.offsetX - 10) / (geometry.right - 10)));
    const previous = slots;
    slots = Math.max(5, Math.min(300, Math.round(slots * (event.deltaY > 0 ? 1.15 : 0.87))));
    pinned = true;
    end = clamp(end + (1 - fraction) * (slots - previous));
    render();
  }, { passive: false });
  canvas.addEventListener("pointerdown", (event) => {
    if (!geometry) return;
    canvas.setPointerCapture(event.pointerId);
    drag = { x: event.clientX, end };
  });
  canvas.addEventListener("pointermove", (event) => {
    if (drag && model && geometry) {
      pinned = true;
      end = clamp(drag.end + (drag.x - event.clientX) / geometry.stride);
    }
    pointer = { x: event.offsetX, y: event.offsetY };
    render();
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) canvas.addEventListener(type, () => { drag = null; });
  canvas.addEventListener("pointerleave", () => { pointer = null; render(); });
  canvas.addEventListener("dblclick", fit);
  canvas.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft") pan(-5);
    else if (event.key === "ArrowRight") pan(5);
    else if (event.key === "Home") fit();
    else return;
    event.preventDefault();
  });
  new ResizeObserver(render).observe(canvas);
  return {
    update(next, reset) {
      const previous = model;
      model = next;
      if (!previous || reset || (!previous.items.length && next.items.length)) fit();
      else if (!pinned) end = model.items.length;
      else {
        const item = previous.items[Math.min(previous.items.length - 1, Math.max(0, Math.ceil(end) - 1))];
        const index = item ? model.items.findIndex((entry) => entry.id === item.id) : -1;
        end = clamp(index < 0 ? end : index + 1);
      }
      render();
    },
    fit,
  };
}
