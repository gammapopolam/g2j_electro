(() => {
  const app = window.G2App;
  if (!app) return;

  const VAG_COLORS = {
    sw: { ru: "Чёрный", hex: "#1f2937" },
    ro: { ru: "Красный", hex: "#dc2626" },
    br: { ru: "Коричневый", hex: "#8b4513" },
    ge: { ru: "Жёлтый", hex: "#eab308" },
    bl: { ru: "Синий", hex: "#2563eb" },
    gn: { ru: "Зелёный", hex: "#16a34a" },
    ws: { ru: "Белый", hex: "#f1f5f9" },
    gr: { ru: "Серый", hex: "#6b7280" },
    li: { ru: "Фиолетовый", hex: "#7c3aed" }
  };

  const SVG_NS = "http://www.w3.org/2000/svg";
  const SNAP_THRESHOLD = 8;

  const $ = (id) => document.getElementById(id);
  const ui = {
    serverStatus: $("serverStatus"),
    devHint: $("devHint"),
    devSelectionActions: $("devSelectionActions"),
    reviewProgress: $("reviewProgress"),
    btnVerifyPage: $("btnVerifyPage"),
    btnToolView: $("btnToolView"),
    btnToolBox: $("btnToolBox"),
    btnToolWire: $("btnToolWire"),
    btnDevLabels: $("btnDevLabels"),
    btnExportHitboxes: $("btnExportHitboxes"),
    btnEditSelectedItem: $("btnEditSelectedItem"),
    wireEditLayer: $("wireEditLayer"),
    drawPreview: $("drawPreview"),

    boxModal: $("boxModal"),
    boxModalTitle: $("boxModalTitle"),
    editCode: $("editCode"),
    editType: $("editType"),
    editTitle: $("editTitle"),
    btnResetTitle: $("btnResetTitle"),
    editNote: $("editNote"),
    editSaveToDictWrap: $("editSaveToDictWrap"),
    editSaveToDict: $("editSaveToDict"),
    editSaveToDictLabel: $("editSaveToDictLabel"),
    editPreview: $("editPreview"),
    btnDeleteBox: $("btnDeleteBox"),
    datalist: $("legendCodeSuggestions"),

    wireModal: $("wireModal"),
    wireModalTitle: $("wireModalTitle"),
    wireEndpointsLabel: $("wireEndpointsLabel"),
    wireFromPinLabel: $("wireFromPinLabel"),
    wireFromPin: $("wireFromPin"),
    wireToPinLabel: $("wireToPinLabel"),
    wireToPin: $("wireToPin"),
    wireColor1: $("wireColor1"),
    wireColor2: $("wireColor2"),
    btnDeleteWire: $("btnDeleteWire")
  };

  let serverOnline = false;
  let selectedEditBoxId = null;
  let selectedWireId = null;
  let wireSourceItem = null;
  let snapGuides = [];
  let dragOp = null; // { kind: 'draw'|'move'|'resize'|'wire-vertex', ... }

  let modalBoxItem = null;
  let modalNewRect = null;
  let lastAutoTitle = "";

  let modalWireObj = null;
  let modalWirePair = null;

  async function checkServer() {
    try {
      const r = await fetch("/api/status", { cache: "no-store" });
      if (r.ok) {
        const j = await r.json();
        if (j && j.ok) {
          serverOnline = true;
          ui.serverStatus.textContent = "dev_server: подключён (автосохранение)";
          ui.serverStatus.className = "server-pill online";
          return;
        }
      }
    } catch {}
    serverOnline = false;
    ui.serverStatus.textContent = "без dev_server (запустите start_dev.bat)";
    ui.serverStatus.className = "server-pill offline";
  }

  async function saveHitboxesToDisk(pdfPage) {
    const items = app.getPageItems(pdfPage);
    if (!serverOnline) {
      app.toast("Правка применена в памяти (для записи в файлы запустите start_dev.bat)");
      return;
    }
    try {
      const r = await fetch(`/api/hitboxes/${pdfPage}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ width: app.state.imgW, height: app.state.imgH, items })
      });
      if (r.ok) app.toast(`Сохранено в hitboxes.json (стр. ${pdfPage}: ${items.length} шт.)`, 1500);
      else app.toast("Ошибка сохранения hitboxes.json");
    } catch {
      app.toast("Не удалось связаться с dev_server.py");
    }
  }

  async function saveWiresToDisk(pdfPage, customMsg = null) {
    const wires = app.getPageWires(pdfPage);
    if (!serverOnline) {
      app.toast("Связь применена в памяти (запустите start_dev.bat для сохранения)");
      return;
    }
    try {
      const r = await fetch(`/api/wires/${pdfPage}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ wires })
      });
      if (r.ok) app.toast(customMsg || `Сохранено в wires.json (${wires.length} связей)`, 1600);
      else app.toast("Ошибка сохранения wires.json");
    } catch {
      app.toast("Не удалось связаться с dev_server.py");
    }
  }

  async function saveLegendToDisk(section, code, name) {
    if (!serverOnline) {
      app.toast("Словарь обновлён в памяти (запустите start_dev.bat для сохранения)");
      return false;
    }
    try {
      const r = await fetch("/api/legend", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ section, code, name })
      });
      if (r.ok) {
        app.toast(`Обновлён общий словарь: ${code}`, 1700);
        return true;
      }
      app.toast("Ошибка сохранения legend_dict.json");
    } catch {
      app.toast("Не удалось связаться с dev_server.py");
    }
    return false;
  }

  async function toggleVerifyPage() {
    const pid = app.state.pageId;
    if (!pid) return;
    const next = !app.isPageVerified(pid);
    app.setReview(pid, { verified: next, note: "", updated_at: new Date().toISOString() });
    updateReviewUI();
    app.renderSidebar();

    if (serverOnline) {
      try {
        await fetch(`/api/review/${pid}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ verified: next, note: "" })
        });
        app.toast(next ? "Лист отмечен как проверенный" : "Отметка проверки снята", 1400);
      } catch {
        app.toast("Ошибка сохранения review_status.json");
      }
    }
  }

  function updateReviewUI() {
    const total = app.TOC.length;
    const done = app.TOC.filter((p) => app.isPageVerified(p.pdf_page)).length;
    ui.reviewProgress.textContent = `Проверено: ${done} / ${total}`;
    const ver = app.isPageVerified(app.state.pageId);
    ui.btnVerifyPage.textContent = ver ? "Проверен" : "Не проверен";
    ui.btnVerifyPage.classList.toggle("active", ver);
  }

  function formatEndpoint(code, pin) {
    return pin ? `${code}/${pin}` : code;
  }

  function formatWireSummary(w) {
    const a = formatEndpoint(w.from_code, w.from_pin);
    const b = formatEndpoint(w.to_code, w.to_pin);
    return `${a} ↔ ${b} (${w.color_ru || w.color})`;
  }

  function updateSelectionActions() {
    if (!ui.devSelectionActions) return;
    if (app.state.devTool === "wire" && selectedWireId) {
      const w = app.getPageWires(app.state.pageId).find((x) => x.id === selectedWireId);
      if (w) {
        ui.devSelectionActions.hidden = false;
        ui.devSelectionActions.innerHTML = `
          <span class="dev-action-label" title="${app.esc(formatWireSummary(w))}">${app.esc(formatWireSummary(w))}</span>
          <button type="button" class="btn btn-sm" id="actWireProps" title="Цвет и контакты (Enter)">Цвет / конт.</button>
          <button type="button" class="btn btn-sm" id="actWireOrtho" title="Выпрямить сегменты под 90°">90&deg;</button>
          <button type="button" class="btn btn-sm btn-danger" id="actWireDel" title="Удалить провод (Del)">Удалить</button>
          <button type="button" class="btn btn-sm" id="actWireDone" title="Снять выделение (Esc)">Готово</button>
        `;
        $("actWireProps").addEventListener("click", () => openWireModal(w));
        $("actWireOrtho").addEventListener("click", () => orthogonalizeWire(w));
        $("actWireDel").addEventListener("click", () => deleteWireById(w.id));
        $("actWireDone").addEventListener("click", () => selectWire(null));
        return;
      }
    }

    if (app.state.devTool === "box" && selectedEditBoxId) {
      const it = app.getPageItems(app.state.pageId).find((x) => x.id === selectedEditBoxId);
      if (it) {
        ui.devSelectionActions.hidden = false;
        ui.devSelectionActions.innerHTML = `
          <span class="dev-action-label">Элемент: ${app.esc(it.code)}</span>
          <button type="button" class="btn btn-sm" id="actBoxProps" title="Изменить подпись и назначение (Enter)">&#9998; Подпись / назначение</button>
          <button type="button" class="btn btn-sm btn-danger" id="actBoxDel" title="Удалить хитбокс (Del)">Удалить</button>
        `;
        $("actBoxProps").addEventListener("click", () => openBoxModal(it));
        $("actBoxDel").addEventListener("click", () => deleteBoxById(it.id));
        return;
      }
    }

    ui.devSelectionActions.hidden = true;
    ui.devSelectionActions.innerHTML = "";
  }

  function setTool(tool) {
    app.state.devTool = tool;
    wireSourceItem = null;
    if (tool !== "box") selectedEditBoxId = null;
    if (tool !== "wire") selectedWireId = null;

    ui.btnToolView.classList.toggle("active", tool === "view");
    ui.btnToolBox.classList.toggle("active", tool === "box");
    ui.btnToolWire.classList.toggle("active", tool === "wire");
    app.els.viewport.classList.toggle("draw-cursor", tool === "box");

    if (tool === "view") {
      ui.devHint.textContent = "Просмотр. Клавиши: 1 — просмотр, 2 — хитбоксы, 3 — провода, V — проверен. Подпись элемента можно править через ✎ справа.";
    } else if (tool === "box") {
      ui.devHint.textContent = "ЛКМ на пустом — новая рамка · Тянуть рамку/углы — двигать/ресайз · Двойной клик или Enter — подпись и назначение · Del — удалить.";
    } else if (tool === "wire") {
      app.setWireMode("all");
      ui.devHint.textContent = "Старт → финиш по рамкам — новый провод · Клик по проводу — тянуть вершины и «+» на середине · Двойной клик/ПКМ по вершине — удалить · Enter — цвет и контакты.";
    }
    updateSelectionActions();
    app.renderHitboxes();
    app.renderWires();
    app.renderWiresPanel();
  }

  function populateDatalist() {
    const opts = [];
    for (const [k, v] of Object.entries(app.LEGEND.components || {})) {
      opts.push(`<option value="${app.esc(k)}">${app.esc(v.name)}</option>`);
    }
    for (const [k, v] of Object.entries(app.LEGEND.fuses_ce2 || {})) {
      opts.push(`<option value="${app.esc(k)}">Предохр. CE2: ${app.esc(v.name)}</option>`);
    }
    for (const [k, v] of Object.entries(app.LEGEND.grounds || {})) {
      opts.push(`<option value="${app.esc(k)}">Масса (${app.esc(k)}): ${app.esc(v)}</option>`);
    }
    ui.datalist.innerHTML = opts.join("");
  }

  // ---------- Legend target helper & Box Modal ----------

  function getLegendTarget(type, code, x) {
    const clean = (code || "").trim();
    if (!clean || type === "track_ref") return null;
    const pg = app.getPageMeta(app.state.pageId);
    const gen = app.getEffectiveGen(pg, x || 0);

    if (type === "component") {
      return { section: "components", key: clean, label: `словарь элементов («${clean}»)` };
    }
    if (type === "ground") {
      return { section: "grounds", key: clean, label: `словарь точек массы («${clean}»)` };
    }
    if (type === "plus_node") {
      return { section: "plus_nodes", key: clean, label: `словарь плюсовых узлов («${clean}»)` };
    }
    if (type === "terminal") {
      return { section: "terminals", key: clean, label: `словарь клемм («${clean}»)` };
    }
    if (type === "fuse") {
      const sec = gen === "CE2" ? "fuses_ce2" : "fuses_ce1";
      return { section: sec, key: clean, label: `предохранители ${gen} («${clean}»)` };
    }
    if (type === "fusebox_pin") {
      let conn = clean;
      if (clean.includes("/")) {
        conn = clean.split("/", 2)[0];
      } else {
        const m = clean.match(/^([A-Z]+)(\d+.*)$/);
        if (m) conn = m[1];
      }
      const sec = gen === "CE2" ? "fusebox_connectors_ce2" : "fusebox_connectors_ce1";
      return { section: sec, key: conn, label: `разъём БРП ${conn} (${gen})` };
    }
    return null;
  }

  function updateLegendInMemory(section, code, name) {
    if (!app.LEGEND[section] || typeof app.LEGEND[section] !== "object") {
      app.LEGEND[section] = {};
    }
    const tbl = app.LEGEND[section];
    if (section === "components") {
      const prev = tbl[code];
      tbl[code] = Object.assign({ category: "other" }, typeof prev === "object" && prev ? prev : {}, { name });
    } else if (section === "fuses_ce1" || section === "fuses_ce2") {
      const prev = tbl[code];
      tbl[code] = Object.assign({ amps: "", color: "" }, typeof prev === "object" && prev ? prev : {}, { name });
    } else {
      tbl[code] = name;
    }
  }

  function openBoxModal(item, newRect = null) {
    modalBoxItem = item;
    modalNewRect = newRect;
    const pg = app.getPageMeta(app.state.pageId);
    const x = item ? item.x : (newRect ? newRect.x : 0);

    ui.boxModalTitle.textContent = item ? `Редактировать элемент (${item.code})` : "Новый элемент схемы";
    ui.editCode.value = item ? item.code : "";
    ui.editType.value = item ? item.type : "component";

    const resolved = item ? app.resolveItem({ code: item.code, type: item.type, x }, pg) : null;
    lastAutoTitle = resolved ? resolved.dictTitle : "";
    ui.editTitle.value = item && item.title ? item.title : lastAutoTitle;
    ui.editNote.value = item && item.note ? item.note : "";
    ui.editSaveToDict.checked = false;
    ui.btnDeleteBox.hidden = !item;

    updateBoxPreview(false);
    ui.boxModal.hidden = false;
    setTimeout(() => {
      ui.editCode.focus();
      ui.editCode.select();
    }, 20);
  }

  function closeBoxModal() {
    ui.boxModal.hidden = true;
    ui.drawPreview.hidden = true;
    modalBoxItem = null;
    modalNewRect = null;
  }

  function updateBoxPreview(syncTitleFromDict = false) {
    const code = ui.editCode.value.trim();
    const type = ui.editType.value;
    const pg = app.getPageMeta(app.state.pageId);
    const x = modalBoxItem ? modalBoxItem.x : (modalNewRect ? modalNewRect.x : 0);

    const target = getLegendTarget(type, code, x);
    if (target) {
      ui.editSaveToDictWrap.hidden = false;
      ui.editSaveToDictLabel.textContent = `Также обновить в общем словаре для всех схем (${target.label})`;
    } else {
      ui.editSaveToDictWrap.hidden = true;
      ui.editSaveToDict.checked = false;
    }

    if (!code) {
      lastAutoTitle = "";
      ui.btnResetTitle.hidden = true;
      ui.editPreview.textContent = "Введите обозначение элемента (T1c, J59, F18, T28/16, S18, H1/4, 119...)";
      return;
    }

    const dictInfo = app.resolveItem({ code, type, x }, pg);
    const newDictTitle = dictInfo.dictTitle || "";
    if (syncTitleFromDict) {
      const curTitle = ui.editTitle.value.trim();
      if (!curTitle || curTitle === lastAutoTitle) {
        ui.editTitle.value = newDictTitle;
      }
    }
    lastAutoTitle = newDictTitle;

    const customTitle = ui.editTitle.value.trim();
    const customNote = ui.editNote.value.trim();
    ui.btnResetTitle.hidden = !customTitle || customTitle === newDictTitle;

    const previewItem = {
      code,
      type,
      x,
      title: customTitle && customTitle !== newDictTitle ? customTitle : "",
      note: customNote
    };
    const info = app.resolveItem(previewItem, pg);
    ui.editPreview.innerHTML = `<b>${app.esc(info.displayCode)}</b> — ${app.esc(info.title)}${info.extra ? "<br><span style='color:var(--text-muted)'>" + app.esc(info.extra) + "</span>" : ""}`;
  }

  async function saveBoxModal() {
    const code = ui.editCode.value.trim();
    const type = ui.editType.value;
    const titleVal = ui.editTitle.value.trim();
    const noteVal = ui.editNote.value.trim();
    const saveToDict = ui.editSaveToDict.checked;
    if (!code) {
      ui.editCode.focus();
      return;
    }

    const pg = app.getPageMeta(app.state.pageId);
    const x = modalBoxItem ? modalBoxItem.x : (modalNewRect ? modalNewRect.x : 0);
    const legendTarget = getLegendTarget(type, code, x);

    if (saveToDict && legendTarget && titleVal) {
      updateLegendInMemory(legendTarget.section, legendTarget.key, titleVal);
      populateDatalist();
      await saveLegendToDisk(legendTarget.section, legendTarget.key, titleVal);
    }

    const currentDictTitle = app.resolveItem({ code, type, x }, pg).dictTitle || "";
    const items = app.getPageItems(app.state.pageId).slice();
    let wiresChanged = false;
    let editedId = null;

    if (modalBoxItem) {
      const target = items.find((it) => it.id === modalBoxItem.id);
      if (target) {
        editedId = target.id;
        const codeOrTypeChanged = target.code !== code || target.type !== type;
        target.code = code;
        target.raw = code;
        target.type = type;

        if (!saveToDict && titleVal && titleVal !== currentDictTitle) {
          target.title = titleVal;
        } else {
          delete target.title;
        }
        if (noteVal) target.note = noteVal;
        else delete target.note;

        if (codeOrTypeChanged) {
          const wires = app.getPageWires(app.state.pageId).slice();
          for (const w of wires) {
            if (w.from_id === target.id) {
              w.from_code = code;
              w.from_type = type;
              wiresChanged = true;
            }
            if (w.to_id === target.id) {
              w.to_code = code;
              w.to_type = type;
              wiresChanged = true;
            }
          }
          if (wiresChanged) app.setPageWires(app.state.pageId, wires);
        }
      }
    } else if (modalNewRect) {
      const id = `m_${app.state.pageId}_${Date.now()}`;
      editedId = id;
      const newItem = {
        id,
        code,
        raw: code,
        type,
        x: Math.round(modalNewRect.x),
        y: Math.round(modalNewRect.y),
        w: Math.round(modalNewRect.w),
        h: Math.round(modalNewRect.h),
        confidence: 1.0
      };
      if (!saveToDict && titleVal && titleVal !== currentDictTitle) newItem.title = titleVal;
      if (noteVal) newItem.note = noteVal;
      items.push(newItem);
      selectedEditBoxId = id;
    }

    app.setPageItems(app.state.pageId, items);
    if (app.state.selectedItemId && editedId === app.state.selectedItemId) {
      app.state.lockedKey = `${type}:${code}`;
    }
    app.buildCrossPageIndex();
    closeBoxModal();
    app.updatePageSubtitle(app.state.pageId);
    app.renderHitboxes();
    app.renderWires();
    app.renderWiresPanel();
    app.renderPageLegend();
    app.renderSidebar();
    app.renderHarnessTab();
    if ($("dictList") && $("dictList").innerHTML) app.renderDictTab();
    updateSelectionActions();

    await saveHitboxesToDisk(app.state.pageId);
    if (wiresChanged) await saveWiresToDisk(app.state.pageId);
  }

  function deleteBoxById(id) {
    const items = app.getPageItems(app.state.pageId).filter((x) => x.id !== id);
    app.setPageItems(app.state.pageId, items);
    const prevWires = app.getPageWires(app.state.pageId);
    const wires = prevWires.filter((w) => w.from_id !== id && w.to_id !== id);
    const wiresRemoved = wires.length !== prevWires.length;
    if (wiresRemoved) app.setPageWires(app.state.pageId, wires);

    if (selectedEditBoxId === id) selectedEditBoxId = null;
    if (selectedWireId && !wires.some((w) => w.id === selectedWireId)) selectedWireId = null;
    if (app.state.selectedItemId === id) app.selectItem(null);

    app.buildCrossPageIndex();
    closeBoxModal();
    app.updatePageSubtitle(app.state.pageId);
    app.renderHitboxes();
    app.renderWires();
    app.renderWiresPanel();
    app.renderPageLegend();
    app.renderSidebar();
    updateSelectionActions();
    saveHitboxesToDisk(app.state.pageId);
    if (wiresRemoved) saveWiresToDisk(app.state.pageId);
  }

  // ---------- Wire Modal & Selection ----------

  function updateWireModalEndpointsPreview() {
    const fromCode = modalWireObj ? modalWireObj.from_code : (modalWirePair ? modalWirePair.a.code : "");
    const toCode = modalWireObj ? modalWireObj.to_code : (modalWirePair ? modalWirePair.b.code : "");
    const fp = ui.wireFromPin.value.trim();
    const tp = ui.wireToPin.value.trim();
    const fromTxt = formatEndpoint(fromCode, fp);
    const toTxt = formatEndpoint(toCode, tp);
    ui.wireEndpointsLabel.innerHTML = `<b>${app.esc(fromTxt)}</b> &harr; <b>${app.esc(toTxt)}</b>`;
  }

  function openWireModal(existingWire, pairIfNew = null) {
    modalWireObj = existingWire;
    modalWirePair = pairIfNew;
    if (existingWire) {
      ui.wireModalTitle.textContent = "Свойства провода";
      ui.wireFromPinLabel.textContent = `Контакт на ${existingWire.from_code}`;
      ui.wireToPinLabel.textContent = `Контакт на ${existingWire.to_code}`;
      ui.wireFromPin.value = existingWire.from_pin || "";
      ui.wireToPin.value = existingWire.to_pin || "";
      const parts = (existingWire.color || "sw").split("/");
      ui.wireColor1.value = VAG_COLORS[parts[0]] ? parts[0] : "sw";
      ui.wireColor2.value = (parts[1] && VAG_COLORS[parts[1]]) ? parts[1] : "";
      ui.btnDeleteWire.hidden = false;
    } else if (pairIfNew) {
      ui.wireModalTitle.textContent = "Новая связь проводом";
      ui.wireFromPinLabel.textContent = `Контакт на ${pairIfNew.a.code}`;
      ui.wireToPinLabel.textContent = `Контакт на ${pairIfNew.b.code}`;
      ui.wireFromPin.value = "";
      ui.wireToPin.value = "";
      ui.wireColor1.value = "ro";
      ui.wireColor2.value = "";
      ui.btnDeleteWire.hidden = true;
    }
    updateWireModalEndpointsPreview();
    ui.wireModal.hidden = false;
    setTimeout(() => ui.wireFromPin.focus(), 20);
  }

  function closeWireModal() {
    ui.wireModal.hidden = true;
    modalWireObj = null;
    modalWirePair = null;
    wireSourceItem = null;
    app.renderHitboxes();
  }

  function saveWireModal() {
    const c1 = ui.wireColor1.value;
    const c2 = ui.wireColor2.value;
    const colorCode = c2 && c2 !== c1 ? `${c1}/${c2}` : c1;
    const colorRu = c2 && c2 !== c1 ? `${VAG_COLORS[c1].ru}/${VAG_COLORS[c2].ru.toLowerCase()}` : VAG_COLORS[c1].ru;
    const colorHex = c2 && c2 !== c1 ? [VAG_COLORS[c1].hex, VAG_COLORS[c2].hex] : [VAG_COLORS[c1].hex];
    const fromPin = ui.wireFromPin.value.trim();
    const toPin = ui.wireToPin.value.trim();

    const wires = app.getPageWires(app.state.pageId).slice();
    let createdWireId = null;

    if (modalWireObj) {
      const target = wires.find((w) => w.id === modalWireObj.id);
      if (target) {
        target.color = colorCode;
        target.color_ru = colorRu;
        target.color_hex = colorHex;
        if (fromPin) target.from_pin = fromPin; else delete target.from_pin;
        if (toPin) target.to_pin = toPin; else delete target.to_pin;
        target.verified = true;
      }
    } else if (modalWirePair) {
      const { a, b } = modalWirePair;
      const ax = Math.round(a.x + a.w / 2), ay = Math.round(a.y + a.h / 2);
      const bx = Math.round(b.x + b.w / 2), by = Math.round(b.y + b.h / 2);
      const midY = Math.round((ay + by) / 2);
      const pts = (Math.abs(ax - bx) < 18 || Math.abs(ay - by) < 18)
        ? [[ax, ay], [bx, by]]
        : [[ax, ay], [ax, midY], [bx, midY], [bx, by]];
      createdWireId = `wm_${app.state.pageId}_${Date.now()}`;
      const wireObj = {
        id: createdWireId,
        from_id: a.id,
        from_code: a.code,
        from_type: a.type,
        to_id: b.id,
        to_code: b.code,
        to_type: b.type,
        color: colorCode,
        color_ru: colorRu,
        color_hex: colorHex,
        points: pts,
        verified: true
      };
      if (fromPin) wireObj.from_pin = fromPin;
      if (toPin) wireObj.to_pin = toPin;
      wires.push(wireObj);
    }

    app.setPageWires(app.state.pageId, wires);
    closeWireModal();
    if (createdWireId) selectedWireId = createdWireId;
    app.updatePageSubtitle(app.state.pageId);
    app.renderWires();
    app.renderWiresPanel();
    app.renderHarnessTab();
    updateSelectionActions();
    saveWiresToDisk(
      app.state.pageId,
      createdWireId ? "Провод создан — тяните вершины или «+» на линии, чтобы уложить по схеме" : null
    );
  }

  function deleteWireById(wireId) {
    const wires = app.getPageWires(app.state.pageId).filter((w) => w.id !== wireId);
    app.setPageWires(app.state.pageId, wires);
    if (selectedWireId === wireId) selectedWireId = null;
    closeWireModal();
    app.updatePageSubtitle(app.state.pageId);
    app.renderWires();
    app.renderWiresPanel();
    app.renderHarnessTab();
    updateSelectionActions();
    saveWiresToDisk(app.state.pageId, "Провод удалён");
  }

  function deleteWireModal() {
    if (!modalWireObj) return;
    deleteWireById(modalWireObj.id);
  }

  function selectWire(wireId) {
    selectedWireId = wireId || null;
    if (selectedWireId) wireSourceItem = null;
    updateSelectionActions();
    app.renderHitboxes();
    app.renderWires();
    app.renderWiresPanel();
  }

  function ensureWirePoints(w) {
    if (Array.isArray(w.points) && w.points.length >= 2) return w.points;
    const items = app.getPageItems(app.state.pageId);
    const a = items.find((x) => x.id === w.from_id);
    const b = items.find((x) => x.id === w.to_id);
    const p1 = a ? [Math.round(a.x + a.w / 2), Math.round(a.y + a.h / 2)] : [100, 100];
    const p2 = b ? [Math.round(b.x + b.w / 2), Math.round(b.y + b.h / 2)] : [200, 200];
    w.points = [p1, p2];
    return w.points;
  }

  function simplifyCollinearPoints(pts) {
    if (pts.length <= 2) return pts;
    const cleaned = [pts[0]];
    for (let i = 1; i < pts.length; i++) {
      const prev = cleaned[cleaned.length - 1];
      if (Math.hypot(pts[i][0] - prev[0], pts[i][1] - prev[1]) >= 2) {
        cleaned.push(pts[i]);
      }
    }
    if (cleaned.length <= 2) return cleaned;
    const out = [cleaned[0]];
    for (let i = 1; i < cleaned.length - 1; i++) {
      const a = out[out.length - 1];
      const b = cleaned[i];
      const c = cleaned[i + 1];
      const sameX = a[0] === b[0] && b[0] === c[0];
      const sameY = a[1] === b[1] && b[1] === c[1];
      if (!sameX && !sameY) out.push(b);
    }
    out.push(cleaned[cleaned.length - 1]);
    return out;
  }

  function orthogonalizeWire(w) {
    const pts = ensureWirePoints(w);
    if (pts.length < 2) return;
    const out = [[Math.round(pts[0][0]), Math.round(pts[0][1])]];
    for (let i = 1; i < pts.length; i++) {
      const prev = out[out.length - 1];
      const cur = [Math.round(pts[i][0]), Math.round(pts[i][1])];
      const dx = Math.abs(cur[0] - prev[0]);
      const dy = Math.abs(cur[1] - prev[1]);
      if (dx < 2 && dy < 2) continue;

      if (i < pts.length - 1) {
        if (dx <= dy) out.push([prev[0], cur[1]]);
        else out.push([cur[0], prev[1]]);
      } else {
        if (dx >= 3 && dy >= 3) {
          const prevSegHoriz = out.length >= 2 && out[out.length - 2][1] === prev[1];
          const corner = prevSegHoriz ? [prev[0], cur[1]] : [cur[0], prev[1]];
          out.push(corner);
        }
        out.push(cur);
      }
    }
    w.points = simplifyCollinearPoints(out);
    w.verified = true;
    app.renderWires();
    saveWiresToDisk(app.state.pageId, "Линия выпрямлена под 90°");
  }

  // ---------- Interactive Wire Edit Overlay (#wireEditLayer) ----------

  function renderWireEditOverlay() {
    if (!ui.wireEditLayer) return;
    ui.wireEditLayer.setAttribute("viewBox", `0 0 ${app.state.imgW} ${app.state.imgH}`);

    if (app.state.devTool !== "wire" || !selectedWireId) {
      ui.wireEditLayer.innerHTML = "";
      return;
    }

    const w = app.getPageWires(app.state.pageId).find((x) => x.id === selectedWireId);
    if (!w) {
      ui.wireEditLayer.innerHTML = "";
      return;
    }

    const pts = ensureWirePoints(w);
    const frag = document.createDocumentFragment();

    // Snap guide lines during vertex drag
    for (const g of snapGuides) {
      const gl = document.createElementNS(SVG_NS, "line");
      gl.setAttribute("x1", String(g.x1));
      gl.setAttribute("y1", String(g.y1));
      gl.setAttribute("x2", String(g.x2));
      gl.setAttribute("y2", String(g.y2));
      gl.setAttribute("class", "wire-snap-guide");
      frag.appendChild(gl);
    }

    // Selected wire outline
    const outline = document.createElementNS(SVG_NS, "polyline");
    outline.setAttribute("points", pts.map((p) => `${p[0]},${p[1]}`).join(" "));
    outline.setAttribute("class", "wire-selected-outline");
    outline.setAttribute("stroke-width", "2.5");
    frag.appendChild(outline);

    // Per-segment double-click target (insert vertex at exact click point) + midpoint '+' handles
    for (let i = 0; i < pts.length - 1; i++) {
      const p1 = pts[i];
      const p2 = pts[i + 1];

      const seg = document.createElementNS(SVG_NS, "line");
      seg.setAttribute("x1", String(p1[0]));
      seg.setAttribute("y1", String(p1[1]));
      seg.setAttribute("x2", String(p2[0]));
      seg.setAttribute("y2", String(p2[1]));
      seg.setAttribute("class", "wire-selected-seg");
      seg.setAttribute("stroke-width", "14");
      seg.addEventListener("mousedown", (e) => {
        if (e.button === 0) e.stopPropagation();
      });
      seg.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        e.preventDefault();
        const pt = app.clientToImageCoords(e.clientX, e.clientY);
        const nx = Math.max(0, Math.min(app.state.imgW, Math.round(pt.x)));
        const ny = Math.max(0, Math.min(app.state.imgH, Math.round(pt.y)));
        pts.splice(i + 1, 0, [nx, ny]);
        w.verified = true;
        app.renderWires();
        saveWiresToDisk(app.state.pageId, "Добавлена вершина");
      });
      frag.appendChild(seg);

      const segLen = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
      if (segLen >= 22) {
        const mx = (p1[0] + p2[0]) / 2;
        const my = (p1[1] + p2[1]) / 2;

        const mid = document.createElementNS(SVG_NS, "circle");
        mid.setAttribute("cx", String(mx));
        mid.setAttribute("cy", String(my));
        mid.setAttribute("r", "7");
        mid.setAttribute("class", "wire-midpoint");
        const midTitle = document.createElementNS(SVG_NS, "title");
        midTitle.textContent = "Потяните «+», чтобы добавить и сразу перетащить вершину";
        mid.appendChild(midTitle);

        mid.addEventListener("mousedown", (e) => {
          if (e.button !== 0) return;
          e.stopPropagation();
          e.preventDefault();
          const newPt = [Math.round(mx), Math.round(my)];
          pts.splice(i + 1, 0, newPt);
          dragOp = {
            kind: "wire-vertex",
            wire: w,
            index: i + 1,
            moved: true,
            inserted: true
          };
          app.renderWires();
        });
        frag.appendChild(mid);

        const plus = document.createElementNS(SVG_NS, "text");
        plus.setAttribute("x", String(mx));
        plus.setAttribute("y", String(my));
        plus.setAttribute("class", "wire-midpoint-plus");
        plus.textContent = "+";
        frag.appendChild(plus);
      }
    }

    // Draggable vertices
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      const isEnd = i === 0 || i === pts.length - 1;
      const v = document.createElementNS(SVG_NS, "circle");
      v.setAttribute("cx", String(p[0]));
      v.setAttribute("cy", String(p[1]));
      v.setAttribute("r", isEnd ? "8" : "7");
      v.setAttribute("class", `wire-vertex${isEnd ? " endpoint" : ""}`);

      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = isEnd
        ? "Конец провода — перетащите на нужный контакт (Alt — без привязки к 90°)"
        : "Вершина — перетащите (Alt — без привязки к 90°) · Двойной клик или ПКМ — удалить";
      v.appendChild(title);

      v.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
      });
      v.addEventListener("mousedown", (e) => {
        e.stopPropagation();
        e.preventDefault();
        if (e.button === 2) {
          if (!isEnd && pts.length > 2) {
            pts.splice(i, 1);
            w.verified = true;
            app.renderWires();
            saveWiresToDisk(app.state.pageId, "Вершина удалена");
          }
          return;
        }
        if (e.button !== 0) return;
        dragOp = {
          kind: "wire-vertex",
          wire: w,
          index: i,
          startImg: app.clientToImageCoords(e.clientX, e.clientY),
          moved: false,
          inserted: false
        };
      });
      v.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        e.preventDefault();
        if (!isEnd && pts.length > 2) {
          pts.splice(i, 1);
          w.verified = true;
          app.renderWires();
          saveWiresToDisk(app.state.pageId, "Вершина удалена");
        }
      });
      frag.appendChild(v);
    }

    ui.wireEditLayer.innerHTML = "";
    ui.wireEditLayer.appendChild(frag);
  }

  function exportHitboxesJson() {
    const blob = new Blob([JSON.stringify(app.HITBOXES, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "hitboxes.json";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  // ---------- Register hooks into G2App ----------

  app.registerDevHooks({
    canEditItems: true,
    onPageLoaded() {
      selectedEditBoxId = null;
      selectedWireId = null;
      wireSourceItem = null;
      snapGuides = [];
      updateReviewUI();
      updateSelectionActions();
      renderWireEditOverlay();
    },
    getSelectedWireId() {
      return app.state.devTool === "wire" ? selectedWireId : null;
    },
    onWiresRendered() {
      renderWireEditOverlay();
    },
    onWiresPanelRendered(selItem) {
      if (ui.btnEditSelectedItem) {
        ui.btnEditSelectedItem.hidden = !selItem;
      }
    },
    onElemEditClick(item) {
      openBoxModal(item);
    },
    getExtraBoxClass(it) {
      if (app.state.devTool === "box" && it.id === selectedEditBoxId) return "selected-edit";
      if (app.state.devTool === "wire" && wireSourceItem && it.id === wireSourceItem.id) return "wire-source";
      return "";
    },
    decorateBox(div, it) {
      if (app.state.devTool === "box") {
        div.addEventListener("dblclick", (e) => {
          e.stopPropagation();
          openBoxModal(it);
        });
        div.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || e.target.classList.contains("resize-handle")) return;
          e.stopPropagation();
          selectedEditBoxId = it.id;
          updateSelectionActions();
          dragOp = {
            kind: "move",
            item: it,
            moved: false,
            startImg: app.clientToImageCoords(e.clientX, e.clientY),
            orig: { x: it.x, y: it.y, w: it.w, h: it.h }
          };
        });
        if (it.id === selectedEditBoxId) {
          for (const dir of ["nw", "ne", "sw", "se"]) {
            const h = document.createElement("div");
            h.className = `resize-handle rh-${dir}`;
            h.addEventListener("mousedown", (e) => {
              e.stopPropagation();
              dragOp = {
                kind: "resize",
                handle: dir,
                item: it,
                moved: false,
                startImg: app.clientToImageCoords(e.clientX, e.clientY),
                orig: { x: it.x, y: it.y, w: it.w, h: it.h }
              };
            });
            div.appendChild(h);
          }
        }
      } else if (app.state.devTool === "wire") {
        div.addEventListener("mousedown", (e) => {
          if (e.button === 0) e.stopPropagation();
        });
      }
    },
    onBoxClick(it) {
      if (app.state.devTool === "box") {
        selectedEditBoxId = it.id;
        updateSelectionActions();
        app.renderHitboxes();
        return true;
      }
      if (app.state.devTool === "wire") {
        if (!wireSourceItem) {
          selectedWireId = null;
          wireSourceItem = it;
          updateSelectionActions();
          app.toast(`Старт: ${it.code} — кликните конечный узел (Esc — отмена)`, 2200);
          app.renderHitboxes();
          app.renderWires();
        } else if (wireSourceItem.id === it.id) {
          wireSourceItem = null;
          app.renderHitboxes();
        } else {
          openWireModal(null, { a: wireSourceItem, b: it });
        }
        return true;
      }
      return false;
    },
    onWireClick(w) {
      if (app.state.devTool === "wire") {
        selectWire(w.id);
        return true;
      }
      return false;
    },
    onWireDblClick(w) {
      if (app.state.devTool === "wire") {
        selectWire(w.id);
        openWireModal(w);
        return true;
      }
      return false;
    },
    onWireRowClick(wireId) {
      if (app.state.devTool === "wire") {
        const w = app.getPageWires(app.state.pageId).find((x) => x.id === wireId);
        if (w) {
          selectWire(w.id);
          return true;
        }
      }
      return false;
    },
    onWireRowDblClick(wireId) {
      if (app.state.devTool === "wire") {
        const w = app.getPageWires(app.state.pageId).find((x) => x.id === wireId);
        if (w) {
          selectWire(w.id);
          openWireModal(w);
          return true;
        }
      }
      return false;
    },
    onViewportMouseDown(e) {
      if (app.state.devTool === "box" && e.button === 0 && !e.target.closest(".hitbox")) {
        selectedEditBoxId = null;
        updateSelectionActions();
        const pt = app.clientToImageCoords(e.clientX, e.clientY);
        dragOp = { kind: "draw", startImg: pt, curImg: pt };
        ui.drawPreview.hidden = false;
        ui.drawPreview.style.left = pt.x + "px";
        ui.drawPreview.style.top = pt.y + "px";
        ui.drawPreview.style.width = "0px";
        ui.drawPreview.style.height = "0px";
        return true;
      }
      return false;
    },
    onViewportEmptyClick() {
      if (app.state.devTool === "wire" && (selectedWireId || wireSourceItem)) {
        selectedWireId = null;
        wireSourceItem = null;
        updateSelectionActions();
        app.renderHitboxes();
        app.renderWires();
        app.renderWiresPanel();
      }
    },
    onWindowMouseMove(e) {
      if (!dragOp) return;
      const cur = app.clientToImageCoords(e.clientX, e.clientY);

      if (dragOp.kind === "wire-vertex") {
        if (!dragOp.moved && !dragOp.inserted && dragOp.startImg) {
          if (Math.hypot(cur.x - dragOp.startImg.x, cur.y - dragOp.startImg.y) < 3) return;
        }
        const pts = dragOp.wire.points;
        const idx = dragOp.index;
        let nx = Math.max(0, Math.min(app.state.imgW, Math.round(cur.x)));
        let ny = Math.max(0, Math.min(app.state.imgH, Math.round(cur.y)));
        snapGuides = [];

        if (!e.altKey) {
          const prev = idx > 0 ? pts[idx - 1] : null;
          const next = idx < pts.length - 1 ? pts[idx + 1] : null;

          if (prev && Math.abs(nx - prev[0]) <= SNAP_THRESHOLD) {
            nx = prev[0];
            snapGuides.push({ x1: nx, y1: prev[1], x2: nx, y2: ny });
          } else if (next && Math.abs(nx - next[0]) <= SNAP_THRESHOLD) {
            nx = next[0];
            snapGuides.push({ x1: nx, y1: next[1], x2: nx, y2: ny });
          }

          if (prev && Math.abs(ny - prev[1]) <= SNAP_THRESHOLD) {
            ny = prev[1];
            snapGuides.push({ x1: prev[0], y1: ny, x2: nx, y2: ny });
          } else if (next && Math.abs(ny - next[1]) <= SNAP_THRESHOLD) {
            ny = next[1];
            snapGuides.push({ x1: next[0], y1: ny, x2: nx, y2: ny });
          }
        }

        if (pts[idx][0] !== nx || pts[idx][1] !== ny) {
          pts[idx] = [nx, ny];
          dragOp.moved = true;
          app.renderWires();
        }
        return;
      }

      const dx = cur.x - dragOp.startImg.x;
      const dy = cur.y - dragOp.startImg.y;

      if (dragOp.kind === "draw") {
        dragOp.curImg = cur;
        ui.drawPreview.style.left = Math.min(dragOp.startImg.x, cur.x) + "px";
        ui.drawPreview.style.top = Math.min(dragOp.startImg.y, cur.y) + "px";
        ui.drawPreview.style.width = Math.abs(dx) + "px";
        ui.drawPreview.style.height = Math.abs(dy) + "px";
      } else if (dragOp.kind === "move") {
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) dragOp.moved = true;
        if (!dragOp.moved) return;
        dragOp.item.x = Math.max(0, Math.round(dragOp.orig.x + dx));
        dragOp.item.y = Math.max(0, Math.round(dragOp.orig.y + dy));
        const el = app.els.hitboxLayer.querySelector(`.hitbox[data-id="${dragOp.item.id}"]`);
        if (el) { el.style.left = dragOp.item.x + "px"; el.style.top = dragOp.item.y + "px"; }
      } else if (dragOp.kind === "resize") {
        dragOp.moved = true;
        const o = dragOp.orig;
        let x = o.x, y = o.y, w = o.w, h = o.h;
        if (dragOp.handle.includes("e")) w = Math.max(12, Math.round(o.w + dx));
        if (dragOp.handle.includes("s")) h = Math.max(12, Math.round(o.h + dy));
        if (dragOp.handle.includes("w")) {
          const nx = Math.min(o.x + o.w - 12, Math.round(o.x + dx));
          w = o.x + o.w - nx; x = nx;
        }
        if (dragOp.handle.includes("n")) {
          const ny = Math.min(o.y + o.h - 12, Math.round(o.y + dy));
          h = o.y + o.h - ny; y = ny;
        }
        dragOp.item.x = x; dragOp.item.y = y; dragOp.item.w = w; dragOp.item.h = h;
        const el = app.els.hitboxLayer.querySelector(`.hitbox[data-id="${dragOp.item.id}"]`);
        if (el) {
          el.style.left = x + "px"; el.style.top = y + "px";
          el.style.width = w + "px"; el.style.height = h + "px";
        }
      }
    },
    onWindowMouseUp() {
      if (!dragOp) return;
      const op = dragOp;
      dragOp = null;
      snapGuides = [];

      if (op.kind === "wire-vertex") {
        if (op.moved || op.inserted) {
          op.wire.verified = true;
          app.renderWires();
          saveWiresToDisk(app.state.pageId, "Траектория провода сохранена");
        }
        return;
      }

      if (op.kind === "draw") {
        const rect = {
          x: Math.min(op.startImg.x, op.curImg.x),
          y: Math.min(op.startImg.y, op.curImg.y),
          w: Math.abs(op.curImg.x - op.startImg.x),
          h: Math.abs(op.curImg.y - op.startImg.y)
        };
        if (rect.w >= 10 && rect.h >= 10) openBoxModal(null, rect);
        else { ui.drawPreview.hidden = true; app.renderHitboxes(); }
      } else if ((op.kind === "move" || op.kind === "resize") && op.moved) {
        app.renderHitboxes();
        saveHitboxesToDisk(app.state.pageId);
      }
    },
    onKeyDown(e) {
      if (!ui.boxModal.hidden || !ui.wireModal.hidden) {
        if (e.key === "Escape") { closeBoxModal(); closeWireModal(); }
        return true;
      }
      if (e.key === "1") { setTool("view"); return true; }
      if (e.key === "2") { setTool("box"); return true; }
      if (e.key === "3") { setTool("wire"); return true; }
      if (e.key.toLowerCase() === "v") { toggleVerifyPage(); return true; }

      if (app.state.devTool === "box" && selectedEditBoxId) {
        if (e.key === "Delete" || e.key === "Backspace") {
          e.preventDefault();
          deleteBoxById(selectedEditBoxId);
          return true;
        }
        if (e.key === "Enter") {
          const it = app.getPageItems(app.state.pageId).find((x) => x.id === selectedEditBoxId);
          if (it) openBoxModal(it);
          return true;
        }
      }

      if (app.state.devTool === "wire" && selectedWireId) {
        if (e.key === "Delete" || e.key === "Backspace") {
          e.preventDefault();
          deleteWireById(selectedWireId);
          return true;
        }
        if (e.key === "Enter") {
          const w = app.getPageWires(app.state.pageId).find((x) => x.id === selectedWireId);
          if (w) openWireModal(w);
          return true;
        }
      }

      if (e.key === "Escape") {
        if (selectedEditBoxId || wireSourceItem || selectedWireId) {
          selectedEditBoxId = null;
          wireSourceItem = null;
          selectedWireId = null;
          updateSelectionActions();
          app.renderHitboxes();
          app.renderWires();
          app.renderWiresPanel();
          return true;
        }
      }
      return false;
    }
  });

  // ---------- Bind UI buttons & modal inputs ----------

  ui.btnToolView.addEventListener("click", () => setTool("view"));
  ui.btnToolBox.addEventListener("click", () => setTool("box"));
  ui.btnToolWire.addEventListener("click", () => setTool("wire"));
  ui.btnVerifyPage.addEventListener("click", toggleVerifyPage);
  ui.btnDevLabels.addEventListener("click", () => {
    app.state.devLabels = !app.state.devLabels;
    ui.btnDevLabels.classList.toggle("active", app.state.devLabels);
    app.renderHitboxes();
  });
  ui.btnExportHitboxes.addEventListener("click", exportHitboxesJson);

  if (ui.btnEditSelectedItem) {
    ui.btnEditSelectedItem.addEventListener("click", () => {
      const it = app.getPageItems(app.state.pageId).find((x) => x.id === app.state.selectedItemId);
      if (it) openBoxModal(it);
    });
  }

  ui.editCode.addEventListener("input", () => updateBoxPreview(true));
  ui.editType.addEventListener("change", () => updateBoxPreview(true));
  ui.editTitle.addEventListener("input", () => updateBoxPreview(false));
  ui.editNote.addEventListener("input", () => updateBoxPreview(false));
  ui.btnResetTitle.addEventListener("click", () => {
    ui.editTitle.value = lastAutoTitle;
    updateBoxPreview(false);
  });

  $("btnSaveBox").addEventListener("click", saveBoxModal);
  $("btnCancelBox").addEventListener("click", closeBoxModal);
  ui.btnDeleteBox.addEventListener("click", () => { if (modalBoxItem) deleteBoxById(modalBoxItem.id); });
  ui.editCode.addEventListener("keydown", (e) => { if (e.key === "Enter") saveBoxModal(); });
  ui.editNote.addEventListener("keydown", (e) => { if (e.key === "Enter") saveBoxModal(); });
  ui.editTitle.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      saveBoxModal();
    }
  });

  ui.wireFromPin.addEventListener("input", updateWireModalEndpointsPreview);
  ui.wireToPin.addEventListener("input", updateWireModalEndpointsPreview);
  ui.wireFromPin.addEventListener("keydown", (e) => { if (e.key === "Enter") saveWireModal(); });
  ui.wireToPin.addEventListener("keydown", (e) => { if (e.key === "Enter") saveWireModal(); });

  $("btnSaveWire").addEventListener("click", saveWireModal);
  $("btnCancelWire").addEventListener("click", closeWireModal);
  ui.btnDeleteWire.addEventListener("click", deleteWireModal);

  populateDatalist();
  updateReviewUI();
  updateSelectionActions();
  checkServer();
})();
