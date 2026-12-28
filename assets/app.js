(() => {
  const LEGEND = window.PDF_LEGEND || {};
  const TOC = window.PDF_TOC || [];
  const HITBOXES = window.PDF_HITBOXES || {};
  const TRACKS = window.PDF_TRACKS || {};
  const WIRES = window.PDF_WIRES || {};
  const REVIEW = window.PDF_REVIEW || {};

  const TYPE_LABELS = {
    component: "Элемент схемы",
    fuse: "Предохранитель",
    fusebox_pin: "Разъём монтажного блока",
    ground: "Точка массы",
    plus_node: "Плюсовое соединение",
    track_ref: "Переход на дорожку",
    terminal: "Шина / клемма DIN"
  };

  const TYPE_COLORS = {
    component: "#0969da",
    fuse: "#b45309",
    fusebox_pin: "#6e40c9",
    ground: "#1a7f37",
    plus_node: "#cf222e",
    track_ref: "#0e7490",
    terminal: "#475569"
  };

  const HITBOX_MODES = [
    { key: "visible", label: "Рамки: видны" },
    { key: "hover", label: "Рамки: при наведении" },
    { key: "hidden", label: "Рамки: скрыты" }
  ];

  const WIRE_MODES = [
    { key: "active", label: "Провода: по выбору" },
    { key: "all", label: "Провода: все" },
    { key: "hidden", label: "Провода: скрыты" }
  ];

  const state = {
    pageId: TOC.length ? TOC[0].pdf_page : null,
    genFilter: "ALL",
    engFilter: "ALL",
    search: "",
    pageElemFilter: "",
    harnessSearch: "",
    harnessGroup: "",
    dictSearch: "",
    dictMode: "codes", // "codes" | "symbols"
    hitboxModeIdx: 0,
    wireModeIdx: 0,
    enabledTypes: new Set(["component", "fuse", "fusebox_pin", "ground", "plus_node", "track_ref", "terminal"]),
    inverted: false,
    lockedKey: null,
    selectedItemId: null,
    hoveredItemId: null,
    zoom: 1,
    panX: 0,
    panY: 0,
    imgW: 2200,
    imgH: 1600,
    devTool: "view", // "view" | "box" | "wire"
    devLabels: false
  };

  let devHooks = null;
  let isPanning = false;
  let panMoved = false;
  let panStart = { x: 0, y: 0, px: 0, py: 0 };
  let isSpaceHeld = false;
  let toastTimer = null;
  let lastTouchTime = 0;
  let suppressClickUntil = 0;
  let activeMobileSheet = null;
  let lastResizeW = window.innerWidth;
  const navHistory = [];
  const codePagesIndex = new Map();

  const STORAGE_KEY = "g2j_electro_prefs_v1";
  const MOBILE_MQ = window.matchMedia ? window.matchMedia("(max-width: 960px)") : null;
  const isMobileLayout = () => Boolean(MOBILE_MQ && MOBILE_MQ.matches);

  function loadPrefs() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function savePrefs() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({
        pageId: state.pageId,
        genFilter: state.genFilter,
        engFilter: state.engFilter,
        inverted: state.inverted
      }));
    } catch {
      // Ignore storage quota / private mode errors
    }
  }

  const $ = (id) => document.getElementById(id);
  const els = {
    sidebar: $("sidebar"),
    rightPanel: $("rightPanel"),
    mobileBackdrop: $("mobileBackdrop"),
    mobileInspector: $("mobileInspector"),
    mobileViewSheet: $("mobileViewSheet"),
    mobileNav: $("mobileNav"),
    topbarTitles: $("topbarTitles"),
    rightPanelSheetTitle: $("rightPanelSheetTitle"),
    btnNavBack: $("btnNavBack"),
    btnQuickInvert: $("btnQuickInvert"),
    btnMobileInvert: $("btnMobileInvert"),
    btnMobileSymbols: $("btnMobileSymbols"),
    mobileTypeFilters: $("mobileTypeFilters"),
    mHitboxSeg: $("mHitboxSeg"),
    mWireSeg: $("mWireSeg"),
    btnOfflineCache: $("btnOfflineCache"),
    offlineCacheStatus: $("offlineCacheStatus"),
    offlineCacheProgress: $("offlineCacheProgress"),
    offlineCacheBar: $("offlineCacheBar"),
    metaThemeColor: $("metaThemeColor"),
    pageList: $("pageList"),
    pageTitle: $("pageTitle"),
    pageSubtitle: $("pageSubtitle"),
    globalSearch: $("globalSearch"),
    clearSearchBtn: $("clearSearchBtn"),
    viewport: $("viewport"),
    stage: $("stage"),
    schemeImg: $("schemeImg"),
    wireLayer: $("wireLayer"),
    hitboxLayer: $("hitboxLayer"),
    zoomReadout: $("zoomReadout"),
    tooltip: $("tooltip"),
    toast: $("toast"),
    elemList: $("elemList"),
    pageCount: $("pageCount"),
    pageSchemesBox: $("pageSchemesBox"),
    wiresPanel: $("wiresPanel"),
    wiresPanelTitle: $("wiresPanelTitle"),
    wiresPanelBody: $("wiresPanelBody"),
    pageElemFilter: $("pageElemFilter"),
    harnessGroupSelect: $("harnessGroupSelect"),
    harnessSearch: $("harnessSearch"),
    harnessList: $("harnessList"),
    dictSearch: $("dictSearch"),
    dictList: $("dictList"),
    btnHitboxMode: $("btnHitboxMode"),
    btnWireMode: $("btnWireMode"),
    btnInvert: $("btnInvert")
  };

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function toast(msg, ms = 2200) {
    if (!els.toast) return;
    els.toast.textContent = msg;
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.hidden = true; }, ms);
  }

  function getPageMeta(pdfPage) {
    return TOC.find((p) => p.pdf_page === pdfPage) || null;
  }

  function getPageItems(pdfPage) {
    const entry = HITBOXES[String(pdfPage)];
    return (entry && Array.isArray(entry.items)) ? entry.items : [];
  }

  function setPageItems(pdfPage, items) {
    const k = String(pdfPage);
    if (!HITBOXES[k]) HITBOXES[k] = { width: state.imgW, height: state.imgH, items: [] };
    HITBOXES[k].items = items;
  }

  function getPageWires(pdfPage) {
    const arr = WIRES[String(pdfPage)];
    return Array.isArray(arr) ? arr : [];
  }

  function setPageWires(pdfPage, wires) {
    WIRES[String(pdfPage)] = wires;
  }

  function isPageVerified(pdfPage) {
    const r = REVIEW[String(pdfPage)];
    return Boolean(r && r.verified);
  }

  function setReview(pdfPage, reviewObj) {
    REVIEW[String(pdfPage)] = reviewObj;
  }

  function getEffectiveGen(pageMeta, itemX) {
    if (!pageMeta) return "CE1";
    if (pageMeta.generation === "MIXED") {
      const w = (HITBOXES[String(pageMeta.pdf_page)]?.width) || state.imgW || 2200;
      return itemX >= w * 0.48 ? "CE2" : "CE1";
    }
    return pageMeta.generation || "CE1";
  }

  function makeWireSwatchStyle(hexArr) {
    if (!Array.isArray(hexArr) || !hexArr.length) return "background:#64748b";
    if (hexArr.length === 1) return `background:${hexArr[0]}`;
    return `background:repeating-linear-gradient(120deg, ${hexArr[0]} 0 6px, ${hexArr[1]} 6px 12px)`;
  }

  function resolveItem(item, pageMeta) {
    const code = (item.code || "").trim();
    const type = item.type || "component";
    const gen = getEffectiveGen(pageMeta, item.x || 0);
    const comps = LEGEND.components || {};
    const grounds = LEGEND.grounds || {};
    const plusNodes = LEGEND.plus_nodes || {};
    const terminals = LEGEND.terminals || {};

    let title = "";
    let extra = "";
    let displayCode = code;

    if (type === "ground") {
      displayCode = `(${code})`;
      title = grounds[code] || `Точка соединения с «массой» (${code})`;
      extra = "Соединение с кузовом / минусовой шиной (31)";
    } else if (type === "plus_node") {
      title = plusNodes[code] || `Плюсовое соединение (${code})`;
      extra = "Узел плюсовой цепи в жгуте проводов";
    } else if (type === "terminal") {
      title = terminals[code] || `Шина / клемма ${code}`;
    } else if (type === "track_ref") {
      displayCode = `[${code}]`;
      const tp = item.target_page ? getPageMeta(item.target_page) : null;
      if (tp) {
        title = `Переход на дорожку ${item.target_track || code} (стр. ${tp.book_page})`;
        extra = `Клик — перейти на «${tp.title}»`;
      } else {
        title = `Продолжение цепи на дорожке ${item.target_track || code}`;
        extra = "Дорожка за пределами данного фрагмента PDF";
      }
    } else if (type === "fuse") {
      const fTable = gen === "CE2" ? (LEGEND.fuses_ce2 || {}) : (LEGEND.fuses_ce1 || {});
      const f = fTable[code] || comps[code];
      if (f && f.amps !== undefined) {
        title = f.name;
        extra = `БРП ${gen} · Номинал: ${f.amps || "—"}${f.color ? " · Цвет: " + f.color : ""}`;
      } else if (f && f.name) {
        title = f.name;
      } else if (code === "S") {
        title = `Предохранитель в монтажном блоке (${gen})`;
        extra = "Номер не указан на скане — см. номинал рядом и таблицу в Справочнике";
      } else {
        title = `Предохранитель ${code} (${gen})`;
      }
    } else if (type === "fusebox_pin") {
      const cTable = gen === "CE2" ? (LEGEND.fusebox_connectors_ce2 || {}) : (LEGEND.fusebox_connectors_ce1 || {});
      let conn = code, pin = "";
      if (code.includes("/")) {
        [conn, pin] = code.split("/", 2);
      } else {
        const m = code.match(/^([A-Z]+)(\d+.*)$/);
        if (m) { conn = m[1]; pin = m[2]; }
      }
      title = cTable[conn] || `Разъём ${conn} монтажного блока (${gen})`;
      extra = `БРП ${gen} · Фишка ${conn}${pin ? ", контакт " + pin : ""}`;
    } else {
      if (comps[code]) {
        title = comps[code].name;
      } else if (code.includes("/")) {
        const [base, pin] = code.split("/", 2);
        const fb = base.replace(/^(T\d+)[a-z]$/i, "$1");
        if (comps[base]) {
          title = comps[base].name;
          extra = `Контакт: ${pin}`;
        } else if (comps[fb]) {
          title = comps[fb].name;
          extra = `Контакт: ${pin}`;
        } else {
          title = `Разъём ${base}, контакт ${pin}`;
        }
      } else if (plusNodes[code]) {
        title = plusNodes[code];
      } else {
        const fb = code.replace(/^(T\d+)[a-z]$/i, "$1");
        if (comps[fb]) {
          title = comps[fb].name;
        } else {
          title = `Обозначение ${code}`;
        }
      }
    }

    const dictTitle = title;
    const dictExtra = extra;
    const customTitle = (item.title || "").trim();
    const customNote = (item.note || "").trim();
    const finalTitle = customTitle || dictTitle;
    const finalExtra = customNote
      ? (dictExtra ? `${customNote} · ${dictExtra}` : customNote)
      : dictExtra;

    return {
      code,
      displayCode,
      type,
      kindLabel: TYPE_LABELS[type] || "Элемент",
      color: TYPE_COLORS[type] || "#0969da",
      title: finalTitle,
      extra: finalExtra,
      dictTitle,
      dictExtra,
      customTitle,
      customNote
    };
  }

  function buildCrossPageIndex() {
    codePagesIndex.clear();
    for (const pg of TOC) {
      for (const it of getPageItems(pg.pdf_page)) {
        if (it.type === "track_ref" || it.type === "terminal") continue;
        const k = `${it.type}:${it.code}`;
        if (!codePagesIndex.has(k)) codePagesIndex.set(k, new Set());
        codePagesIndex.get(k).add(pg.book_page);
      }
    }
  }

  function getWiresForItem(pdfPage, itemId) {
    if (!itemId) return [];
    return getPageWires(pdfPage).filter((w) => w.from_id === itemId || w.to_id === itemId);
  }

  function pageMatchesSearch(pg, q) {
    if (!q) return { match: true, hitIds: new Set(), count: 0 };
    const ql = q.toLowerCase();
    const titleHit = (pg.title || "").toLowerCase().includes(ql) ||
      (pg.schemes || []).some((s) => s.toLowerCase().includes(ql)) ||
      String(pg.book_page) === ql;

    const hitIds = new Set();
    for (const it of getPageItems(pg.pdf_page)) {
      const info = resolveItem(it, pg);
      if (
        (it.code || "").toLowerCase().includes(ql) ||
        info.title.toLowerCase().includes(ql) ||
        info.extra.toLowerCase().includes(ql)
      ) {
        hitIds.add(it.id);
      }
    }
    return { match: titleHit || hitIds.size > 0, hitIds, count: hitIds.size };
  }

  function getFilteredPages() {
    return TOC.filter((pg) => {
      if (state.genFilter === "CE1" && pg.generation !== "CE1" && pg.generation !== "MIXED") return false;
      if (state.genFilter === "CE2" && pg.generation !== "CE2" && pg.generation !== "MIXED") return false;
      if (state.genFilter === "UNVERIFIED" && isPageVerified(pg.pdf_page)) return false;
      if (state.engFilter !== "ALL") {
        const engs = (pg.engines || []).join(" ");
        if (state.engFilter === "1.1" && !/1\.1|1\.3|все/i.test(engs)) return false;
        if (state.engFilter === "1.6" && !/1\.6|все/i.test(engs)) return false;
        if (state.engFilter === "1.8" && !/1\.8|все/i.test(engs)) return false;
        if (state.engFilter === "16V" && !/16V/i.test(engs)) return false;
      }
      return pageMatchesSearch(pg, state.search).match;
    });
  }

  function renderSidebar() {
    const pages = getFilteredPages();
    if (!pages.length) {
      els.pageList.innerHTML = `<div style="padding:16px;color:var(--text-muted);text-align:center;">Ничего не найдено</div>`;
      return;
    }
    let lastGroup = null;
    const html = [];
    for (const pg of pages) {
      const gLabel = pg.group_label || "";
      if (gLabel && gLabel !== lastGroup) {
        lastGroup = gLabel;
        html.push(`<div class="group-header">${esc(gLabel)}</div>`);
      }
      const res = pageMatchesSearch(pg, state.search);
      const count = getPageItems(pg.pdf_page).length;
      const active = pg.pdf_page === state.pageId ? "active" : "";
      const verifiedDot = isPageVerified(pg.pdf_page) ? `<span class="verified-dot" title="Проверено"></span>` : "";
      const engStr = (pg.engines || []).join(", ");
      html.push(`
        <div class="page-item ${active}" data-page="${pg.pdf_page}">
          <div class="page-item-top">
            ${verifiedDot}
            <span class="pg-num">Стр. ${pg.book_page}</span>
            <span class="gen-tag gen-${esc(pg.generation)}">${esc(pg.generation)}</span>
            <span class="meta-tag">${esc(pg.period || "")}${engStr ? " · " + esc(engStr) : ""}</span>
            ${res.count > 0 ? `<span class="match-badge">${res.count} совп.</span>` : `<span class="box-count">${count}</span>`}
          </div>
          <div class="page-item-title">${esc(pg.title)}</div>
        </div>
      `);
    }
    els.pageList.innerHTML = html.join("");
  }

  function updatePageSubtitle(pdfPage = state.pageId) {
    const pg = getPageMeta(pdfPage);
    if (!pg) return;
    const wireCnt = getPageWires(pdfPage).length;
    els.pageSubtitle.textContent = `БРП: ${pg.generation} · ${pg.period || "—"} · Двигатели: ${(pg.engines || []).join(", ") || "все"} · Хитбоксов: ${getPageItems(pdfPage).length} · Связей: ${wireCnt}`;
  }

  function updateNavBackBtn() {
    if (!els.btnNavBack) return;
    els.btnNavBack.hidden = navHistory.length === 0;
  }

  function pushNavHistory() {
    if (!state.pageId) return;
    navHistory.push({
      pageId: state.pageId,
      panX: state.panX,
      panY: state.panY,
      zoom: state.zoom,
      selectedItemId: state.selectedItemId
    });
    if (navHistory.length > 20) navHistory.shift();
    updateNavBackBtn();
  }

  function popNavHistory() {
    if (!navHistory.length) return;
    const prev = navHistory.pop();
    updateNavBackBtn();
    loadPage(prev.pageId, { restoreView: prev });
  }

  function setHitboxModeIdx(idx) {
    state.hitboxModeIdx = ((idx % HITBOX_MODES.length) + HITBOX_MODES.length) % HITBOX_MODES.length;
    if (els.btnHitboxMode) els.btnHitboxMode.textContent = HITBOX_MODES[state.hitboxModeIdx].label;
    if (els.mHitboxSeg) {
      els.mHitboxSeg.querySelectorAll(".mseg-btn").forEach((b) => {
        b.classList.toggle("active", Number(b.dataset.hbIdx) === state.hitboxModeIdx);
      });
    }
    renderHitboxes();
  }

  function setWireModeIdx(idx) {
    state.wireModeIdx = ((idx % WIRE_MODES.length) + WIRE_MODES.length) % WIRE_MODES.length;
    if (els.btnWireMode) els.btnWireMode.textContent = WIRE_MODES[state.wireModeIdx].label;
    if (els.mWireSeg) {
      els.mWireSeg.querySelectorAll(".mseg-btn").forEach((b) => {
        b.classList.toggle("active", Number(b.dataset.wireIdx) === state.wireModeIdx);
      });
    }
    renderHitboxes();
    renderWires();
  }

  function setWireMode(modeKey) {
    const idx = WIRE_MODES.findIndex((m) => m.key === modeKey);
    if (idx === -1) return;
    setWireModeIdx(idx);
  }

  function setInverted(val) {
    state.inverted = Boolean(val);
    els.schemeImg.classList.toggle("inverted", state.inverted);
    document.body.classList.toggle("night-mode", state.inverted);
    if (els.btnInvert) els.btnInvert.classList.toggle("active", state.inverted);
    if (els.btnQuickInvert) els.btnQuickInvert.classList.toggle("active", state.inverted);
    if (els.btnMobileInvert) els.btnMobileInvert.classList.toggle("active", state.inverted);
    if (els.metaThemeColor) els.metaThemeColor.setAttribute("content", state.inverted ? "#14171c" : "#ffffff");
    savePrefs();
  }

  function switchRightTab(tabName) {
    document.querySelectorAll(".rtab").forEach((b) => b.classList.toggle("active", b.dataset.rtab === tabName));
    if ($("tabPage")) $("tabPage").hidden = tabName !== "page";
    if ($("tabHarness")) $("tabHarness").hidden = tabName !== "harness";
    if ($("tabDict")) $("tabDict").hidden = tabName !== "dict";
    if (els.rightPanelSheetTitle) {
      const titles = { page: "Элементы на схеме", harness: "Косы и фишки БРП", dict: "Справочник VAG" };
      els.rightPanelSheetTitle.textContent = titles[tabName] || "Информация";
    }
    if (tabName === "harness") renderHarnessTab();
    if (tabName === "dict" && !els.dictList.innerHTML) renderDictTab();
  }

  function updateMobileNavActive() {
    if (!els.mobileNav) return;
    els.mobileNav.querySelectorAll(".mnav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mnav === activeMobileSheet);
    });
  }

  function closeMobileSheets() {
    activeMobileSheet = null;
    if (els.sidebar) els.sidebar.classList.remove("mobile-open");
    if (els.rightPanel) els.rightPanel.classList.remove("mobile-open");
    if (els.mobileViewSheet) {
      els.mobileViewSheet.classList.remove("mobile-open");
      setTimeout(() => {
        if (activeMobileSheet !== "view" && els.mobileViewSheet) els.mobileViewSheet.hidden = true;
      }, 230);
    }
    if (els.mobileBackdrop) {
      els.mobileBackdrop.classList.remove("visible");
      setTimeout(() => {
        if (!activeMobileSheet && els.mobileBackdrop) els.mobileBackdrop.hidden = true;
      }, 210);
    }
    updateMobileNavActive();
  }

  function openMobileSheet(name) {
    if (!isMobileLayout()) return;
    if (activeMobileSheet === name) {
      closeMobileSheets();
      return;
    }
    // Close any currently open sheet first without hiding backdrop
    if (els.sidebar) els.sidebar.classList.remove("mobile-open");
    if (els.rightPanel) els.rightPanel.classList.remove("mobile-open");
    if (els.mobileViewSheet) {
      els.mobileViewSheet.classList.remove("mobile-open");
      if (name !== "view") els.mobileViewSheet.hidden = true;
    }

    activeMobileSheet = name;
    if (els.mobileBackdrop) {
      els.mobileBackdrop.hidden = false;
      requestAnimationFrame(() => els.mobileBackdrop && els.mobileBackdrop.classList.add("visible"));
    }

    if (name === "schemes" && els.sidebar) {
      els.sidebar.classList.add("mobile-open");
    } else if ((name === "page" || name === "harness" || name === "dict") && els.rightPanel) {
      switchRightTab(name);
      els.rightPanel.classList.add("mobile-open");
    } else if (name === "view" && els.mobileViewSheet) {
      syncMobileTypeFilters();
      refreshOfflineCacheStatus();
      els.mobileViewSheet.hidden = false;
      requestAnimationFrame(() => els.mobileViewSheet && els.mobileViewSheet.classList.add("mobile-open"));
    }
    updateMobileNavActive();
  }

  function loadPage(pdfPage, opts = {}) {
    const pg = getPageMeta(pdfPage);
    if (!pg) return;
    state.pageId = pdfPage;
    state.lockedKey = null;
    state.selectedItemId = null;
    state.hoveredItemId = null;
    hideTooltip();
    if (els.mobileInspector) els.mobileInspector.hidden = true;
    savePrefs();

    els.pageTitle.textContent = `Стр. ${pg.book_page} — ${pg.title}`;
    updatePageSubtitle(pdfPage);
    els.pageSchemesBox.innerHTML = (pg.schemes || []).map((s, i) => `<div><b>Схема ${i + 1}:</b> ${esc(s)}</div>`).join("");

    if (pg.group && els.harnessGroupSelect && !state.harnessGroup) {
      state.harnessGroup = pg.group === "mixed_50" ? "ce2_89_plus" : pg.group;
      els.harnessGroupSelect.value = state.harnessGroup;
    }

    renderSidebar();
    if (devHooks && devHooks.onPageLoaded) devHooks.onPageLoaded(pg);

    const onReady = () => {
      state.imgW = els.schemeImg.naturalWidth || pg.width || 2200;
      state.imgH = els.schemeImg.naturalHeight || pg.height || 1600;
      els.stage.style.width = state.imgW + "px";
      els.stage.style.height = state.imgH + "px";
      els.wireLayer.setAttribute("viewBox", `0 0 ${state.imgW} ${state.imgH}`);
      renderHitboxes();
      renderWires();
      renderPageLegend();
      renderWiresPanel();

      if (opts.restoreView) {
        const rv = opts.restoreView;
        state.zoom = rv.zoom;
        state.panX = rv.panX;
        state.panY = rv.panY;
        applyTransform();
        if (rv.selectedItemId) {
          const it = getPageItems(pdfPage).find((x) => x.id === rv.selectedItemId);
          if (it) selectItem(it);
        }
        return;
      }
      if (opts.focusItemId) {
        const it = getPageItems(pdfPage).find((x) => x.id === opts.focusItemId);
        if (it) {
          selectItem(it);
          focusOnBox(it, 1.45);
          return;
        }
      }
      if (opts.focusCode) {
        const items = getPageItems(pdfPage);
        const it = items.find((x) => x.code === opts.focusCode && (!opts.focusType || x.type === opts.focusType))
          || items.find((x) => x.code === opts.focusCode);
        if (it) {
          selectItem(it);
          focusOnBox(it, 1.4);
          return;
        }
      }
      if (opts.focusTrackX != null) {
        focusOnPoint(opts.focusTrackX, state.imgH * 0.52, 1.3);
        flashTrackColumn(opts.focusTrackX);
        return;
      }
      if (opts.focusFirstMatch && state.search) {
        const res = pageMatchesSearch(pg, state.search);
        const first = getPageItems(pdfPage).find((it) => res.hitIds.has(it.id));
        if (first) {
          if (isMobileLayout()) selectItem(first);
          focusOnBox(first, 1.35);
          return;
        }
      }
      fitToViewport();
    };

    if (els.schemeImg.getAttribute("src") === pg.image && els.schemeImg.complete) {
      onReady();
    } else {
      els.schemeImg.onload = onReady;
      els.schemeImg.src = pg.image;
    }
  }

  function flashTrackColumn(x) {
    document.querySelectorAll(".track-flash").forEach((el) => el.remove());
    const div = document.createElement("div");
    div.className = "track-flash";
    div.style.left = x + "px";
    els.stage.appendChild(div);
    setTimeout(() => div.remove(), 2700);
  }

  function renderHitboxes() {
    const pg = getPageMeta(state.pageId);
    if (!pg) return;
    const items = getPageItems(state.pageId);
    const searchRes = pageMatchesSearch(pg, state.search);
    const mode = HITBOX_MODES[state.hitboxModeIdx].key;

    // Peer IDs connected to selected or hovered item
    const activeId = state.hoveredItemId || state.selectedItemId;
    const peerIds = new Set();
    if (activeId && WIRE_MODES[state.wireModeIdx].key !== "hidden") {
      for (const w of getWiresForItem(state.pageId, activeId)) {
        peerIds.add(w.from_id === activeId ? w.to_id : w.from_id);
      }
    }

    els.hitboxLayer.className = `hitbox-layer mode-${mode}${state.devLabels ? " dev-labels" : ""}`;
    const frag = document.createDocumentFragment();

    for (const it of items) {
      if (!state.enabledTypes.has(it.type)) continue;
      const div = document.createElement("div");
      const key = `${it.type}:${it.code}`;
      const isSearchHit = state.search && searchRes.hitIds.has(it.id);
      const isLocked = state.lockedKey === key || state.selectedItemId === it.id;
      const isPeer = peerIds.has(it.id);
      const devClass = devHooks && devHooks.getExtraBoxClass ? devHooks.getExtraBoxClass(it) : "";

      div.className = `hitbox hb-${it.type}${isSearchHit ? " search-hit" : ""}${isLocked ? " highlighted" : ""}${isPeer ? " wire-peer" : ""}${devClass ? " " + devClass : ""}`;
      div.dataset.id = it.id;
      div.dataset.key = key;
      div.style.left = it.x + "px";
      div.style.top = it.y + "px";
      div.style.width = Math.max(12, it.w) + "px";
      div.style.height = Math.max(12, it.h) + "px";

      const tag = document.createElement("span");
      tag.className = "hitbox-tag";
      tag.textContent = it.type === "ground" ? `(${it.code})` : it.type === "track_ref" ? `[${it.code}]` : it.code;
      div.appendChild(tag);

      if (devHooks && devHooks.decorateBox) {
        devHooks.decorateBox(div, it);
      }

      div.addEventListener("mouseenter", (e) => {
        if (isPanning || Date.now() - lastTouchTime < 700 || isMobileLayout()) return;
        state.hoveredItemId = it.id;
        showTooltip(it, pg, e);
        if (WIRE_MODES[state.wireModeIdx].key === "active") renderWires();
      });
      div.addEventListener("mousemove", (e) => {
        if (!isPanning && Date.now() - lastTouchTime >= 700 && !isMobileLayout()) positionTooltip(e);
      });
      div.addEventListener("mouseleave", () => {
        if (Date.now() - lastTouchTime < 700) return;
        state.hoveredItemId = null;
        hideTooltip();
        if (WIRE_MODES[state.wireModeIdx].key === "active") renderWires();
      });
      div.addEventListener("click", (e) => {
        e.stopPropagation();
        if (Date.now() < suppressClickUntil) return;
        if (devHooks && devHooks.onBoxClick && devHooks.onBoxClick(it, e)) return;
        if (it.type === "track_ref" && it.target_page) {
          if (isMobileLayout() && state.selectedItemId !== it.id) {
            selectItem(it);
            return;
          }
          pushNavHistory();
          toast(`Переход на стр. ${getPageMeta(it.target_page)?.book_page || it.target_page}, дорожка ${it.target_track || it.code}`);
          loadPage(it.target_page, { focusTrackX: it.target_x });
          return;
        }
        selectItem(it);
      });

      frag.appendChild(div);
    }

    els.hitboxLayer.innerHTML = "";
    els.hitboxLayer.appendChild(frag);
  }

  function renderWires() {
    const mode = WIRE_MODES[state.wireModeIdx].key;
    if (mode === "hidden") {
      els.wireLayer.innerHTML = "";
      if (devHooks && devHooks.onWiresRendered) devHooks.onWiresRendered();
      return;
    }
    const allWires = getPageWires(state.pageId);
    const activeId = state.hoveredItemId || state.selectedItemId;
    const selectedWireId = devHooks && devHooks.getSelectedWireId ? devHooks.getSelectedWireId() : null;
    const wiresToDraw = mode === "all"
      ? allWires
      : (activeId
        ? allWires.filter((w) => w.from_id === activeId || w.to_id === activeId || w.id === selectedWireId)
        : (selectedWireId ? allWires.filter((w) => w.id === selectedWireId) : []));

    if (!wiresToDraw.length) {
      els.wireLayer.innerHTML = "";
      if (devHooks && devHooks.onWiresRendered) devHooks.onWiresRendered();
      return;
    }

    const ns = "http://www.w3.org/2000/svg";
    const frag = document.createDocumentFragment();
    const isAll = mode === "all";

    for (const w of wiresToDraw) {
      const pts = (w.points || []).map((p) => `${p[0]},${p[1]}`).join(" ");
      if (!pts) continue;
      const isSelectedWire = selectedWireId && w.id === selectedWireId;
      const isEmph = isSelectedWire || (activeId && (w.from_id === activeId || w.to_id === activeId));
      const sw = isEmph ? 6 : (isAll ? 4 : 5.5);
      const opacity = isEmph ? 0.96 : (isAll ? 0.65 : 0.92);
      const hex = (w.color_hex && w.color_hex.length) ? w.color_hex : ["#0969da"];

      const halo = document.createElementNS(ns, "polyline");
      halo.setAttribute("points", pts);
      halo.setAttribute("class", "wire-halo");
      halo.setAttribute("stroke-width", String(sw + 3.5));
      halo.setAttribute("stroke-opacity", String(opacity * 0.85));
      frag.appendChild(halo);

      const line1 = document.createElementNS(ns, "polyline");
      line1.setAttribute("points", pts);
      line1.setAttribute("class", "wire-line");
      line1.setAttribute("stroke", hex[0]);
      line1.setAttribute("stroke-width", String(sw));
      line1.setAttribute("stroke-opacity", String(opacity));
      line1.style.pointerEvents = "none";
      frag.appendChild(line1);

      if (hex.length > 1) {
        const line2 = document.createElementNS(ns, "polyline");
        line2.setAttribute("points", pts);
        line2.setAttribute("class", "wire-line");
        line2.setAttribute("stroke", hex[1]);
        line2.setAttribute("stroke-width", String(sw));
        line2.setAttribute("stroke-dasharray", "12 12");
        line2.setAttribute("stroke-opacity", String(opacity));
        line2.style.pointerEvents = "none";
        frag.appendChild(line2);
      }

      const hit = document.createElementNS(ns, "polyline");
      hit.setAttribute("points", pts);
      hit.setAttribute("class", "wire-hit");
      hit.setAttribute("stroke-width", "16");
      hit.dataset.wireId = w.id;
      hit.addEventListener("mousedown", (e) => {
        if (state.devTool === "wire" && e.button === 0) e.stopPropagation();
      });
      hit.addEventListener("click", (e) => {
        e.stopPropagation();
        if (devHooks && devHooks.onWireClick && devHooks.onWireClick(w, e)) return;
        const target = getPageItems(state.pageId).find((x) => x.id === (w.from_id === state.selectedItemId ? w.to_id : w.from_id));
        if (target) { selectItem(target); focusOnBox(target, 1.35); }
      });
      hit.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        if (devHooks && devHooks.onWireDblClick && devHooks.onWireDblClick(w, e)) return;
      });
      frag.appendChild(hit);
    }

    els.wireLayer.innerHTML = "";
    els.wireLayer.appendChild(frag);
    if (devHooks && devHooks.onWiresRendered) devHooks.onWiresRendered();
  }

  function selectItem(item) {
    if (!item) {
      state.selectedItemId = null;
      state.lockedKey = null;
    } else if (state.selectedItemId === item.id) {
      state.selectedItemId = null;
      state.lockedKey = null;
    } else {
      state.selectedItemId = item.id;
      state.lockedKey = `${item.type}:${item.code}`;
    }
    renderHitboxes();
    renderWires();
    renderWiresPanel();
    renderMobileInspector();
    document.querySelectorAll("#elemList .elem-row").forEach((el) => {
      const active = el.dataset.key === state.lockedKey;
      el.classList.toggle("active", active);
      if (active) el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  function renderMobileInspector() {
    if (!els.mobileInspector) return;
    if (!state.selectedItemId) {
      els.mobileInspector.hidden = true;
      els.mobileInspector.innerHTML = "";
      return;
    }
    const pg = getPageMeta(state.pageId);
    const items = getPageItems(state.pageId);
    const sel = items.find((x) => x.id === state.selectedItemId);
    if (!sel || !pg) {
      els.mobileInspector.hidden = true;
      els.mobileInspector.innerHTML = "";
      return;
    }

    const info = resolveItem(sel, pg);
    const wires = getWiresForItem(state.pageId, sel.id);

    let jumpBtnHtml = "";
    if (sel.type === "track_ref" && sel.target_page) {
      const tp = getPageMeta(sel.target_page);
      const targetBook = tp ? tp.book_page : sel.target_page;
      jumpBtnHtml = `
        <button type="button" class="btn btn-primary mi-jump-btn" data-jump-page="${sel.target_page}" data-jump-x="${sel.target_x != null ? sel.target_x : ""}" data-jump-track="${esc(sel.target_track || sel.code)}">
          Перейти &rarr; стр. ${esc(targetBook)} (дорожка ${esc(sel.target_track || sel.code)})
        </button>
      `;
    }

    let wiresHtml = "";
    if (wires.length) {
      const rows = wires.map((w) => {
        const isFrom = w.from_id === sel.id;
        const otherId = isFrom ? w.to_id : w.from_id;
        const myPin = (isFrom ? w.from_pin : w.to_pin) || "";
        const otherPin = (isFrom ? w.to_pin : w.from_pin) || "";
        const otherItem = items.find((x) => x.id === otherId);
        const otherCodeBase = otherItem ? resolveItem(otherItem, pg).displayCode : (isFrom ? w.to_code : w.from_code);
        const otherCode = otherPin ? `${otherCodeBase}/${otherPin}` : otherCodeBase;
        const otherTitle = otherItem ? resolveItem(otherItem, pg).title : "";
        const myPinHtml = myPin ? `<span class="pin-badge">${esc(myPin)} &rarr;</span>` : "";
        return `
          <div class="wire-row" data-mi-target="${esc(otherId)}">
            <span class="wire-swatch" style="${makeWireSwatchStyle(w.color_hex)}"></span>
            ${myPinHtml}
            <span class="code-pill" style="--hb-color:${otherItem ? (TYPE_COLORS[otherItem.type] || "#0969da") : "#0969da"}">${esc(otherCode)}</span>
            <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(w.color_ru || w.color)}${otherTitle ? " · " + esc(otherTitle) : ""}</span>
          </div>
        `;
      }).join("");
      wiresHtml = `<div class="mi-section-title">Связи проводов (${wires.length})</div><div class="mi-wires">${rows}</div>`;
    }

    let pagesHtml = "";
    const pagesSet = codePagesIndex.get(`${sel.type}:${sel.code}`);
    if (pagesSet && pagesSet.size > 1) {
      const others = Array.from(pagesSet).filter((bp) => bp !== pg.book_page).sort((a, b) => a - b);
      if (others.length) {
        const chips = others.slice(0, 12).map((bp) => {
          const targetPg = TOC.find((p) => p.book_page === bp);
          if (!targetPg) return "";
          return `<button type="button" class="mi-page-chip" data-ref-page="${targetPg.pdf_page}" data-ref-code="${esc(sel.code)}" data-ref-type="${esc(sel.type)}">Стр. ${bp}</button>`;
        }).join("");
        if (chips) {
          pagesHtml = `<div class="mi-section-title">Также на листах</div><div class="mi-pages">${chips}</div>`;
        }
      }
    }

    els.mobileInspector.innerHTML = `
      <div class="mi-head">
        <span class="mi-code" style="background:${info.color}">${esc(info.displayCode)}</span>
        <span class="mi-kind">${esc(info.kindLabel)}</span>
        <button type="button" class="mi-close" id="btnCloseInspector" aria-label="Закрыть">&times;</button>
      </div>
      <div class="mi-title">${esc(info.title)}</div>
      ${info.extra ? `<div class="mi-extra">${esc(info.extra)}</div>` : ""}
      ${jumpBtnHtml}
      ${wiresHtml}
      ${pagesHtml}
    `;
    els.mobileInspector.hidden = false;

    if (isMobileLayout()) {
      requestAnimationFrame(() => {
        if (!els.mobileInspector || els.mobileInspector.hidden) return;
        const vh = els.viewport.clientHeight;
        const inspH = els.mobileInspector.offsetHeight || 0;
        const availBottom = vh - inspH - 22;
        const itemBottom = state.panY + (sel.y + Math.max(12, sel.h)) * state.zoom;
        if (itemBottom > availBottom && availBottom > 80) {
          const shift = itemBottom - availBottom;
          const itemTopAfter = state.panY - shift + sel.y * state.zoom;
          if (itemTopAfter > 52) {
            state.panY -= shift;
            applyTransform();
          }
        }
      });
    }
  }

  function renderWiresPanel() {
    if (!state.selectedItemId) {
      els.wiresPanel.hidden = true;
      if (devHooks && devHooks.onWiresPanelRendered) devHooks.onWiresPanelRendered(null);
      return;
    }
    const pg = getPageMeta(state.pageId);
    const items = getPageItems(state.pageId);
    const sel = items.find((x) => x.id === state.selectedItemId);
    if (!sel) {
      els.wiresPanel.hidden = true;
      if (devHooks && devHooks.onWiresPanelRendered) devHooks.onWiresPanelRendered(null);
      return;
    }
    const wires = getWiresForItem(state.pageId, sel.id);
    const selInfo = resolveItem(sel, pg);
    const selectedWireId = devHooks && devHooks.getSelectedWireId ? devHooks.getSelectedWireId() : null;
    els.wiresPanel.hidden = false;
    els.wiresPanelTitle.textContent = `Связи ${selInfo.displayCode} (${wires.length})`;

    if (!wires.length) {
      els.wiresPanelBody.innerHTML = `<div style="font-size:11.5px;color:var(--text-muted);">На этом листе автоматических связей проводов для этого узла не найдено.</div>`;
      if (devHooks && devHooks.onWiresPanelRendered) devHooks.onWiresPanelRendered(sel);
      return;
    }

    els.wiresPanelBody.innerHTML = wires.map((w) => {
      const isFrom = w.from_id === sel.id;
      const otherId = isFrom ? w.to_id : w.from_id;
      const myPin = (isFrom ? w.from_pin : w.to_pin) || "";
      const otherPin = (isFrom ? w.to_pin : w.from_pin) || "";
      const otherItem = items.find((x) => x.id === otherId);
      const otherCodeBase = otherItem ? resolveItem(otherItem, pg).displayCode : (isFrom ? w.to_code : w.from_code);
      const otherCode = otherPin ? `${otherCodeBase}/${otherPin}` : otherCodeBase;
      const otherTitle = otherItem ? resolveItem(otherItem, pg).title : "";
      const isSelWire = selectedWireId === w.id ? " selected-wire" : "";
      const myPinHtml = myPin ? `<span class="pin-badge" title="Контакт на ${esc(selInfo.displayCode)}">${esc(myPin)} &rarr;</span>` : "";
      return `
        <div class="wire-row${isSelWire}" data-target-id="${esc(otherId)}" data-wire-id="${esc(w.id)}">
          <span class="wire-swatch" style="${makeWireSwatchStyle(w.color_hex)}" title="${esc(w.color_ru || w.color)}"></span>
          ${myPinHtml}
          <span class="code-pill" style="--hb-color:${otherItem ? (TYPE_COLORS[otherItem.type] || "#0969da") : "#0969da"}">${esc(otherCode)}</span>
          <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(otherTitle)}">${esc(w.color_ru || w.color)} · ${esc(otherTitle)}</span>
        </div>
      `;
    }).join("");
    if (devHooks && devHooks.onWiresPanelRendered) devHooks.onWiresPanelRendered(sel);
  }

  function renderPageLegend() {
    const pg = getPageMeta(state.pageId);
    if (!pg) return;
    const items = getPageItems(state.pageId).filter((it) => state.enabledTypes.has(it.type));

    const grouped = new Map();
    for (const it of items) {
      const key = `${it.type}:${it.code}`;
      if (!grouped.has(key)) grouped.set(key, { item: it, count: 0 });
      grouped.get(key).count++;
    }

    const typeOrder = { component: 0, fuse: 1, fusebox_pin: 2, ground: 3, plus_node: 4, track_ref: 5, terminal: 6 };
    let list = Array.from(grouped.values()).sort((a, b) => {
      const td = (typeOrder[a.item.type] ?? 9) - (typeOrder[b.item.type] ?? 9);
      if (td !== 0) return td;
      return a.item.code.localeCompare(b.item.code, "en", { numeric: true });
    });

    els.pageCount.textContent = list.length;
    const f = state.pageElemFilter.trim().toLowerCase();
    if (f) {
      list = list.filter(({ item }) => {
        const info = resolveItem(item, pg);
        return item.code.toLowerCase().includes(f) || info.title.toLowerCase().includes(f);
      });
    }

    if (!list.length) {
      els.elemList.innerHTML = `<div style="padding:12px;color:var(--text-muted);text-align:center;">Нет элементов</div>`;
      return;
    }

    const canEdit = Boolean(devHooks && devHooks.canEditItems);
    els.elemList.innerHTML = list.map(({ item, count }) => {
      const info = resolveItem(item, pg);
      const key = `${item.type}:${item.code}`;
      const active = state.lockedKey === key ? "active" : "";
      const editBtn = canEdit
        ? `<button type="button" class="elem-edit-btn" data-edit-id="${esc(item.id)}" data-edit-key="${esc(key)}" title="Изменить подпись и назначение">&#9998;</button>`
        : "";
      return `
        <div class="elem-row hb-${item.type} ${active}" data-key="${esc(key)}" data-id="${esc(item.id)}">
          <span class="code-pill">${esc(info.displayCode)}</span>
          <div style="min-width:0;flex:1;">
            <div class="elem-text">${esc(info.title)}${count > 1 ? ` <span style="color:var(--text-muted)">(×${count})</span>` : ""}</div>
            ${info.extra ? `<div class="elem-sub">${esc(info.extra)}</div>` : ""}
          </div>
          ${editBtn}
        </div>
      `;
    }).join("");
  }

  function populateHarnessGroups() {
    if (!els.harnessGroupSelect) return;
    const groups = new Map();
    for (const pg of TOC) {
      if (pg.group && pg.group !== "mixed_50" && !groups.has(pg.group)) {
        groups.set(pg.group, pg.group_label || pg.group);
      }
    }
    if (!groups.size) {
      groups.set("CE2", "CE2 (с 01.89)");
      groups.set("CE1", "CE1 (до 07.89)");
    }
    els.harnessGroupSelect.innerHTML = Array.from(groups.entries())
      .map(([id, label]) => `<option value="${esc(id)}">${esc(label)}</option>`).join("");
    state.harnessGroup = "";
    if (els.harnessGroupSelect.options.length) els.harnessGroupSelect.selectedIndex = 0;
  }

  function renderHarnessTab() {
    if (!els.harnessList) return;
    const grp = state.harnessGroup;
    const q = state.harnessSearch.trim().toLowerCase();

    // Gather all fusebox_pins for pages belonging to grp
    const isCE2 = grp === "ce2_89_plus" || grp === "CE2";
    const cTable = isCE2 ? (LEGEND.fusebox_connectors_ce2 || {}) : (LEGEND.fusebox_connectors_ce1 || {});
    const byConn = new Map();

    for (const pg of TOC) {
      const pgMatch = (pg.group === grp) ||
        (pg.group === "mixed_50" && (grp === "ce2_89_plus" || grp === "ce1_87_plus")) ||
        (!pg.group && ((isCE2 && pg.generation === "CE2") || (!isCE2 && pg.generation === "CE1")));
      if (!pgMatch) continue;

      const items = getPageItems(pg.pdf_page);
      const wires = getPageWires(pg.pdf_page);
      const midX = (HITBOXES[String(pg.pdf_page)]?.width || pg.width || 2200) * 0.48;

      for (const it of items) {
        if (it.type !== "fusebox_pin") continue;
        if (pg.group === "mixed_50") {
          if (grp === "ce2_89_plus" && it.x < midX) continue;
          if (grp === "ce1_87_plus" && it.x >= midX) continue;
        }
        let conn = it.code, pin = "";
        if (it.code.includes("/")) {
          [conn, pin] = it.code.split("/", 2);
        } else {
          const m = it.code.match(/^([A-Z]+)(\d+.*)$/);
          if (m) { conn = m[1]; pin = m[2]; }
        }
        if (!byConn.has(conn)) byConn.set(conn, []);

        // Find connected wire destinations on same page
        const connected = wires
          .filter((w) => w.from_id === it.id || w.to_id === it.id)
          .map((w) => {
            const isFrom = w.from_id === it.id;
            const otherCodeBase = isFrom ? w.to_code : w.from_code;
            const otherPin = (isFrom ? w.to_pin : w.from_pin) || "";
            const otherCode = otherPin ? `${otherCodeBase}/${otherPin}` : otherCodeBase;
            return { code: otherCode, color_ru: w.color_ru || w.color, hex: w.color_hex };
          });

        byConn.get(conn).push({
          code: it.code,
          pin,
          itemId: it.id,
          pdfPage: pg.pdf_page,
          bookPage: pg.book_page,
          connected
        });
      }
    }

    const sortedConns = Array.from(byConn.entries()).sort((a, b) => a[0].localeCompare(b[0], "en", { numeric: true }));
    const cards = [];

    for (const [conn, pins] of sortedConns) {
      const desc = cTable[conn] || `Разъём ${conn}`;
      const filteredPins = q
        ? pins.filter((p) =>
            conn.toLowerCase().includes(q) ||
            desc.toLowerCase().includes(q) ||
            p.code.toLowerCase().includes(q) ||
            p.connected.some((c) => c.code.toLowerCase().includes(q) || (c.color_ru || "").toLowerCase().includes(q))
          )
        : pins;
      if (!filteredPins.length) continue;

      filteredPins.sort((a, b) => a.code.localeCompare(b.code, "en", { numeric: true }));
      const rowsHtml = filteredPins.map((p) => {
        const wInfo = p.connected.length
          ? `<span class="wire-swatch" style="${makeWireSwatchStyle(p.connected[0].hex)}"></span><span style="color:var(--text-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">→ ${esc(p.connected.map((c) => c.code).join(", "))}</span>`
          : `<span style="color:var(--text-muted);">—</span>`;
        return `
          <div class="pin-row" data-page="${p.pdfPage}" data-item-id="${esc(p.itemId)}">
            <span class="code-pill" style="--hb-color:var(--c-fusebox_pin)">${esc(p.code)}</span>
            ${wInfo}
            <span class="box-count">стр. ${p.bookPage}</span>
          </div>
        `;
      }).join("");

      const isOpen = Boolean(q) || cards.length < 3;
      cards.push(`
        <details class="harness-card"${isOpen ? " open" : ""}>
          <summary class="harness-head">
            <span class="code-pill" style="--hb-color:var(--c-fusebox_pin)">${esc(conn)}</span>
            <span class="harness-title">${esc(desc)}</span>
            <span class="box-count">${filteredPins.length}</span>
          </summary>
          <div class="harness-pins">${rowsHtml}</div>
        </details>
      `);
    }

    els.harnessList.innerHTML = cards.length
      ? cards.join("")
      : `<div style="padding:14px;color:var(--text-muted);text-align:center;">Нет разъёмов по фильтру</div>`;
  }

  function openSymbolsLightbox() {
    const existing = document.getElementById("symbolsLightbox");
    if (existing) existing.remove();
    const syms = Array.isArray(LEGEND.graphic_symbols) ? LEGEND.graphic_symbols : [];
    const box = document.createElement("div");
    box.id = "symbolsLightbox";
    box.className = "lightbox-backdrop";
    box.innerHTML = `
      <div class="symbols-modal" role="dialog" aria-label="Условные обозначения на электрических схемах">
        <div class="symbols-modal-head">
          <h3>Рис. 15. Условные графические обозначения на электрических схемах (стр. 17 книги)</h3>
          <div style="display:flex;align-items:center;gap:8px;">
            <input id="symbolsModalSearch" type="text" class="input sm" style="width:230px;" placeholder="Поиск: резистор, катушка, 35...">
            <button type="button" class="btn btn-sm" id="btnCloseSymbolsModal">Закрыть (Esc)</button>
          </div>
        </div>
        <div class="symbols-modal-body">
          <img class="symbols-modal-img" src="assets/symbols_legend.jpg" alt="Рис. 15. Условные обозначения на электрических схемах">
          <div class="symbols-grid" id="symbolsModalGrid"></div>
        </div>
      </div>
    `;

    const grid = box.querySelector("#symbolsModalGrid");
    const searchInput = box.querySelector("#symbolsModalSearch");
    const renderGrid = () => {
      const q = (searchInput.value || "").trim().toLowerCase();
      const filtered = q
        ? syms.filter((s) => String(s.num).toLowerCase().includes(q) || (s.name || "").toLowerCase().includes(q))
        : syms;
      grid.innerHTML = filtered.length
        ? filtered.map((s) => `
            <div class="elem-row hb-terminal">
              <span class="code-pill">${esc(s.num)}</span>
              <div><div class="elem-text">${esc(s.name)}</div></div>
            </div>
          `).join("")
        : `<div style="padding:10px;color:var(--text-muted);">Ничего не найдено</div>`;
    };
    renderGrid();
    searchInput.addEventListener("input", renderGrid);

    const close = () => {
      box.remove();
      window.removeEventListener("keydown", onEsc, true);
    };
    const onEsc = (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        close();
      }
    };
    box.addEventListener("click", (e) => { if (e.target === box) close(); });
    box.querySelector("#btnCloseSymbolsModal").addEventListener("click", close);
    window.addEventListener("keydown", onEsc, true);
    document.body.appendChild(box);
  }

  function renderDictTab() {
    const q = state.dictSearch.trim().toLowerCase();

    if (state.dictMode === "symbols") {
      const syms = Array.isArray(LEGEND.graphic_symbols) ? LEGEND.graphic_symbols : [];
      const filtered = q
        ? syms.filter((s) => String(s.num).toLowerCase().includes(q) || (s.name || "").toLowerCase().includes(q))
        : syms;
      const figHtml = `
        <div class="symbols-card">
          <img id="symbolsLegendImg" src="assets/symbols_legend.jpg" alt="Рис. 15. Условные обозначения на электрических схемах" title="Нажмите, чтобы увеличить">
          <div class="symbols-caption">
            <span>Рис. 15 (стр. 17 книги)</span>
            <button type="button" class="link-btn" id="btnZoomSymbols">Увеличить &nearr;</button>
          </div>
        </div>
      `;
      const listHtml = filtered.length
        ? filtered.map((s) => `
            <div class="elem-row hb-terminal">
              <span class="code-pill">${esc(s.num)}</span>
              <div><div class="elem-text">${esc(s.name)}</div></div>
            </div>
          `).join("")
        : `<div style="padding:12px;color:var(--text-muted);text-align:center;">Ничего не найдено</div>`;
      els.dictList.innerHTML = figHtml + listHtml;
      const img = document.getElementById("symbolsLegendImg");
      const btn = document.getElementById("btnZoomSymbols");
      if (img) img.addEventListener("click", openSymbolsLightbox);
      if (btn) btn.addEventListener("click", openSymbolsLightbox);
      return;
    }

    const rows = [];
    const pushRow = (code, type, title, sub = "") => {
      if (q && !code.toLowerCase().includes(q) && !title.toLowerCase().includes(q) && !sub.toLowerCase().includes(q)) return;
      rows.push({ code, type, title, sub });
    };

    for (const [k, v] of Object.entries(LEGEND.components || {})) pushRow(k, "component", v.name);
    for (const [k, v] of Object.entries(LEGEND.fuses_ce2 || {})) pushRow(`${k} CE2`, "fuse", v.name, `${v.amps || ""} ${v.color || ""}`.trim());
    for (const [k, v] of Object.entries(LEGEND.fuses_ce1 || {})) pushRow(`${k} CE1`, "fuse", v.name, `${v.amps || ""} ${v.color || ""}`.trim());
    for (const [k, v] of Object.entries(LEGEND.grounds || {})) pushRow(`(${k})`, "ground", v, "Точка массы");
    for (const [k, v] of Object.entries(LEGEND.plus_nodes || {})) pushRow(k, "plus_node", v, "Плюсовое соединение");
    for (const [k, v] of Object.entries(LEGEND.terminals || {})) pushRow(k, "terminal", v, "Клемма DIN");
    for (const s of (LEGEND.graphic_symbols || [])) pushRow(`Рис.15 #${s.num}`, "terminal", s.name, "Графический значок на схеме");

    const shown = rows.slice(0, 260);
    els.dictList.innerHTML = shown.map((r) => `
      <div class="elem-row hb-${r.type}">
        <span class="code-pill">${esc(r.code)}</span>
        <div>
          <div class="elem-text">${esc(r.title)}</div>
          ${r.sub ? `<div class="elem-sub">${esc(r.sub)}</div>` : ""}
        </div>
      </div>
    `).join("") + (rows.length > 260 ? `<div style="padding:8px;color:var(--text-muted);text-align:center;">Показано 260 из ${rows.length} — уточните запрос</div>` : "");
  }

  function showTooltip(item, pageMeta, evt) {
    const info = resolveItem(item, pageMeta);
    const wires = getWiresForItem(pageMeta.pdf_page, item.id);
    const items = getPageItems(pageMeta.pdf_page);
    let wiresHtml = "";
    if (wires.length) {
      const rows = wires.slice(0, 6).map((w) => {
        const isFrom = w.from_id === item.id;
        const otherId = isFrom ? w.to_id : w.from_id;
        const myPin = (isFrom ? w.from_pin : w.to_pin) || "";
        const otherPin = (isFrom ? w.to_pin : w.from_pin) || "";
        const other = items.find((x) => x.id === otherId);
        const otherCodeBase = other ? resolveItem(other, pageMeta).displayCode : (isFrom ? w.to_code : w.from_code);
        const otherCode = otherPin ? `${otherCodeBase}/${otherPin}` : otherCodeBase;
        const prefix = myPin ? `<span style="color:var(--text-muted)">конт. <b>${esc(myPin)}</b> &rarr;</span> ` : "";
        return `<div class="tt-wire-line"><span class="wire-swatch" style="${makeWireSwatchStyle(w.color_hex)}"></span><span>${prefix}<b>${esc(otherCode)}</b> (${esc(w.color_ru || w.color)})</span></div>`;
      }).join("");
      const more = wires.length > 6 ? `<div style="color:var(--text-muted);font-size:10px;">и ещё ${wires.length - 6}…</div>` : "";
      wiresHtml = `<div class="tt-wires">${rows}${more}</div>`;
    }

    const pagesSet = codePagesIndex.get(`${item.type}:${item.code}`);
    let pagesHtml = "";
    if (pagesSet && pagesSet.size > 1) {
      const others = Array.from(pagesSet).filter((p) => p !== pageMeta.book_page).sort((a, b) => a - b);
      if (others.length) {
        pagesHtml = `<div class="tt-pages">Также на стр.: ${others.slice(0, 8).join(", ")}${others.length > 8 ? "…" : ""}</div>`;
      }
    }

    els.tooltip.innerHTML = `
      <div class="tt-head">
        <span class="tt-code" style="background:${info.color}">${esc(info.displayCode)}</span>
        <span class="tt-kind">${esc(info.kindLabel)}</span>
      </div>
      <div class="tt-title">${esc(info.title)}</div>
      ${info.extra ? `<div class="tt-extra">${esc(info.extra)}</div>` : ""}
      ${wiresHtml}
      ${pagesHtml}
    `;
    els.tooltip.hidden = false;
    positionTooltip(evt);
  }

  function positionTooltip(evt) {
    const tt = els.tooltip;
    if (tt.hidden) return;
    const pad = 14;
    const w = tt.offsetWidth || 280;
    const h = tt.offsetHeight || 90;
    let x = evt.clientX + pad;
    let y = evt.clientY + pad;
    if (x + w > window.innerWidth - 10) x = Math.max(10, evt.clientX - w - pad);
    if (y + h > window.innerHeight - 10) y = Math.max(10, evt.clientY - h - pad);
    tt.style.left = x + "px";
    tt.style.top = y + "px";
  }

  function hideTooltip() {
    els.tooltip.hidden = true;
  }

  function applyTransform() {
    els.stage.style.transform = `translate(${state.panX}px, ${state.panY}px) scale(${state.zoom})`;
    els.zoomReadout.textContent = Math.round(state.zoom * 100) + "%";
  }

  function getFitScale() {
    const vw = els.viewport.clientWidth;
    const vh = els.viewport.clientHeight;
    if (!vw || !vh || !state.imgW || !state.imgH) return 0.5;
    const pad = isMobileLayout() ? 10 : 28;
    const scale = Math.min((vw - pad) / state.imgW, (vh - pad) / state.imgH);
    return Math.max(0.1, Math.min(2, scale));
  }

  function fitToViewport() {
    const vw = els.viewport.clientWidth;
    const vh = els.viewport.clientHeight;
    if (!vw || !vh || !state.imgW || !state.imgH) return;
    state.zoom = getFitScale();
    state.panX = (vw - state.imgW * state.zoom) / 2;
    state.panY = (vh - state.imgH * state.zoom) / 2;
    applyTransform();
  }

  function zoomAt(factor, clientX, clientY) {
    const rect = els.viewport.getBoundingClientRect();
    const mx = clientX - rect.left;
    const my = clientY - rect.top;
    const newZoom = Math.max(0.1, Math.min(5, state.zoom * factor));
    const ratio = newZoom / state.zoom;
    state.panX = mx - (mx - state.panX) * ratio;
    state.panY = my - (my - state.panY) * ratio;
    state.zoom = newZoom;
    applyTransform();
  }

  function focusOnPoint(cx, cy, minZoom = 1.35) {
    const vw = els.viewport.clientWidth;
    const vh = els.viewport.clientHeight;
    const targetMin = isMobileLayout() ? Math.min(minZoom, 0.95) : minZoom;
    state.zoom = Math.max(state.zoom, targetMin);
    const centerY = (isMobileLayout() && state.selectedItemId) ? vh * 0.34 : vh * 0.5;
    state.panX = vw / 2 - cx * state.zoom;
    state.panY = centerY - cy * state.zoom;
    applyTransform();
  }

  function focusOnBox(it, minZoom = 1.35) {
    focusOnPoint(it.x + it.w / 2, it.y + it.h / 2, minZoom);
  }

  function clientToImageCoords(clientX, clientY) {
    const rect = els.viewport.getBoundingClientRect();
    return {
      x: (clientX - rect.left - state.panX) / state.zoom,
      y: (clientY - rect.top - state.panY) / state.zoom
    };
  }

  function navigateRelative(delta) {
    const pages = getFilteredPages();
    const idx = pages.findIndex((p) => p.pdf_page === state.pageId);
    if (idx === -1) return;
    const next = pages[idx + delta];
    if (next) loadPage(next.pdf_page);
  }

  function syncMobileTypeFilters() {
    if (!els.mobileTypeFilters) return;
    const desktopCbs = $("typeFilters") ? Array.from($("typeFilters").querySelectorAll("input[type=checkbox]")) : [];
    if (!els.mobileTypeFilters.children.length && desktopCbs.length) {
      els.mobileTypeFilters.innerHTML = desktopCbs.map((cb) => {
        const label = cb.closest(".type-pill");
        const swatch = label ? label.querySelector(".swatch") : null;
        const swatchHtml = swatch ? swatch.outerHTML : "";
        const text = label ? label.textContent.trim() : cb.value;
        return `<label class="type-pill"><input type="checkbox" value="${esc(cb.value)}" ${cb.checked ? "checked" : ""}>${swatchHtml}${esc(text)}</label>`;
      }).join("");
    } else {
      els.mobileTypeFilters.querySelectorAll("input[type=checkbox]").forEach((cb) => {
        cb.checked = state.enabledTypes.has(cb.value);
      });
    }
  }

  function syncDesktopTypeFilters() {
    const tf = $("typeFilters");
    if (!tf) return;
    tf.querySelectorAll("input[type=checkbox]").forEach((cb) => {
      cb.checked = state.enabledTypes.has(cb.value);
    });
  }

  const IMG_CACHE_NAME = "g2j-electro-images-v1";
  const SHELL_CACHE_NAME = "g2j-electro-v1";

  async function refreshOfflineCacheStatus() {
    if (!els.offlineCacheStatus || !els.btnOfflineCache) return;
    if (!("caches" in window)) {
      els.offlineCacheStatus.textContent = "Браузер не поддерживает офлайн-кэш (нужен HTTPS или локальный сервер).";
      els.btnOfflineCache.disabled = true;
      return;
    }
    try {
      const cache = await caches.open(IMG_CACHE_NAME);
      const keys = await cache.keys();
      const cachedCount = keys.length;
      const total = TOC.length || 41;
      if (cachedCount >= total) {
        els.offlineCacheStatus.textContent = `Все ${total} схем сохранены на телефоне — можно смотреть в гараже без интернета.`;
        els.btnOfflineCache.textContent = `Схемы сохранены офлайн (${cachedCount}/${total})`;
      } else if (cachedCount > 0) {
        els.offlineCacheStatus.textContent = `В кэше ${cachedCount} из ${total} схем. Нажмите, чтобы догрузить остальные заранее по Wi-Fi.`;
        els.btnOfflineCache.textContent = `Сохранить все ${total} схем (~33 МБ)`;
      } else {
        els.offlineCacheStatus.textContent = "Сохраните схемы заранее по Wi-Fi, чтобы всё открывалось без связи в гараже.";
        els.btnOfflineCache.textContent = `Сохранить все ${total} схем (~33 МБ)`;
      }
    } catch {
      els.offlineCacheStatus.textContent = "Офлайн-кэш доступен при открытии по HTTPS (GitHub Pages).";
    }
  }

  async function cacheAllForOffline() {
    if (!("caches" in window) || !els.btnOfflineCache) {
      toast("Офлайн-кэш недоступен в этом режиме");
      return;
    }
    const total = TOC.length;
    if (!total) return;
    els.btnOfflineCache.disabled = true;
    if (els.offlineCacheProgress) els.offlineCacheProgress.hidden = false;
    if (els.offlineCacheBar) els.offlineCacheBar.style.width = "2%";

    try {
      const shellCache = await caches.open(SHELL_CACHE_NAME);
      const shellUrls = ["./", "./index.html", "./manifest.json", "./assets/app.css", "./assets/app.js", "./assets/icon.svg", "./assets/symbols_legend.jpg", "./data/pdf_app_data.js"];
      for (const u of shellUrls) {
        try { await shellCache.add(u); } catch { /* ignore individual failures */ }
      }

      const imgCache = await caches.open(IMG_CACHE_NAME);
      let done = 0;
      let failed = 0;
      for (const pg of TOC) {
        const url = pg.image;
        try {
          const existing = await imgCache.match(url);
          if (!existing) {
            const resp = await fetch(url);
            if (resp.ok) await imgCache.put(url, resp);
            else failed++;
          }
        } catch {
          failed++;
        }
        done++;
        const pct = Math.round((done / total) * 100);
        if (els.offlineCacheBar) els.offlineCacheBar.style.width = pct + "%";
        if (els.offlineCacheStatus) els.offlineCacheStatus.textContent = `Сохранение схем: ${done} из ${total} (${pct}%)...`;
      }

      if (failed === 0) {
        toast("Все 41 схемы сохранены офлайн!");
      } else {
        toast(`Сохранено ${total - failed} из ${total} схем`);
      }
    } catch (err) {
      toast("Не удалось сохранить схемы в кэш");
    } finally {
      els.btnOfflineCache.disabled = false;
      if (els.offlineCacheProgress) els.offlineCacheProgress.hidden = true;
      refreshOfflineCacheStatus();
    }
  }

  function findNearestHitboxAtClientPoint(clientX, clientY, maxPx = 12) {
    const pt = clientToImageCoords(clientX, clientY);
    const maxImgDist = maxPx / Math.max(0.1, state.zoom);
    const items = getPageItems(state.pageId);
    let best = null;
    let bestDist = maxImgDist;
    for (const it of items) {
      if (!state.enabledTypes.has(it.type)) continue;
      const w = Math.max(12, it.w);
      const h = Math.max(12, it.h);
      const dx = pt.x < it.x ? it.x - pt.x : (pt.x > it.x + w ? pt.x - (it.x + w) : 0);
      const dy = pt.y < it.y ? it.y - pt.y : (pt.y > it.y + h ? pt.y - (it.y + h) : 0);
      const d = Math.hypot(dx, dy);
      if (d < bestDist) {
        bestDist = d;
        best = it;
      }
    }
    return best;
  }

  function bindTouchGestures() {
    let touchMode = null; // "pan" | "pinch"
    let touchMoved = false;
    let wasPinch = false;
    let startX = 0, startY = 0, startPanX = 0, startPanY = 0;
    let pinchDist0 = 1, pinchZoom0 = 1, pinchImgX = 0, pinchImgY = 0;
    let touchTarget = null;
    let lastEmptyTapTime = 0;
    let lastEmptyTapX = 0;
    let lastEmptyTapY = 0;

    function initPinch(t1, t2) {
      const rect = els.viewport.getBoundingClientRect();
      pinchDist0 = Math.max(10, Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY));
      const mx = (t1.clientX + t2.clientX) / 2 - rect.left;
      const my = (t1.clientY + t2.clientY) / 2 - rect.top;
      pinchZoom0 = state.zoom;
      pinchImgX = (mx - state.panX) / state.zoom;
      pinchImgY = (my - state.panY) / state.zoom;
      touchMode = "pinch";
      wasPinch = true;
      touchMoved = true;
    }

    els.viewport.addEventListener("touchstart", (e) => {
      if (state.devTool !== "view") return;
      lastTouchTime = Date.now();
      hideTooltip();
      if (e.touches.length === 1) {
        const t = e.touches[0];
        touchMode = "pan";
        touchMoved = false;
        wasPinch = false;
        startX = t.clientX;
        startY = t.clientY;
        startPanX = state.panX;
        startPanY = state.panY;
        touchTarget = e.target;
      } else if (e.touches.length === 2) {
        e.preventDefault();
        initPinch(e.touches[0], e.touches[1]);
      }
    }, { passive: false });

    els.viewport.addEventListener("touchmove", (e) => {
      lastTouchTime = Date.now();
      if (e.touches.length === 2) {
        e.preventDefault();
        if (touchMode !== "pinch") {
          initPinch(e.touches[0], e.touches[1]);
          return;
        }
        const t1 = e.touches[0];
        const t2 = e.touches[1];
        const rect = els.viewport.getBoundingClientRect();
        const dist = Math.max(10, Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY));
        const mx = (t1.clientX + t2.clientX) / 2 - rect.left;
        const my = (t1.clientY + t2.clientY) / 2 - rect.top;
        const newZoom = Math.max(0.1, Math.min(5, pinchZoom0 * (dist / pinchDist0)));
        state.zoom = newZoom;
        state.panX = mx - pinchImgX * newZoom;
        state.panY = my - pinchImgY * newZoom;
        applyTransform();
      } else if (e.touches.length === 1 && touchMode === "pan") {
        const t = e.touches[0];
        const dx = t.clientX - startX;
        const dy = t.clientY - startY;
        if (Math.hypot(dx, dy) > 8) {
          touchMoved = true;
        }
        if (touchMoved) {
          e.preventDefault();
          state.panX = startPanX + dx;
          state.panY = startPanY + dy;
          applyTransform();
        }
      }
    }, { passive: false });

    els.viewport.addEventListener("touchend", (e) => {
      lastTouchTime = Date.now();
      if (e.touches.length === 1 && touchMode === "pinch") {
        // Seamless transition from 2 fingers to 1 finger without jumping
        const t = e.touches[0];
        touchMode = "pan";
        startX = t.clientX;
        startY = t.clientY;
        startPanX = state.panX;
        startPanY = state.panY;
        return;
      }

      if (e.touches.length === 0) {
        const cleanTap = touchMode === "pan" && !touchMoved && !wasPinch;
        touchMode = null;

        if (!cleanTap) return;
        const t = e.changedTouches[0];
        if (!t) return;

        suppressClickUntil = Date.now() + 450;

        // 1. Check direct hitbox tap or nearby hitbox within small touch tolerance
        const hbEl = touchTarget && touchTarget.closest ? touchTarget.closest(".hitbox") : null;
        let tappedItem = hbEl ? getPageItems(state.pageId).find((x) => x.id === hbEl.dataset.id) : null;
        if (!tappedItem && HITBOX_MODES[state.hitboxModeIdx].key !== "hidden") {
          tappedItem = findNearestHitboxAtClientPoint(t.clientX, t.clientY, 12);
        }

        if (tappedItem) {
          if (tappedItem.type === "track_ref" && tappedItem.target_page) {
            if (isMobileLayout() && state.selectedItemId !== tappedItem.id) {
              selectItem(tappedItem);
              return;
            }
            pushNavHistory();
            toast(`Переход на стр. ${getPageMeta(tappedItem.target_page)?.book_page || tappedItem.target_page}, дорожка ${tappedItem.target_track || tappedItem.code}`);
            loadPage(tappedItem.target_page, { focusTrackX: tappedItem.target_x });
            return;
          }
          selectItem(tappedItem);
          return;
        }

        // 1b. Check tap on a highlighted wire
        const wireEl = touchTarget && touchTarget.closest ? touchTarget.closest(".wire-hit") : null;
        if (wireEl && wireEl.dataset.wireId) {
          const w = getPageWires(state.pageId).find((x) => x.id === wireEl.dataset.wireId);
          if (w) {
            const targetId = w.from_id === state.selectedItemId ? w.to_id : w.from_id;
            const target = getPageItems(state.pageId).find((x) => x.id === targetId);
            if (target) {
              selectItem(target);
              focusOnBox(target, 1.35);
              return;
            }
          }
        }

        // 2. Check double-tap on empty canvas for quick zoom toggle
        const now = Date.now();
        if (now - lastEmptyTapTime < 320 && Math.hypot(t.clientX - lastEmptyTapX, t.clientY - lastEmptyTapY) < 40) {
          lastEmptyTapTime = 0;
          const fit = getFitScale();
          if (state.zoom < fit * 1.4) {
            const targetZoom = Math.min(2.2, Math.max(fit * 2.5, 0.85));
            zoomAt(targetZoom / state.zoom, t.clientX, t.clientY);
          } else {
            fitToViewport();
          }
          return;
        }
        lastEmptyTapTime = now;
        lastEmptyTapX = t.clientX;
        lastEmptyTapY = t.clientY;

        // 3. Single tap on empty canvas dismisses selection/inspector
        if (state.selectedItemId) {
          selectItem(null);
        }
      }
    }, { passive: true });

    els.viewport.addEventListener("touchcancel", () => {
      touchMode = null;
      touchMoved = false;
      wasPinch = false;
    });
  }

  function bindEvents() {
    els.pageList.addEventListener("click", (e) => {
      const item = e.target.closest(".page-item");
      if (item) {
        loadPage(Number(item.dataset.page), { focusFirstMatch: Boolean(state.search) });
        if (isMobileLayout()) closeMobileSheets();
      }
    });

    els.globalSearch.addEventListener("input", (e) => {
      state.search = e.target.value.trim();
      els.clearSearchBtn.hidden = !state.search;
      renderSidebar();
      renderHitboxes();
    });
    els.clearSearchBtn.addEventListener("click", () => {
      els.globalSearch.value = "";
      state.search = "";
      els.clearSearchBtn.hidden = true;
      renderSidebar();
      renderHitboxes();
    });

    $("genFilters").addEventListener("click", (e) => {
      const btn = e.target.closest(".chip");
      if (!btn) return;
      state.genFilter = btn.dataset.gen;
      $("genFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      renderSidebar();
      savePrefs();
    });

    $("engineFilters").addEventListener("click", (e) => {
      const btn = e.target.closest(".chip");
      if (!btn) return;
      state.engFilter = btn.dataset.eng;
      $("engineFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
      renderSidebar();
      savePrefs();
    });

    $("typeFilters").addEventListener("change", (e) => {
      const cb = e.target;
      if (cb.checked) state.enabledTypes.add(cb.value);
      else state.enabledTypes.delete(cb.value);
      syncMobileTypeFilters();
      renderHitboxes();
      renderPageLegend();
    });

    if (els.mobileTypeFilters) {
      els.mobileTypeFilters.addEventListener("change", (e) => {
        const cb = e.target;
        if (!cb || cb.type !== "checkbox") return;
        if (cb.checked) state.enabledTypes.add(cb.value);
        else state.enabledTypes.delete(cb.value);
        syncDesktopTypeFilters();
        renderHitboxes();
        renderPageLegend();
      });
    }

    els.btnHitboxMode.addEventListener("click", () => setHitboxModeIdx(state.hitboxModeIdx + 1));
    els.btnWireMode.addEventListener("click", () => setWireModeIdx(state.wireModeIdx + 1));
    els.btnInvert.addEventListener("click", () => setInverted(!state.inverted));
    if (els.btnQuickInvert) els.btnQuickInvert.addEventListener("click", () => setInverted(!state.inverted));
    if (els.btnMobileInvert) els.btnMobileInvert.addEventListener("click", () => setInverted(!state.inverted));
    if (els.btnNavBack) els.btnNavBack.addEventListener("click", popNavHistory);

    if (els.mHitboxSeg) {
      els.mHitboxSeg.addEventListener("click", (e) => {
        const btn = e.target.closest(".mseg-btn");
        if (btn) setHitboxModeIdx(Number(btn.dataset.hbIdx));
      });
    }
    if (els.mWireSeg) {
      els.mWireSeg.addEventListener("click", (e) => {
        const btn = e.target.closest(".mseg-btn");
        if (btn) setWireModeIdx(Number(btn.dataset.wireIdx));
      });
    }

    const btnSymbolsModal = $("btnSymbolsModal");
    if (btnSymbolsModal) {
      btnSymbolsModal.addEventListener("click", openSymbolsLightbox);
    }
    if (els.btnMobileSymbols) {
      els.btnMobileSymbols.addEventListener("click", () => {
        closeMobileSheets();
        openSymbolsLightbox();
      });
    }

    // Mobile drawer / sheet controls
    if ($("btnMobileSchemes")) {
      $("btnMobileSchemes").addEventListener("click", () => openMobileSheet("schemes"));
    }
    if (els.topbarTitles) {
      els.topbarTitles.addEventListener("click", () => {
        if (isMobileLayout()) openMobileSheet("schemes");
      });
    }
    if ($("btnCloseSidebar")) $("btnCloseSidebar").addEventListener("click", closeMobileSheets);
    if ($("btnCloseRightPanel")) $("btnCloseRightPanel").addEventListener("click", closeMobileSheets);
    if ($("btnCloseViewSheet")) $("btnCloseViewSheet").addEventListener("click", closeMobileSheets);
    if (els.mobileBackdrop) els.mobileBackdrop.addEventListener("click", closeMobileSheets);

    if (els.mobileNav) {
      els.mobileNav.addEventListener("click", (e) => {
        const btn = e.target.closest(".mnav-btn");
        if (!btn) return;
        openMobileSheet(btn.dataset.mnav);
      });
    }

    if (els.btnOfflineCache) {
      els.btnOfflineCache.addEventListener("click", cacheAllForOffline);
    }

    // Mobile inspector card interactions
    if (els.mobileInspector) {
      els.mobileInspector.addEventListener("click", (e) => {
        if (e.target.closest("#btnCloseInspector")) {
          selectItem(null);
          return;
        }
        const jumpBtn = e.target.closest("[data-jump-page]");
        if (jumpBtn) {
          const targetPage = Number(jumpBtn.dataset.jumpPage);
          const targetX = jumpBtn.dataset.jumpX !== "" ? Number(jumpBtn.dataset.jumpX) : null;
          pushNavHistory();
          toast(`Переход на стр. ${getPageMeta(targetPage)?.book_page || targetPage}, дорожка ${jumpBtn.dataset.jumpTrack}`);
          loadPage(targetPage, { focusTrackX: targetX });
          return;
        }
        const wireRow = e.target.closest("[data-mi-target]");
        if (wireRow) {
          const target = getPageItems(state.pageId).find((x) => x.id === wireRow.dataset.miTarget);
          if (target) {
            selectItem(target);
            focusOnBox(target, 1.35);
          }
          return;
        }
        const refChip = e.target.closest("[data-ref-page]");
        if (refChip) {
          const targetPage = Number(refChip.dataset.refPage);
          pushNavHistory();
          loadPage(targetPage, { focusCode: refChip.dataset.refCode, focusType: refChip.dataset.refType });
        }
      });
    }

    $("btnPrevPage").addEventListener("click", () => navigateRelative(-1));
    $("btnNextPage").addEventListener("click", () => navigateRelative(1));
    $("btnZoomIn").addEventListener("click", () => {
      const r = els.viewport.getBoundingClientRect();
      zoomAt(1.25, r.left + r.width / 2, r.top + r.height / 2);
    });
    $("btnZoomOut").addEventListener("click", () => {
      const r = els.viewport.getBoundingClientRect();
      zoomAt(0.8, r.left + r.width / 2, r.top + r.height / 2);
    });
    $("btnFit").addEventListener("click", fitToViewport);
    if ($("btnResetZoom")) {
      $("btnResetZoom").addEventListener("click", () => {
        state.zoom = 1;
        const vw = els.viewport.clientWidth, vh = els.viewport.clientHeight;
        state.panX = (vw - state.imgW) / 2;
        state.panY = (vh - state.imgH) / 2;
        applyTransform();
      });
    }

    els.viewport.addEventListener("wheel", (e) => {
      e.preventDefault();
      zoomAt(e.deltaY < 0 ? 1.15 : 0.87, e.clientX, e.clientY);
    }, { passive: false });

    els.viewport.addEventListener("contextmenu", (e) => {
      if (state.devTool !== "view") e.preventDefault();
    });

    els.viewport.addEventListener("mousedown", (e) => {
      if (Date.now() - lastTouchTime < 700) return;
      const isForcePan = e.button === 1 || e.button === 2 || isSpaceHeld;
      if (!isForcePan && devHooks && devHooks.onViewportMouseDown && devHooks.onViewportMouseDown(e)) {
        return;
      }
      const wantPan = state.devTool === "view" || state.devTool === "wire" || isForcePan;
      if (wantPan) {
        isPanning = true;
        panMoved = false;
        els.viewport.classList.add("dragging");
        panStart = { x: e.clientX, y: e.clientY, px: state.panX, py: state.panY };
        hideTooltip();
      }
    });

    window.addEventListener("mousemove", (e) => {
      if (isPanning) {
        const dx = e.clientX - panStart.x;
        const dy = e.clientY - panStart.y;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) panMoved = true;
        state.panX = panStart.px + dx;
        state.panY = panStart.py + dy;
        applyTransform();
      } else if (devHooks && devHooks.onWindowMouseMove) {
        devHooks.onWindowMouseMove(e);
      }
    });

    window.addEventListener("mouseup", (e) => {
      if (isPanning) {
        const wasClick = !panMoved && e.button === 0;
        isPanning = false;
        panMoved = false;
        els.viewport.classList.remove("dragging");
        if (wasClick && devHooks && devHooks.onViewportEmptyClick) {
          devHooks.onViewportEmptyClick(e);
        }
      }
      if (devHooks && devHooks.onWindowMouseUp) {
        devHooks.onWindowMouseUp(e);
      }
    });

    bindTouchGestures();

    // Right panel tabs
    document.querySelectorAll(".rtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchRightTab(btn.dataset.rtab);
        if (isMobileLayout() && activeMobileSheet && activeMobileSheet !== "schemes" && activeMobileSheet !== "view") {
          activeMobileSheet = btn.dataset.rtab;
          updateMobileNavActive();
        }
      });
    });

    $("btnClearSelection").addEventListener("click", () => selectItem(null));
    els.wiresPanelBody.addEventListener("click", (e) => {
      const row = e.target.closest(".wire-row");
      if (!row) return;
      if (devHooks && devHooks.onWireRowClick && devHooks.onWireRowClick(row.dataset.wireId, e)) return;
      const target = getPageItems(state.pageId).find((x) => x.id === row.dataset.targetId);
      if (target) {
        if (isMobileLayout()) closeMobileSheets();
        selectItem(target);
        focusOnBox(target, 1.4);
      }
    });
    els.wiresPanelBody.addEventListener("dblclick", (e) => {
      const row = e.target.closest(".wire-row");
      if (!row) return;
      if (devHooks && devHooks.onWireRowDblClick && devHooks.onWireRowDblClick(row.dataset.wireId, e)) return;
    });

    els.pageElemFilter.addEventListener("input", (e) => {
      state.pageElemFilter = e.target.value;
      renderPageLegend();
    });

    els.elemList.addEventListener("mouseover", (e) => {
      if (isMobileLayout() || Date.now() - lastTouchTime < 700) return;
      const row = e.target.closest(".elem-row");
      if (!row) return;
      const key = row.dataset.key;
      document.querySelectorAll(".hitbox").forEach((hb) => {
        hb.classList.toggle("highlighted", hb.dataset.key === key || hb.dataset.key === state.lockedKey);
      });
    });
    els.elemList.addEventListener("mouseleave", () => {
      if (isMobileLayout()) return;
      document.querySelectorAll(".hitbox").forEach((hb) => {
        hb.classList.toggle("highlighted", hb.dataset.key === state.lockedKey);
      });
    });
    els.elemList.addEventListener("click", (e) => {
      const editBtn = e.target.closest(".elem-edit-btn");
      if (editBtn && devHooks && devHooks.onElemEditClick) {
        e.stopPropagation();
        const items = getPageItems(state.pageId);
        const selMatchesKey = state.selectedItemId &&
          items.find((it) => it.id === state.selectedItemId && `${it.type}:${it.code}` === editBtn.dataset.editKey);
        const target = selMatchesKey ||
          items.find((it) => it.id === editBtn.dataset.editId) ||
          items.find((it) => `${it.type}:${it.code}` === editBtn.dataset.editKey);
        if (target) devHooks.onElemEditClick(target);
        return;
      }
      const row = e.target.closest(".elem-row");
      if (!row) return;
      const target = getPageItems(state.pageId).find((it) => it.id === row.dataset.id) ||
        getPageItems(state.pageId).find((it) => `${it.type}:${it.code}` === row.dataset.key);
      if (target) {
        if (isMobileLayout()) closeMobileSheets();
        if (state.selectedItemId !== target.id) selectItem(target);
        focusOnBox(target, 1.4);
      }
    });

    if (els.harnessGroupSelect) {
      els.harnessGroupSelect.addEventListener("change", (e) => {
        state.harnessGroup = e.target.value;
        renderHarnessTab();
      });
    }
    if (els.harnessSearch) {
      els.harnessSearch.addEventListener("input", (e) => {
        state.harnessSearch = e.target.value;
        renderHarnessTab();
      });
    }
    if (els.harnessList) {
      els.harnessList.addEventListener("click", (e) => {
        const row = e.target.closest(".pin-row");
        if (!row) return;
        const targetPage = Number(row.dataset.page);
        if (targetPage !== state.pageId) pushNavHistory();
        if (isMobileLayout()) closeMobileSheets();
        loadPage(targetPage, { focusItemId: row.dataset.itemId });
      });
    }

    els.dictSearch.addEventListener("input", (e) => {
      state.dictSearch = e.target.value;
      renderDictTab();
    });

    const dictSubtabs = $("dictSubtabs");
    if (dictSubtabs) {
      dictSubtabs.addEventListener("click", (e) => {
        const btn = e.target.closest(".chip");
        if (!btn) return;
        state.dictMode = btn.dataset.dmode || "codes";
        dictSubtabs.querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b === btn));
        renderDictTab();
      });
    }

    window.addEventListener("keydown", (e) => {
      if (e.code === "Space") isSpaceHeld = true;
      if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || e.target.tagName === "TEXTAREA") return;
      if (devHooks && devHooks.onKeyDown && devHooks.onKeyDown(e)) return;
      if (e.key === "Escape") {
        if (activeMobileSheet) closeMobileSheets();
        else if (state.selectedItemId) selectItem(null);
      }
      else if (e.key === "ArrowLeft") navigateRelative(-1);
      else if (e.key === "ArrowRight") navigateRelative(1);
      else if (e.key === "0") fitToViewport();
      else if (e.key.toLowerCase() === "h") els.btnHitboxMode.click();
      else if (e.key.toLowerCase() === "w") els.btnWireMode.click();
      else if (e.key.toLowerCase() === "i") els.btnInvert.click();
    });
    window.addEventListener("keyup", (e) => {
      if (e.code === "Space") isSpaceHeld = false;
    });
    window.addEventListener("resize", () => {
      const w = window.innerWidth;
      if (Math.abs(w - lastResizeW) > 30) {
        lastResizeW = w;
        if (!isMobileLayout() && activeMobileSheet) closeMobileSheets();
        if (state.pageId) fitToViewport();
      }
    });
  }

  function registerServiceWorker() {
    if (document.body.dataset.mode === "dev") return;
    if (!("serviceWorker" in navigator)) return;
    if (location.protocol !== "https:" && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") return;
    navigator.serviceWorker.register("./sw.js").catch(() => {
      // Ignore registration failure on unsupported hosts
    });
  }

  window.G2App = {
    LEGEND, TOC, HITBOXES, TRACKS, WIRES, REVIEW,
    TYPE_COLORS, state, els,
    esc, toast, getPageMeta, getPageItems, setPageItems,
    getPageWires, setPageWires, isPageVerified, setReview,
    getEffectiveGen, setWireMode, updatePageSubtitle,
    resolveItem, buildCrossPageIndex, clientToImageCoords,
    renderSidebar, renderHitboxes, renderWires, renderPageLegend,
    renderWiresPanel, renderHarnessTab, renderDictTab,
    loadPage, selectItem, focusOnBox,
    registerDevHooks(hooks) {
      devHooks = hooks;
      if (state.pageId) renderPageLegend();
    }
  };

  function init() {
    const prefs = loadPrefs();
    if (prefs.genFilter && $("genFilters")?.querySelector(`[data-gen="${prefs.genFilter}"]`)) {
      state.genFilter = prefs.genFilter;
      $("genFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b.dataset.gen === state.genFilter));
    }
    if (prefs.engFilter && $("engineFilters")?.querySelector(`[data-eng="${prefs.engFilter}"]`)) {
      state.engFilter = prefs.engFilter;
      $("engineFilters").querySelectorAll(".chip").forEach((b) => b.classList.toggle("active", b.dataset.eng === state.engFilter));
    }
    if (prefs.pageId && getPageMeta(prefs.pageId)) {
      state.pageId = prefs.pageId;
    }

    buildCrossPageIndex();
    populateHarnessGroups();
    bindEvents();
    syncMobileTypeFilters();
    if (prefs.inverted) setInverted(true);
    renderSidebar();
    registerServiceWorker();
    if (state.pageId) {
      loadPage(state.pageId);
    } else {
      els.pageTitle.textContent = "Данные схем не загружены";
      els.pageSubtitle.textContent = "Запустите python tools/build_bundle.py";
    }
  }

  init();
})();
