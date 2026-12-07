import { DEFAULTS, PRESETS, isGridChart } from "./chart-transforms.mjs";

const titles = { candle: "Candlestick", renko: "Renko", line: "Line", heikin: "Heikin-Ashi", pnf: "Point & Figure" };

const $ = (id) => document.getElementById(id);

export function settingsDialog(type, settings, apply) {
  const dialog = $("chartDialog");
  const form = $("chartForm");
  const fields = $("chartFields");
  let draft = { ...settings };
  $("settingsTitle").textContent = titles[type] + " settings";

  function render() {
    fields.replaceChildren();
    function field(title, name, inputType, options) {
      const input = document.createElement(options ? "select" : "input");
      if (options) {
        for (const [value, text] of options) input.add(new Option(text, value));
      } else input.type = inputType;
      input.name = name;
      if (inputType === "checkbox") input.checked = !!draft[name];
      else input.value = draft[name];
      input.oninput = () => {
        draft[name] = inputType === "checkbox" ? input.checked : inputType === "number" ? input.valueAsNumber : input.value;
      };
      const label = document.createElement("label");
      label.append(title, input);
      fields.append(label);
      return input;
    }
    if (isGridChart(type)) {
      const mode = field("Sizing", "mode", "text", [["percent", "Percentage"], ["fixed", "Fixed price"]]);
      if (draft.mode === "percent") {
        const preset = field("Percentage preset", "preset", "text",
          [["", "Custom"], ...PRESETS.map((size) => [size, size < 1 ? size.toFixed(2) + "%" : size + "%"])]);
        preset.value = PRESETS.includes(draft.size) ? draft.size : "";
        preset.oninput = () => {
          if (preset.value) {
            draft.size = Number(preset.value);
            render();
          } else fields.querySelector('[name="size"]').focus();
        };
      }
      mode.oninput = () => { draft.mode = mode.value; render(); };
      const size = field(draft.mode === "percent" ? "Size (%)" : "Size (quote currency)", "size", "number");
      size.required = true;
      size.min = "0.000000000001";
      if (draft.mode === "percent") size.max = "100";
      size.step = "any";
      size.addEventListener("input", () => {
        const preset = fields.querySelector('[name="preset"]');
        if (preset) preset.value = PRESETS.includes(draft.size) ? draft.size : "";
      });
      field("Reversal", "reversal", "text", Array.from({ length: type === "renko" ? 2 : 5 },
        (_, i) => [i + 1, String(i + 1)]));
      if (type === "renko") {
        const styles = [["hollow", "Hollow"], ["filled", "Filled"]];
        field("Rising style", "upStyle", "text", styles);
        field("Falling style", "downStyle", "text", styles);
        field("Brick borders", "border", "checkbox");
        field("Provisional preview", "provisional", "checkbox");
      }
    }
    if (isGridChart(type) || type === "heikin") {
      field(type === "pnf" ? "X color" : "Rising color", "up", "color");
      field(type === "pnf" ? "O color" : "Falling color", "down", "color");
    }
    if (type === "line") {
      field("Line color", "color", "color");
      const width = field("Line thickness", "width", "number");
      width.min = "1"; width.max = "4"; width.step = "1"; width.required = true;
      field("Point markers", "markers", "checkbox");
      field("Source volume", "volume", "checkbox");
    }
    if (type === "candle") {
      const text = document.createElement("p");
      text.textContent = "Standard Delta Exchange OHLC candles and source volume.";
      fields.append(text);
    }
  }

  render();
  $("resetSettings").onclick = () => { draft = { ...DEFAULTS[type] }; render(); };
  $("cancelSettings").onclick = () => dialog.close();
  form.onsubmit = (event) => {
    event.preventDefault();
    if (isGridChart(type)) draft.reversal = Number(draft.reversal);
    apply(draft);
    dialog.close();
  };
  dialog.showModal();
}
