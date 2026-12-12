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

  const $ = (id) => document.getElementById(id);
  const ui = {
    serverStatus: $("serverStatus"),
    devHint: $("devHint"),
    reviewProgress: $("reviewProgress"),
    btnVerifyPage: $("btnVerifyPage"),
    btnToolView: $("btnToolView"),
    btnToolBox: $("btnToolBox"),
    btnToolWire: $("btnToolWire"),
    btnDevLabels: $("btnDevLabels"),
    btnExportHitboxes: $("btnExportHitboxes"),
    drawPreview: $("drawPreview"),
    boxModal: $("boxModal"),
    boxModalTitle: $("boxModalTitle"),
    editCode: $("editCode"),
    editType: $("editType"),
    editPreview: $("editPreview"),
    btnDeleteBox: $("btnDeleteBox"),
    datalist: $("legendCodeSuggestions"),
    wireModal: $("wireModal"),
    wireModalTitle: $("wireModalTitle"),
    wireEndpointsLabel: $("wireEndpointsLabel"),
    wireColor1: $("wireColor1"),
    wireColor2: $("wireColor2"),
    btnDeleteWire: $("btnDeleteWire")
  };

  let serverOnline = false;
  let selectedEditBoxId = null;
  let wireSourceItem = null;
  let dragOp = null; // { kind: 'draw'|'move'|'resize', handle?, item?, startImg, orig }
  let modalBoxItem = null;
  let modalNewRect = null;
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

  async function saveWiresToDisk(pdfPage) {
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
      if (r.ok) app.toast(`Сохранено в wires.json (${wires.length} связей)`, 1500);
      else app.toast("Ошибка сохранения wires.json");
    } catch {
      app.toast("Не удалось связаться с dev_server.py");
    }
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

  function setTool(tool) {
    app.state.devTool = tool;
    wireSourceItem = null;
    if (tool !== "box") selectedEditBoxId = null;

    ui.btnToolView.classList.toggle("active", tool === "view");
    ui.btnToolBox.classList.toggle("active", tool === "box");
    ui.btnToolWire.classList.toggle("active", tool === "wire");
    app.els.viewport.classList.toggle("draw-cursor", tool === "box");

    if (tool === "view") {
      ui.devHint.textContent = "Режим просмотра. Клавиши: 1 — просмотр, 2 — хитбоксы, 3 — провода, V — проверен.";
    } else if (tool === "box") {
      ui.devHint.textContent = "ЛКМ на пустом — нарисовать · Тянуть рамку/углы — двигать/ресайз · Двойной клик — код · Del — удалить · ПКМ/Пробел — панорама.";
    } else if (tool === "wire") {
      ui.devHint.textContent = "Клик на узел A, затем на узел B — создать провод · Клик по линии провода — изменить цвет или удалить.";
    }
    app.renderHitboxes();
    app.renderWires();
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

  // Box modal
  function openBoxModal(item, newRect = null) {
    modalBoxItem = item;
    modalNewRect = newRect;
    ui.boxModalTitle.textContent = item ? `Редактировать хитбокс (${item.code})` : "Новый хитбокс";
    ui.editCode.value = item ? item.code : "";
    ui.editType.value = item ? item.type : "component";
    ui.btnDeleteBox.hidden = !item;
    updateBoxPreview();
    ui.boxModal.hidden = false;
    setTimeout(() => ui.editCode.focus(), 20);
  }

  function closeBoxModal() {
    ui.boxModal.hidden = true;
    ui.drawPreview.hidden = true;
    modalBoxItem = null;
    modalNewRect = null;
  }

  function updateBoxPreview() {
    const code = ui.editCode.value.trim();
    const type = ui.editType.value;
    if (!code) {
      ui.editPreview.textContent = "Введите обозначение элемента (J59, F18, T28/16, S18, H1/4, 119...)";
      return;
    }
    const pg = app.getPageMeta(app.state.pageId);
    const x = modalBoxItem ? modalBoxItem.x : (modalNewRect ? modalNewRect.x : 0);
    const info = app.resolveItem({ code, type, x }, pg);
    ui.editPreview.innerHTML = `<b>${app.esc(info.displayCode)}</b> — ${app.esc(info.title)}${info.extra ? "<br><span style='color:var(--text-muted)'>" + app.esc(info.extra) + "</span>" : ""}`;
  }

  function saveBoxModal() {
    const code = ui.editCode.value.trim();
    const type = ui.editType.value;
    if (!code) return;
    const items = app.getPageItems(app.state.pageId).slice();
    if (modalBoxItem) {
      const target = items.find((x) => x.id === modalBoxItem.id);
      if (target) {
        target.code = code;
        target.raw = code;
        target.type = type;
      }
    } else if (modalNewRect) {
      const id = `m_${app.state.pageId}_${Date.now()}`;
      items.push({
        id,
        code,
        raw: code,
        type,
        x: Math.round(modalNewRect.x),
        y: Math.round(modalNewRect.y),
        w: Math.round(modalNewRect.w),
        h: Math.round(modalNewRect.h),
        confidence: 1.0
      });
      selectedEditBoxId = id;
    }
    app.setPageItems(app.state.pageId, items);
    app.buildCrossPageIndex();
    closeBoxModal();
    app.renderHitboxes();
    app.renderPageLegend();
    app.renderSidebar();
    saveHitboxesToDisk(app.state.pageId);
  }

  function deleteBoxById(id) {
    const items = app.getPageItems(app.state.pageId).filter((x) => x.id !== id);
    app.setPageItems(app.state.pageId, items);
    // Also remove dangling wires attached to this box
    const wires = app.getPageWires(app.state.pageId).filter((w) => w.from_id !== id && w.to_id !== id);
    app.setPageWires(app.state.pageId, wires);
    if (selectedEditBoxId === id) selectedEditBoxId = null;
    app.buildCrossPageIndex();
    closeBoxModal();
    app.renderHitboxes();
    app.renderWires();
    app.renderPageLegend();
    app.renderSidebar();
    saveHitboxesToDisk(app.state.pageId);
  }

  // Wire modal
  function openWireModal(existingWire, pairIfNew = null) {
    modalWireObj = existingWire;
    modalWirePair = pairIfNew;
    if (existingWire) {
      ui.wireModalTitle.textContent = "Изменить связь проводом";
      ui.wireEndpointsLabel.innerHTML = `<b>${app.esc(existingWire.from_code)}</b> &harr; <b>${app.esc(existingWire.to_code)}</b>`;
      const parts = (existingWire.color || "sw").split("/");
      ui.wireColor1.value = VAG_COLORS[parts[0]] ? parts[0] : "sw";
      ui.wireColor2.value = (parts[1] && VAG_COLORS[parts[1]]) ? parts[1] : "";
      ui.btnDeleteWire.hidden = false;
    } else if (pairIfNew) {
      ui.wireModalTitle.textContent = "Новая связь проводом";
      ui.wireEndpointsLabel.innerHTML = `<b>${app.esc(pairIfNew.a.code)}</b> &harr; <b>${app.esc(pairIfNew.b.code)}</b>`;
      ui.wireColor1.value = "ro";
      ui.wireColor2.value = "";
      ui.btnDeleteWire.hidden = true;
    }
    ui.wireModal.hidden = false;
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

    const wires = app.getPageWires(app.state.pageId).slice();
    if (modalWireObj) {
      const target = wires.find((w) => w.id === modalWireObj.id);
      if (target) {
        target.color = colorCode;
        target.color_ru = colorRu;
        target.color_hex = colorHex;
        target.verified = true;
      }
    } else if (modalWirePair) {
      const { a, b } = modalWirePair;
      const ax = Math.round(a.x + a.w / 2), ay = Math.round(a.y + a.h / 2);
      const bx = Math.round(b.x + b.w / 2), by = Math.round(b.y + b.h / 2);
      const midY = Math.round((ay + by) / 2);
      const pts = Math.abs(ax - bx) < 18
        ? [[ax, ay], [bx, by]]
        : [[ax, ay], [ax, midY], [bx, midY], [bx, by]];
      wires.push({
        id: `wm_${app.state.pageId}_${Date.now()}`,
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
      });
    }
    app.setPageWires(app.state.pageId, wires);
    closeWireModal();
    app.renderWires();
    app.renderWiresPanel();
    saveWiresToDisk(app.state.pageId);
  }

  function deleteWireModal() {
    if (!modalWireObj) return;
    const wires = app.getPageWires(app.state.pageId).filter((w) => w.id !== modalWireObj.id);
    app.setPageWires(app.state.pageId, wires);
    closeWireModal();
    app.renderWires();
    app.renderWiresPanel();
    saveWiresToDisk(app.state.pageId);
  }

  function exportHitboxesJson() {
    const blob = new Blob([JSON.stringify(app.HITBOXES, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "hitboxes.json";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  // Register hooks into G2App
  app.registerDevHooks({
    onPageLoaded() {
      selectedEditBoxId = null;
      wireSourceItem = null;
      updateReviewUI();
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
      }
    },
    onBoxClick(it) {
      if (app.state.devTool === "box") {
        selectedEditBoxId = it.id;
        app.renderHitboxes();
        return true;
      }
      if (app.state.devTool === "wire") {
        if (!wireSourceItem) {
          wireSourceItem = it;
          app.toast(`Начальный узел: ${it.code} — кликните второй узел`, 2000);
          app.renderHitboxes();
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
        openWireModal(w);
        return true;
      }
      return false;
    },
    onWireRowClick(wireId) {
      if (app.state.devTool === "wire") {
        const w = app.getPageWires(app.state.pageId).find((x) => x.id === wireId);
        if (w) { openWireModal(w); return true; }
      }
      return false;
    },
    onViewportMouseDown(e) {
      if (app.state.devTool === "box" && e.button === 0 && !e.target.closest(".hitbox")) {
        selectedEditBoxId = null;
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
    onWindowMouseMove(e) {
      if (!dragOp) return;
      const cur = app.clientToImageCoords(e.clientX, e.clientY);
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
      if (e.key === "Escape") {
        selectedEditBoxId = null;
        wireSourceItem = null;
        app.renderHitboxes();
      }
      return false;
    }
  });

  // Wire UI buttons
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

  ui.editCode.addEventListener("input", updateBoxPreview);
  ui.editType.addEventListener("change", updateBoxPreview);
  $("btnSaveBox").addEventListener("click", saveBoxModal);
  $("btnCancelBox").addEventListener("click", closeBoxModal);
  ui.btnDeleteBox.addEventListener("click", () => { if (modalBoxItem) deleteBoxById(modalBoxItem.id); });
  ui.editCode.addEventListener("keydown", (e) => { if (e.key === "Enter") saveBoxModal(); });

  $("btnSaveWire").addEventListener("click", saveWireModal);
  $("btnCancelWire").addEventListener("click", closeWireModal);
  ui.btnDeleteWire.addEventListener("click", deleteWireModal);

  populateDatalist();
  updateReviewUI();
  checkServer();
})();
