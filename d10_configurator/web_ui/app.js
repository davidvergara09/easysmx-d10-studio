/* EasySMX D10 Studio Application Controller */
(function () {
  "use strict";

  const state = {
    catalog: null,
    profile: null,
    demo: false,
    connected: false,
    mode: "disconnected",
    usb_instances: [],
    dirty_ram: false,
    dirty_flash: false,
    verification: null,
    pendingForceFlash: false,
    calibration: null,
    calStepIdx: 0,
    calIdleCaptured: false,
    recording: null,
    event_seq: 0,
    telemSeq: -1,
    latestSample: null,
    selectedCtrl: "M1",
    editingMacroStepIdx: -1,
    rgbPhase: 0,
    imuEma: null,
    imuShown: null,
    lastFrameTime: performance.now(),
    rgbLiveDebounce: null,
    draftDebounce: null,
    draftSaveFailed: false,
    rumbleUntil: 0,
    busy: false,
    draggingCurve: null, // { stickKey, pointIdx }
    draggingWheel: false,
    backModeOverride: {},
    uiMode: "simple",
    profilesState: null,
    editingProfileId: null,
    editingProfileName: "",
    lastSnap: null,
  };

  // SVG control id (controller_svg.js data-ctrl) -> protocol ButtonSpec.key (server catalog).
  // Values MUST be exact catalog keys; tests/test_web_ui.py enforces this.
  const PREVIEW_TO_STD_KEY = {
    A: "A", B: "B", X: "X", Y: "Y",
    LB: "LB", RB: "RB", LT: "LT", RT: "RT",
    LS: "L3", RS: "R3",
    Select: "SELECT", Start: "START",
    D_UP: "DPAD_UP", D_DOWN: "DPAD_DOWN", D_LEFT: "DPAD_LEFT", D_RIGHT: "DPAD_RIGHT",
  };
  // Clickable in the diagram but not remappable by the D10 firmware.
  const NON_REMAPPABLE_CTRLS = { Home: "El botón Home no se puede reasignar en el firmware del D10" };

  let svgHome, svgBtn, svgRgb;

  // ---- Helpers ----
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  function safeInt(val, fallback) {
    if (typeof val === "number") return Number.isFinite(val) ? Math.trunc(val) : fallback;
    const s = String(val ?? "").trim();
    if (!s) return fallback;
    const n = Number(s);
    return Number.isFinite(n) ? Math.trunc(n) : fallback;
  }

  function updateRangeFill(inp) {
    if (!inp) return;
    const lo = Number(inp.min || 0), hi = Number(inp.max || 100), val = Number(inp.value || 0);
    const pct = hi > lo ? ((val - lo) / (hi - lo)) * 100 : 0;
    inp.style.setProperty("--pct", clamp(pct, 0, 100).toFixed(1) + "%");
  }

  function refreshAllRangeFills() {
    $$('input[type="range"]').forEach(updateRangeFill);
  }

  const tx = (key, vars) => window.D10I18n.tx(key, vars);

  const STUDIO_TOKEN =
    document.querySelector('meta[name="studio-token"]')?.getAttribute("content") || "";

  async function apiGet(url) {
    const res = await fetch(url, {
      cache: "no-store",
      headers: { "X-Studio-Token": STUDIO_TOKEN },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(tx(data.error || "Error de comunicación"));
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  async function apiPost(url, payload = {}) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Studio-Token": STUDIO_TOKEN,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(tx(data.error || "Error de comunicación"));
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function showToast(msg, kind = "info", action = null) {
    const box = document.createElement("div");
    box.className = "toast " + (kind === "err" ? "err" : kind === "ok" ? "ok" : "");
    box.textContent = tx(msg);
    if (action) {
      const b = document.createElement("button");
      b.className = "toast-action";
      b.textContent = tx(action.label);
      b.onclick = () => {
        box.remove();
        action.onClick();
      };
      box.appendChild(b);
    }
    $("#toastContainer").appendChild(box);
    setTimeout(() => box.remove(), action ? 8000 : 3400);
  }

  function btnSpecByCode(code) {
    return (state.catalog?.standard_buttons || []).find((b) => b.code === code);
  }

  function btnSpecByKey(key) {
    return (state.catalog?.standard_buttons || []).find((b) => b.key === key || b.short === key);
  }

  function markDirty() {
    state.dirty_ram = true;
    state.dirty_flash = true;
    updateSyncStatusUI();
    renderAllSummaries();
    clearTimeout(state.draftDebounce);
    state.draftDebounce = setTimeout(async () => {
      try {
        await apiPost("/api/draft", { profile: state.profile });
        state.draftSaveFailed = false;
      } catch (_err) {
        if (!state.draftSaveFailed) {
          state.draftSaveFailed = true;
          showToast("Aviso: no se pudo guardar el borrador local", "err");
        }
      }
    }, 150);
  }

  function setBusy(on, labelText) {
    state.busy = on;
    $("#btnApplyRam").disabled = on || !state.connected;
    $("#btnSaveFlash").disabled = on || !state.connected;
    $("#btnFactoryReset").disabled = on || !state.connected;
    if (on && labelText) {
      $("#syncText").textContent = labelText;
      $("#syncDot").className = "sync-dot ram";
    } else {
      updateSyncStatusUI();
    }
  }

  // ---- Navigation & Previews ----
  function switchTab(tabKey) {
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabKey));
    $$(".tab-view").forEach((v) => v.classList.toggle("active", v.id === "tab-" + tabKey));
  }

  function syncPreviewSides(side) {
    [svgHome, svgBtn].forEach((w) => w && w.setSide(side));
    $$("#homeSidePills .pill, #btnSidePills .pill").forEach((p) =>
      p.classList.toggle("active", p.dataset.side === side)
    );
  }

  function syncDockToggle(show) {
    $("#chkShowDock").checked = show;
    $("#rgbShowDockChk").checked = show;
    [svgHome, svgBtn, svgRgb].forEach((w) => w && w.setShowDock(show));
  }

  // ---- Connection Chrome ----
  function updateConnectionUI(snap) {
    state.demo = !!snap.demo;
    $("#demoBadge").classList.toggle("hidden", !state.demo);
    state.connected = !!snap.connected;
    state.mode = snap.mode || "disconnected";
    state.usb_instances = snap.usb_instances || [];
    state.event_seq = snap.event_seq || 0;

    const dot = $("#connDot");
    const title = $("#connTitle");
    const sub = $("#connSubtitle");
    const banner = $("#modeBanner");

    if (state.connected) {
      dot.className = "status-dot ok";
      title.textContent = tx("D-Input Conectado");
      sub.textContent = state.uiMode === "simple" ? tx("Listo para configurar") : tx("Interfaz MI_02 activa");
      banner.classList.add("hidden");
    } else if (state.mode === "xinput") {
      dot.className = "status-dot warn";
      title.textContent = tx("Modo X-Input");
      sub.textContent = tx("Esperando retorno a D-Input");
      $("#bannerTitle").textContent = tx("Mando detectado en modo X-Input (Xbox 360)");
      $("#bannerDesc").textContent =
        tx("En X-Input el firmware oculta el puerto HID. Tus cambios en pantalla se mantienen: cambia a D-Input (Select + Start 2s o switch trasero) y Studio reconectará automáticamente.");
      banner.classList.remove("hidden");
    } else {
      dot.className = "status-dot err";
      title.textContent = tx("Desconectado");
      sub.textContent = tx("Conecta tu EasySMX D10 por USB");
      $("#bannerTitle").textContent = tx("Mando no detectado en D-Input");
      $("#bannerDesc").textContent =
        tx(snap.error || "Conecta el EasySMX D10 por USB y cambia a D-Input para leer o guardar cambios (reconexión automática activa).");
      banner.classList.remove("hidden");
    }

    if (snap.info?.fw_label) $("#fwLabel").textContent = `Studio · ${snap.info.fw_label}`;
    const batt = snap.status?.battery_pct;
    $("#battPct").textContent = batt != null ? `${batt}%` : "--%";
    $("#battBar").style.width = batt != null ? `${batt}%` : "0%";

    $("#usbDiagBox").textContent = state.usb_instances.length
      ? tx("Modo detectado: {mode}", { mode: state.mode }) + "\n" + state.usb_instances.join("\n")
      : tx("Modo detectado: {mode}", { mode: state.mode }) + "\n" + tx("Ningún VID EasySMX D10 detectado.");

    $("#btnApplyRam").disabled = state.busy || !state.connected;
    $("#btnSaveFlash").disabled = state.busy || !state.connected;
    $("#btnFactoryReset").disabled = state.busy || !state.connected;
    renderOnboardingStatus();
    $("#btnHomeTestRumble").disabled = !state.connected;
    $("#btnExtrasRumble").disabled = !state.connected;
  }

  function updateSyncStatusUI() {
    if (state.busy) return;
    const dot = $("#syncDot");
    const txt = $("#syncText");
    const simple = state.uiMode === "simple";
    if (state.dirty_ram) {
      dot.className = "sync-dot pending";
      txt.textContent = simple ? tx("Tienes cambios sin guardar") : tx("Cambios pendientes de aplicar al mando");
    } else if (state.dirty_flash) {
      dot.className = "sync-dot ram";
      txt.textContent = simple
        ? tx("Probando: pulsa «Guardar en el mando» para conservarlo")
        : tx("Activo en RAM (pulsa Guardar en Flash para conservarlo al apagar)");
    } else {
      dot.className = "sync-dot";
      txt.textContent = simple ? tx("Guardado en el mando") : tx("Sincronizado con el mando");
    }
  }

  // ---- Back Buttons & Remaps ----
  function getBackSummary(code) {
    if (!state.profile) return tx("Libre");
    const keyStr = String(code);
    const mac = state.profile.macros?.[keyStr];
    if (mac && mac.steps && mac.steps.length > 0) {
      if (mac.steps.length === 1 && mac.steps[0].buttons.length > 1 && mac.steps[0].hold_ms <= 50) {
        const names = mac.steps[0].buttons.map((c) => btnSpecByCode(c)?.short || "?");
        return "→ " + names.join("+");
      }
      return tx("Macro ({n}p)", { n: mac.steps.length });
    }
    const dst = state.profile.remaps?.[keyStr] ?? code;
    if (dst === code) return tx("Libre");
    return "→ " + (btnSpecByCode(dst)?.short || "?");
  }

  function getBackMode(code) {
    const k = String(code);
    const mac = state.profile.macros?.[k];
    if (mac && mac.steps && mac.steps.length > 0) {
      const ov = state.backModeOverride[k];
      if (mac.steps.length === 1 && mac.steps[0].hold_ms <= 50 && (mac.steps[0].buttons.length > 1 || ov === "chord")) {
        return "chord";
      }
      return "macro";
    }
    if (state.backModeOverride[k]) return state.backModeOverride[k];
    const dst = state.profile.remaps?.[k] ?? code;
    return dst !== code ? "remap" : "off";
  }

  function renderButtonsEditor() {
    if (!state.profile || !state.catalog) return;
    const cid = state.selectedCtrl;
    const isBack = cid === "M1" || cid === "M2";

    [svgHome, svgBtn].forEach((w) => w && w.setSelected(cid));

    // Quick button pills under diagram (M2 left, M1 right matches flipped rear view)
    const quickHost = $("#quickButtonSelector");
    quickHost.innerHTML = "";
    [
      { id: "M2", lbl: tx("M2 (Tras. Izq)") },
      { id: "M1", lbl: tx("M1 (Tras. Der)") },
      ...state.catalog.standard_buttons.map((b) => ({ id: b.key, lbl: b.short, code: b.code })),
    ].forEach((item) => {
      const chip = document.createElement("button");
      const activeId = isBack ? cid : PREVIEW_TO_STD_KEY[cid] || cid;
      chip.className = "quick-sel-chip" + (activeId === item.id ? " active" : "");
      if (item.code && (state.profile.remaps[String(item.code)] ?? item.code) !== item.code) {
        chip.classList.add("modified");
      }
      chip.textContent = item.lbl;
      chip.onclick = () => {
        const targetPreviewId =
          Object.entries(PREVIEW_TO_STD_KEY).find(([, v]) => v === item.id)?.[0] || item.id;
        state.selectedCtrl = targetPreviewId;
        if (item.id === "M1" || item.id === "M2") syncPreviewSides("rear");
        else syncPreviewSides("front");
        renderButtonsEditor();
      };
      quickHost.appendChild(chip);
    });

    $("#backEditorSection").classList.toggle("hidden", !isBack);
    $("#stdEditorSection").classList.toggle("hidden", isBack);

    if (isBack) {
      const code = cid === "M1" ? 1 : 2;
      const keyStr = String(code);
      $("#editCtrlBadge").textContent = cid;
      $("#editCtrlTitle").textContent =
        cid === "M1" ? tx("Palanca Trasera M1 (Derecha al voltear)") : tx("Palanca Trasera M2 (Izquierda al voltear)");

      const mode = getBackMode(code);
      $$("#backModeSeg .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
      ["off", "remap", "chord", "macro"].forEach((m) =>
        $(`#backPanel${m.charAt(0).toUpperCase() + m.slice(1)}`).classList.toggle("hidden", m !== mode)
      );

      // Single Remap target grid
      const curTarget = state.profile.remaps[keyStr] ?? code;
      const singleGrid = $("#backSingleTargetGrid");
      singleGrid.innerHTML = "";
      state.catalog.standard_buttons.forEach((b) => {
        const btn = document.createElement("button");
        btn.className = "pad-key-btn" + (curTarget === b.code && mode === "remap" ? " selected" : "");
        btn.textContent = b.short;
        btn.title = tx(b.label);
        btn.onclick = () => {
          delete state.backModeOverride[keyStr];
          state.profile.remaps[keyStr] = b.code;
          state.profile.macros[keyStr] = { trigger_mode: 1, steps: [] };
          markDirty();
          renderButtonsEditor();
        };
        singleGrid.appendChild(btn);
      });

      // Chord grid
      const mac = state.profile.macros[keyStr] || { trigger_mode: 1, steps: [] };
      const chordSet = new Set(mac.steps?.[0]?.buttons || []);
      const chordGrid = $("#backChordGrid");
      chordGrid.innerHTML = "";
      state.catalog.standard_buttons.forEach((b) => {
        const btn = document.createElement("button");
        const on = mode === "chord" && chordSet.has(b.code);
        btn.className = "pad-key-btn" + (on ? " selected" : "");
        btn.textContent = b.short;
        btn.onclick = () => {
          state.backModeOverride[keyStr] = "chord";
          if (chordSet.has(b.code)) chordSet.delete(b.code);
          else chordSet.add(b.code);
          const list = Array.from(chordSet);
          state.profile.remaps[keyStr] = code;
          state.profile.macros[keyStr] = list.length
            ? { trigger_mode: 0, steps: [{ buttons: list, hold_ms: 30, wait_ms: 10 }] }
            : { trigger_mode: 0, steps: [] };
          markDirty();
          renderButtonsEditor();
        };
        chordGrid.appendChild(btn);
      });
      $("#chordSummaryLbl").textContent = chordSet.size
        ? tx("Combo: ") + Array.from(chordSet).map((c) => btnSpecByCode(c)?.short).join(" + ")
        : tx("Selecciona 2 o más botones simultáneos");

      // Macro trigger + list
      const trigSel = $("#macroTriggerSelect");
      trigSel.innerHTML = "";
      state.catalog.macro_trigger_modes.forEach((t) => {
        const opt = document.createElement("option");
        opt.value = t.id;
        opt.textContent = tx(t.label);
        opt.selected = (mac.trigger_mode ?? 1) === t.id;
        trigSel.appendChild(opt);
      });
      trigSel.onchange = () => {
        if (!state.profile.macros[keyStr]) state.profile.macros[keyStr] = { trigger_mode: 1, steps: [] };
        state.profile.macros[keyStr].trigger_mode = Number(trigSel.value);
        markDirty();
      };

      const stepList = $("#macroStepList");
      stepList.innerHTML = "";
      const steps = mac.steps || [];
      if (!steps.length) {
        stepList.innerHTML = `<div class="empty-hint">${tx('Sin pasos aún. Pulsa "+ Añadir paso" para grabar la secuencia.')}</div>`;
      } else {
        steps.forEach((st, idx) => {
          const row = document.createElement("div");
          row.className = "macro-step-row";
          const names = st.buttons.map((c) => btnSpecByCode(c)?.short || "?").join(" + ");
          row.innerHTML = `
            <div class="macro-step-info"><span>${idx + 1}. </span><strong>${names}</strong> · ${tx("Puls")} ${st.hold_ms}ms · ${tx("Esp")} ${st.wait_ms}ms</div>
            <div class="macro-step-btns">
              <button class="mini-icon-btn" data-act="up">↑</button>
              <button class="mini-icon-btn" data-act="dn">↓</button>
              <button class="mini-icon-btn" data-act="edit">${tx("Editar")}</button>
              <button class="mini-icon-btn" data-act="del">×</button>
            </div>`;
          row.querySelector('[data-act="up"]').onclick = () => moveMacroStep(code, idx, -1);
          row.querySelector('[data-act="dn"]').onclick = () => moveMacroStep(code, idx, 1);
          row.querySelector('[data-act="edit"]').onclick = () => openMacroModal(code, idx);
          row.querySelector('[data-act="del"]').onclick = () => {
            steps.splice(idx, 1);
            markDirty();
            renderButtonsEditor();
          };
          stepList.appendChild(row);
        });
      }
    } else {
      const stdKey = PREVIEW_TO_STD_KEY[cid] || cid;
      const spec = btnSpecByKey(stdKey);
      if (!spec) {
        // Never silently fall back to another button: that would edit the wrong remap.
        console.error("Control sin mapeo en el catálogo:", cid);
        state.selectedCtrl = "A";
        return renderButtonsEditor();
      }
      const srcStr = String(spec.code);
      const dstCode = state.profile.remaps[srcStr] ?? spec.code;

      $("#editCtrlBadge").textContent = spec.short;
      $("#editCtrlTitle").textContent = tx(spec.label);
      $("#stdRemapDesc").textContent = tx('Cuando pulses físicamente "{btn}", el mando emitirá:', { btn: spec.short });

      const stdGrid = $("#stdTargetGrid");
      stdGrid.innerHTML = "";
      state.catalog.standard_buttons.forEach((dst) => {
        const btn = document.createElement("button");
        btn.className = "pad-key-btn" + (dst.code === dstCode ? " selected" : "");
        btn.textContent = dst.short;
        btn.title = tx(dst.label);
        btn.onclick = () => {
          state.profile.remaps[srcStr] = dst.code;
          markDirty();
          renderButtonsEditor();
        };
        stdGrid.appendChild(btn);
      });
      $("#btnResetSingleBtn").onclick = () => {
        state.profile.remaps[srcStr] = spec.code;
        markDirty();
        renderButtonsEditor();
      };
    }

    // Active custom remaps summary pills
    const tagsHost = $("#activeRemapsTags");
    tagsHost.innerHTML = "";
    let changes = 0;
    state.catalog.standard_buttons.forEach((b) => {
      const dst = state.profile.remaps[String(b.code)] ?? b.code;
      if (dst !== b.code) {
        changes++;
        const pill = document.createElement("span");
        pill.className = "remap-pill";
        pill.textContent = `${b.short} → ${btnSpecByCode(dst)?.short || "?"}`;
        tagsHost.appendChild(pill);
      }
    });
    if (!changes) {
      tagsHost.innerHTML = `<span class="muted">${tx("Todos los botones frontales están en 1:1 original")}</span>`;
    }
  }

  function moveMacroStep(code, idx, delta) {
    const steps = state.profile.macros[String(code)].steps;
    const nxt = idx + delta;
    if (nxt < 0 || nxt >= steps.length) return;
    [steps[idx], steps[nxt]] = [steps[nxt], steps[idx]];
    markDirty();
    renderButtonsEditor();
  }

  function openMacroModal(backCode, editIdx = -1) {
    const keyStr = String(backCode);
    const mac = state.profile.macros[keyStr] || { trigger_mode: 1, steps: [] };
    if (editIdx < 0 && mac.steps.length >= 16) {
      showToast("Máximo 16 pasos por macro", "err");
      return;
    }
    state.editingMacroStepIdx = editIdx;
    const existing = editIdx >= 0 ? mac.steps[editIdx] : { buttons: [0xa0], hold_ms: 50, wait_ms: 50 };
    const chosen = new Set(existing.buttons);

    $("#macroModalTitle").textContent = editIdx >= 0 ? tx("Editar paso {n}", { n: editIdx + 1 }) : tx("Nuevo paso de macro");
    $("#macroHoldInput").value = Math.max(10, existing.hold_ms);
    $("#macroWaitInput").value = Math.max(10, existing.wait_ms);

    const grid = $("#macroStepBtnsGrid");
    grid.innerHTML = "";
    state.catalog.standard_buttons.forEach((b) => {
      const btn = document.createElement("button");
      btn.className = "pad-key-btn" + (chosen.has(b.code) ? " selected" : "");
      btn.textContent = b.short;
      btn.onclick = () => {
        if (chosen.has(b.code)) chosen.delete(b.code);
        else chosen.add(b.code);
        btn.classList.toggle("selected", chosen.has(b.code));
      };
      grid.appendChild(btn);
    });

    $("#btnSaveMacroStep").onclick = () => {
      if (!chosen.size) {
        showToast("Selecciona al menos un botón", "err");
        return;
      }
      const step = {
        buttons: Array.from(chosen),
        hold_ms: clamp(safeInt($("#macroHoldInput").value, 50), 10, 65000),
        wait_ms: clamp(safeInt($("#macroWaitInput").value, 50), 10, 65000),
      };
      delete state.backModeOverride[keyStr];
      if (!state.profile.macros[keyStr]) state.profile.macros[keyStr] = { trigger_mode: 1, steps: [] };
      if (state.editingMacroStepIdx >= 0) state.profile.macros[keyStr].steps[state.editingMacroStepIdx] = step;
      else state.profile.macros[keyStr].steps.push(step);
      state.profile.remaps[keyStr] = backCode;
      $("#macroModal").classList.add("hidden");
      markDirty();
      renderButtonsEditor();
    };
    $("#macroModal").classList.remove("hidden");
  }

  // ---- Sticks & Triggers ----
  const STICK_SLIDERS_DEF = [
    ["inner_deadzone", "Zona muerta int.", 0, 50, "%"],
    ["outer_limit", "Límite exterior", 50, 100, "%"],
    ["p1_x", "P1 Entrada", 5, 90, "%"],
    ["p1_y", "P1 Salida", 0, 100, "%"],
    ["p2_x", "P2 Entrada", 10, 95, "%"],
    ["p2_y", "P2 Salida", 5, 100, "%"],
  ];

  function buildStickSlidersOnce() {
    [
      ["left_stick", "#lsSliders"],
      ["right_stick", "#rsSliders"],
    ].forEach(([key, sel]) => {
      const host = $(sel);
      host.innerHTML = "";
      STICK_SLIDERS_DEF.forEach(([fld, lbl, lo, hi, sfx]) => {
        const row = document.createElement("div");
        row.className = fld.startsWith("p") ? "slider-row adv-only" : "slider-row";
        row.innerHTML = `<span data-i18n-key="${lbl}">${tx(lbl)}</span><input type="range" min="${lo}" max="${hi}" data-st="${key}" data-fld="${fld}"><span class="val-pill" id="${key}_${fld}_val">10${sfx}</span>`;
        const inp = row.querySelector("input");
        inp.addEventListener("input", () => {
          const val = clamp(safeInt(inp.value, lo), lo, hi);
          const cfg = state.profile[key];
          cfg[fld] = val;
          enforceStickConstraints(cfg, fld);
          syncStickControls(key);
          markDirty();
        });
        host.appendChild(row);
      });
    });

    // Attach interactive canvas curve drag for P1 and P2
    [
      ["left_stick", "#lsCurveCanvas"],
      ["right_stick", "#rsCurveCanvas"],
    ].forEach(([sKey, cSel]) => {
      const cv = $(cSel);
      const handleCoord = (ev) => {
        const r = cv.getBoundingClientRect();
        const sx = r.width > 0 ? cv.width / r.width : 1;
        const sy = r.height > 0 ? cv.height / r.height : 1;
        const cx = (ev.clientX - r.left) * sx;
        const cy = (ev.clientY - r.top) * sy;
        const pad = 16;
        const size = cv.width - pad * 2;
        const px = clamp(Math.round(((cx - pad) / size) * 100), 5, 95);
        const py = clamp(Math.round(((cv.height - pad - cy) / size) * 100), 0, 100);
        return { px, py };
      };
      cv.addEventListener("mousedown", (ev) => {
        const cfg = state.profile?.[sKey];
        if (!cfg) return;
        const { px, py } = handleCoord(ev);
        const d1 = Math.hypot(px - cfg.p1_x, py - cfg.p1_y);
        const d2 = Math.hypot(px - cfg.p2_x, py - cfg.p2_y);
        state.draggingCurve = { sKey, pt: d1 <= d2 ? 1 : 2 };
      });
      window.addEventListener("mousemove", (ev) => {
        if (!state.draggingCurve || state.draggingCurve.sKey !== sKey) return;
        const cfg = state.profile[sKey];
        const { px, py } = handleCoord(ev);
        if (state.draggingCurve.pt === 1) {
          cfg.p1_x = clamp(px, 5, Math.min(90, cfg.p2_x));
          cfg.p1_y = clamp(py, 0, 100);
        } else {
          cfg.p2_x = clamp(px, Math.max(10, cfg.p1_x), 95);
          cfg.p2_y = clamp(py, 5, 100);
        }
        syncStickControls(sKey);
        markDirty();
      });
      window.addEventListener("mouseup", () => {
        if (state.draggingCurve && state.draggingCurve.sKey === sKey) state.draggingCurve = null;
      });
    });
  }

  function enforceStickConstraints(cfg, changedFld) {
    const minOut = Math.max(cfg.inner_deadzone + 10, 50);
    if (cfg.outer_limit < minOut) cfg.outer_limit = minOut;
    if (changedFld === "p1_x" && cfg.p1_x > cfg.p2_x) cfg.p2_x = clamp(cfg.p1_x, 10, 95);
    if (changedFld === "p2_x" && cfg.p2_x < cfg.p1_x) cfg.p1_x = clamp(cfg.p2_x, 5, 90);
  }

  function syncStickControls(key) {
    const cfg = state.profile[key];
    STICK_SLIDERS_DEF.forEach(([fld, , , , sfx]) => {
      const inp = document.querySelector(`input[data-st="${key}"][data-fld="${fld}"]`);
      if (inp) inp.value = cfg[fld];
      const lbl = $(`#${key}_${fld}_val`);
      if (lbl) lbl.textContent = cfg[fld] + sfx;
    });
    if (key === "left_stick") {
      $("#lsInvX").checked = !!cfg.invert_x;
      $("#lsInvY").checked = !!cfg.invert_y;
    } else {
      $("#rsInvX").checked = !!cfg.invert_x;
      $("#rsInvY").checked = !!cfg.invert_y;
    }
    drawStickCurveCanvas(key);
    drawStickRingCanvas(key, state.latestSample);
    refreshAllRangeFills();
    const swapEl = $("#stickSwapModeRo");
    if (swapEl) {
      const sw = Number(state.profile.stick_swap_mode || 0);
      swapEl.textContent = sw ? tx("Intercambiado ({n}) · Solo lectura", { n: sw }) : tx("Estándar (0) · Solo lectura");
    }
  }

  function drawStickRingCanvas(key, sample) {
    const cfg = state.profile?.[key];
    if (!cfg) return;
    const cv = $(key === "left_stick" ? "#lsRingCanvas" : "#rsRingCanvas");
    const ctx = cv.getContext("2d");
    const W = cv.width, H = cv.height;
    const cx = W / 2, cy = H / 2, rFull = W * 0.42;
    ctx.clearRect(0, 0, W, H);

    // Outer travel boundary
    ctx.beginPath();
    ctx.arc(cx, cy, rFull, 0, Math.PI * 2);
    ctx.fillStyle = "#111927";
    ctx.fill();
    ctx.strokeStyle = "#334155";
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Active outer limit ring
    const rOut = (clamp(cfg.outer_limit, 50, 100) / 100) * rFull;
    ctx.beginPath();
    ctx.arc(cx, cy, rOut, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(37, 99, 235, 0.22)";
    ctx.fill();
    ctx.strokeStyle = "#3b82f6";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Inner deadzone circle
    const rDz = (clamp(cfg.inner_deadzone, 0, 50) / 100) * rFull;
    if (rDz > 1) {
      ctx.beginPath();
      ctx.arc(cx, cy, rDz, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(239, 68, 68, 0.24)";
      ctx.fill();
      ctx.strokeStyle = "#ef4444";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }

    // Crosshair
    ctx.strokeStyle = "rgba(148, 163, 184, 0.18)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx - rFull, cy); ctx.lineTo(cx + rFull, cy);
    ctx.moveTo(cx, cy - rFull); ctx.lineTo(cx, cy + rFull);
    ctx.stroke();

    // Live hardware telemetry vector dot inside ring!
    const ax = sample ? (key === "left_stick" ? sample.lx : sample.rx) : 128;
    const ay = sample ? (key === "left_stick" ? sample.ly : sample.ry) : 128;
    const dx = ((ax - 128) / 128) * rFull;
    const dy = ((ay - 128) / 128) * rFull;
    ctx.strokeStyle = "#00d4ff";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + dx, cy + dy); ctx.stroke();
    ctx.beginPath(); ctx.arc(cx + dx, cy + dy, 5, 0, Math.PI * 2);
    ctx.fillStyle = "#00d4ff"; ctx.fill();
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.stroke();
  }

  function drawStickCurveCanvas(key) {
    const cfg = state.profile?.[key];
    if (!cfg) return;
    const cv = $(key === "left_stick" ? "#lsCurveCanvas" : "#rsCurveCanvas");
    const ctx = cv.getContext("2d");
    const W = cv.width, H = cv.height, pad = 16, size = W - pad * 2;
    ctx.clearRect(0, 0, W, H);

    ctx.fillStyle = "#0d1420";
    ctx.fillRect(pad, pad, size, size);
    ctx.strokeStyle = "#29364a";
    ctx.lineWidth = 1;
    ctx.strokeRect(pad, pad, size, size);

    for (const s of [25, 50, 75]) {
      const o = pad + (s / 100) * size;
      ctx.beginPath(); ctx.moveTo(o, pad); ctx.lineTo(o, pad + size); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(pad, o); ctx.lineTo(pad + size, o); ctx.stroke();
    }
    // 1:1 diagonal guide
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = "#475569";
    ctx.beginPath(); ctx.moveTo(pad, pad + size); ctx.lineTo(pad + size, pad); ctx.stroke();
    ctx.setLineDash([]);

    const pts = [
      [0, 0],
      [cfg.p1_x, cfg.p1_y],
      [Math.max(cfg.p1_x, cfg.p2_x), cfg.p2_y],
      [100, 100],
    ].map(([px, py]) => [pad + (px / 100) * size, pad + size - (py / 100) * size]);

    // Gradient under curve
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    pts.slice(1).forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.lineTo(pad + size, pad + size);
    ctx.lineTo(pad, pad + size);
    ctx.closePath();
    ctx.fillStyle = "rgba(0, 212, 255, 0.14)";
    ctx.fill();

    // Curve line
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    pts.slice(1).forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.strokeStyle = "#00d4ff";
    ctx.lineWidth = 2.6;
    ctx.stroke();

    // Control handles P1 & P2
    pts.slice(1, 3).forEach(([x, y]) => {
      ctx.beginPath();
      ctx.arc(x, y, 5.5, 0, Math.PI * 2);
      ctx.fillStyle = "#2563eb";
      ctx.fill();
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2;
      ctx.stroke();
    });
  }

  function buildTriggerFieldsOnce() {
    [
      ["left_trigger", "#ltFields"],
      ["right_trigger", "#rtFields"],
    ].forEach(([key, sel]) => {
      const host = $(sel);
      host.innerHTML = "";
      [
        ["min_deadzone", "Min %", 0, 80],
        ["max_limit", "Max %", 20, 100],
        ["p1_x", "P1X", 0, 100],
        ["p1_y", "P1Y", 0, 100],
        ["p2_x", "P2X", 0, 100],
        ["p2_y", "P2Y", 0, 100],
      ].forEach(([fld, lbl, lo, hi]) => {
        const cell = document.createElement("div");
        cell.className = fld.startsWith("p") ? "trig-cell adv-only" : "trig-cell";
        cell.innerHTML = `<label>${lbl}</label><input type="number" class="num-input" min="${lo}" max="${hi}" data-tr="${key}" data-fld="${fld}" />`;
        const inp = cell.querySelector("input");
        inp.addEventListener("change", () => {
          const cfg = state.profile[key];
          cfg[fld] = clamp(safeInt(inp.value, cfg[fld] ?? lo), lo, hi);
          enforceTriggerConstraints(cfg, fld);
          syncTriggerControls();
          markDirty();
        });
        host.appendChild(cell);
      });
    });
  }

  function enforceTriggerConstraints(cfg, changedFld) {
    const minMax = Math.max(cfg.min_deadzone + 5, 20);
    if (cfg.max_limit < minMax) cfg.max_limit = clamp(minMax, 20, 100);
    if (changedFld === "p1_x" && cfg.p1_x > cfg.p2_x) cfg.p2_x = clamp(cfg.p1_x, 0, 100);
    if (changedFld === "p2_x" && cfg.p2_x < cfg.p1_x) cfg.p1_x = clamp(cfg.p2_x, 0, 100);
  }

  function syncTriggerControls() {
    ["left_trigger", "right_trigger"].forEach((key) => {
      const cfg = state.profile[key];
      Object.entries(cfg).forEach(([fld, val]) => {
        const inp = document.querySelector(`input[data-tr="${key}"][data-fld="${fld}"]`);
        if (inp) inp.value = val;
      });
    });
  }

  // ---- Color Wheel & RGB Studio ----
  function rgbToHsv(r, g, b) {
    r /= 255; g /= 255; b /= 255;
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
    let h = 0;
    if (d > 1e-5) {
      if (mx === r) h = ((g - b) / d) % 6;
      else if (mx === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h /= 6;
      if (h < 0) h += 1;
    }
    const s = mx === 0 ? 0 : d / mx;
    return [h, s, mx];
  }

  let _wheelBaseImgData = null;

  function drawColorWheelOnce() {
    const cv = $("#colorWheelCanvas");
    const ctx = cv.getContext("2d");
    const W = cv.width, H = cv.height;
    const cx = W / 2, cy = H / 2, rMax = W * 0.46;
    const imgData = ctx.createImageData(W, H);
    const data = imgData.data;

    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        const dx = x - cx, dy = y - cy;
        const dist = Math.hypot(dx, dy);
        const idx = (y * W + x) * 4;
        if (dist <= rMax) {
          let ang = Math.atan2(dy, dx) / (2 * Math.PI);
          if (ang < 0) ang += 1;
          const sat = clamp(dist / rMax, 0, 1);
          const [r, g, b] = globalThis.hsvToRgb(ang, sat, 1.0);
          const aa = dist > rMax - 1.5 ? clamp((rMax - dist) / 1.5, 0, 1) : 1;
          data[idx] = r; data[idx + 1] = g; data[idx + 2] = b; data[idx + 3] = Math.round(aa * 255);
        }
      }
    }
    _wheelBaseImgData = imgData;
    ctx.putImageData(imgData, 0, 0);

    const pickFromEvent = (ev) => {
      const rect = cv.getBoundingClientRect();
      const sx = rect.width > 0 ? cv.width / rect.width : 1;
      const sy = rect.height > 0 ? cv.height / rect.height : 1;
      const dx = (ev.clientX - rect.left) * sx - cx;
      const dy = (ev.clientY - rect.top) * sy - cy;
      let ang = Math.atan2(dy, dx) / (2 * Math.PI);
      if (ang < 0) ang += 1;
      const sat = clamp(Math.hypot(dx, dy) / rMax, 0, 1);
      const [r, g, b] = globalThis.hsvToRgb(ang, sat, 1.0);
      const rgb = state.profile.rgb;
      rgb.r = r; rgb.g = g; rgb.b = b;
      if (rgb.mode >= 2) rgb.mode = 0;
      onRgbEdited();
    };

    cv.addEventListener("mousedown", (ev) => { state.draggingWheel = true; pickFromEvent(ev); });
    window.addEventListener("mousemove", (ev) => { if (state.draggingWheel) pickFromEvent(ev); });
    window.addEventListener("mouseup", () => { state.draggingWheel = false; });
  }

  function drawColorWheelReticle(r, g, b) {
    if (!_wheelBaseImgData) return;
    const cv = $("#colorWheelCanvas");
    const ctx = cv.getContext("2d");
    const cx = cv.width / 2, cy = cv.height / 2, rMax = cv.width * 0.46;
    ctx.putImageData(_wheelBaseImgData, 0, 0);
    const [h, s] = rgbToHsv(r, g, b);
    const px = cx + Math.cos(h * 2 * Math.PI) * (s * rMax);
    const py = cy + Math.sin(h * 2 * Math.PI) * (s * rMax);
    ctx.beginPath(); ctx.arc(px, py, 7, 0, Math.PI * 2);
    ctx.fillStyle = `rgb(${r},${g},${b})`; ctx.fill();
    ctx.strokeStyle = "#fff"; ctx.lineWidth = 2.2; ctx.stroke();
    ctx.beginPath(); ctx.arc(px, py, 8.5, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(0,0,0,0.55)"; ctx.lineWidth = 1; ctx.stroke();
  }

  function buildRgbSwatches() {
    const host = $("#rgbPresetSwatches");
    host.innerHTML = "";
    (state.catalog?.rgb_presets || []).forEach((p) => {
      const btn = document.createElement("button");
      btn.className = "swatch-dot";
      btn.title = tx(p.name);
      btn.style.background = `rgb(${p.r}, ${p.g}, ${p.b})`;
      btn.onclick = () => {
        const rgb = state.profile.rgb;
        rgb.r = p.r; rgb.g = p.g; rgb.b = p.b;
        if (rgb.mode >= 2) rgb.mode = 0;
        onRgbEdited();
      };
      host.appendChild(btn);
    });
  }

  function syncRgbControls() {
    const rgb = state.profile.rgb;
    $("#rgbEnabledChk").checked = !!rgb.enabled;
    $$("#rgbModesGrid .mode-tile").forEach((t) =>
      t.classList.toggle("active", Number(t.dataset.rmode) === rgb.mode)
    );
    $("#rgbBrightRange").value = rgb.brightness;
    $("#rgbBrightVal").textContent = `${rgb.brightness}%`;
    $("#rgbSpeedRange").value = rgb.speed;
    $("#rgbSpeedVal").textContent = `${rgb.speed}%`;
    const hx =
      "#" +
      [rgb.r, rgb.g, rgb.b].map((c) => clamp(c, 0, 255).toString(16).padStart(2, "0")).join("").toUpperCase();
    $("#rgbHexText").textContent = hx;
    $("#rgbNumsText").textContent = `R ${rgb.r} · G ${rgb.g} · B ${rgb.b}`;
    $("#rgbSwatchLg").style.background = hx;
    drawColorWheelReticle(rgb.r, rgb.g, rgb.b);
    refreshAllRangeFills();
  }

  function onRgbEdited() {
    syncRgbControls();
    markDirty();
    if ($("#rgbLiveRamChk").checked && state.connected) {
      clearTimeout(state.rgbLiveDebounce);
      state.rgbLiveDebounce = setTimeout(() => {
        apiPost("/api/preview_rgb", state.profile.rgb).catch(() => {});
      }, 105);
    }
  }

  // ---- Extras (Rumble, Turbo, IMU) ----
  const TURBO_SPEEDS = [[6, "Lento (6 Hz)"], [12, "Normal (12 Hz)"], [20, "Rápido (20 Hz)"], [30, "Muy rápido (30 Hz)"]];
  function nearestTurboSpeed(hz) {
    return TURBO_SPEEDS.reduce((best, [v]) => (Math.abs(v - hz) < Math.abs(best - hz) ? v : best), TURBO_SPEEDS[0][0]);
  }

  function buildTurboControlsOnce() {
    const host = $("#turboList");
    host.innerHTML = "";
    const modes = state.catalog?.turbo_modes || [];
    (state.catalog?.turbo_buttons || []).forEach((code) => {
      const spec = btnSpecByCode(code);
      const row = document.createElement("div");
      row.className = "turbo-row";
      row.innerHTML = `
        <span class="turbo-key">${spec?.short || code}</span>
        <select class="select-input" data-tb="${code}" data-fld="mode"></select>
        <select class="select-input turbo-speed simple-only" data-tb="${code}" data-fld="speed"></select>
        <input type="number" class="num-input adv-only" min="1" max="50" data-tb="${code}" data-fld="rate_hz" title="Hz" />`;
      const sel = row.querySelector('select[data-fld="mode"]');
      const speedSel = row.querySelector('select[data-fld="speed"]');
      TURBO_SPEEDS.forEach(([hz, lbl]) => {
        const o = document.createElement("option");
        o.value = hz; o.textContent = tx(lbl); o.dataset.i18nKey = lbl;
        speedSel.appendChild(o);
      });
      speedSel.onchange = () => {
        if (!state.profile.turbos[String(code)]) state.profile.turbos[String(code)] = { mode: 2, rate_hz: 12 };
        state.profile.turbos[String(code)].rate_hz = Number(speedSel.value);
        rate.value = speedSel.value;
        markDirty();
      };
      modes.forEach((m) => {
        const o = document.createElement("option");
        o.value = m.id; o.textContent = tx(m.label); o.dataset.i18nKey = m.label;
        sel.appendChild(o);
      });
      const rate = row.querySelector("input");
      sel.onchange = () => {
        if (!state.profile.turbos[String(code)]) state.profile.turbos[String(code)] = { mode: 2, rate_hz: 12 };
        state.profile.turbos[String(code)].mode = Number(sel.value);
        markDirty();
      };
      rate.onchange = () => {
        if (!state.profile.turbos[String(code)]) state.profile.turbos[String(code)] = { mode: 2, rate_hz: 12 };
        const val = clamp(safeInt(rate.value, state.profile.turbos[String(code)].rate_hz || 12), 1, 50);
        rate.value = String(val);
        speedSel.value = String(nearestTurboSpeed(val));
        state.profile.turbos[String(code)].rate_hz = val;
        markDirty();
      };
      host.appendChild(row);
    });
  }

  function buildImuBarsOnce() {
    const host = $("#imuBarsList");
    host.innerHTML = "";
    ["AX", "AY", "AZ", "GX", "GY", "GZ"].forEach((lbl, idx) => {
      const row = document.createElement("div");
      row.className = "imu-bar-row";
      row.innerHTML = `<span>${lbl}</span><div class="imu-track"><div class="imu-fill" id="imuFill_${idx}" style="left:50%;width:0%"></div></div><span id="imuNum_${idx}">0</span>`;
      host.appendChild(row);
    });
  }

  function renderImuVisuals(imu) {
    if (!imu || imu.length < 6) return;
    if (!state.imuEma) {
      state.imuEma = imu.slice(0, 6);
      state.imuShown = imu.slice(0, 6).map((v) => Math.round(v));
    }
    for (let i = 0; i < 6; i++) {
      const raw = imu[i];
      const ema = state.imuEma[i] * 0.72 + raw * 0.28;
      state.imuEma[i] = ema;
      const stepThr = i < 3 ? 42 : 6;
      if (Math.abs(ema - state.imuShown[i]) >= stepThr) {
        state.imuShown[i] = Math.round(ema);
      }
      const shown = state.imuShown[i];
      // D10 calibrated scales: Accel +-4096/g, Gyro +-2000 LSB (gate resting gyro bias noise)
      const scale = i < 3 ? 4096 : 2000;
      const barVal = i >= 3 && Math.abs(ema) <= 20 ? 0 : ema;
      const norm = clamp(barVal / scale, -1, 1);
      const fill = $(`#imuFill_${i}`);
      const num = $(`#imuNum_${i}`);
      if (norm >= 0) {
        fill.style.left = "50%";
        fill.style.width = (norm * 50).toFixed(1) + "%";
        fill.style.background = i < 3 ? "#00d4ff" : "#60a5fa";
      } else {
        fill.style.left = (50 + norm * 50).toFixed(1) + "%";
        fill.style.width = (-norm * 50).toFixed(1) + "%";
        fill.style.background = i < 3 ? "#f59e0b" : "#a78bfa";
      }
      num.textContent = (shown >= 0 ? "+" : "") + shown;
    }

    // Horizon tilt bubble canvas calibrated to +-4096 (~1g)
    const cv = $("#imuHorizonCanvas");
    const ctx = cv.getContext("2d");
    const W = cv.width, H = cv.height, cx = W / 2, cy = H / 2, R = W * 0.42;
    ctx.clearRect(0, 0, W, H);
    ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.fillStyle = "#0a0f18"; ctx.fill();
    ctx.strokeStyle = "#334155"; ctx.lineWidth = 1.5; ctx.stroke();
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.35, 0, Math.PI * 2);
    ctx.strokeStyle = "#1e293b"; ctx.stroke();
    const ax = state.imuEma ? state.imuEma[0] : imu[0];
    const ay = state.imuEma ? state.imuEma[1] : imu[1];
    const tiltX = clamp(-ax / 4096, -1, 1) * (R * 0.78);
    const tiltY = clamp(-ay / 4096, -1, 1) * (R * 0.78);
    ctx.beginPath(); ctx.arc(cx + tiltX, cy + tiltY, 8, 0, Math.PI * 2);
    ctx.fillStyle = "#00d4ff"; ctx.fill();
  }

  function syncExtrasControls() {
    $("#vibLeftRange").value = state.profile.rumble.left;
    $("#vibLeftVal").textContent = `${state.profile.rumble.left}%`;
    $("#vibRightRange").value = state.profile.rumble.right;
    $("#vibRightVal").textContent = `${state.profile.rumble.right}%`;
    (state.catalog?.turbo_buttons || []).forEach((code) => {
      const t = state.profile.turbos[String(code)] || { mode: 2, rate_hz: 12 };
      const sel = document.querySelector(`select[data-tb="${code}"][data-fld="mode"]`);
      const rate = document.querySelector(`input[data-tb="${code}"]`);
      const speedSel = document.querySelector(`select[data-tb="${code}"][data-fld="speed"]`);
      if (speedSel) speedSel.value = String(nearestTurboSpeed(t.rate_hz));
      if (sel) sel.value = String(t.mode);
      if (rate) rate.value = String(t.rate_hz);
    });
    const gyroEl = $("#gyroRawRo");
    if (gyroEl) {
      const bytes = Array.isArray(state.profile.gyro_raw) ? state.profile.gyro_raw : [];
      gyroEl.textContent = bytes.length
        ? tx("gyro_raw (Solo lectura): ") + bytes.map((b) => b.toString(16).padStart(2, "0").toUpperCase()).join(" ")
        : tx("gyro_raw (Solo lectura): sin datos");
    }
  }

  function renderAllSummaries() {
    if (!state.profile) return;
    const s1 = getBackSummary(1);
    const s2 = getBackSummary(2);
    [svgHome, svgBtn, svgRgb].forEach((w) => w && w.setBackCallouts(`M1 ${s1}`, `M2 ${s2}`));

    $("#qcBackSummary").textContent = `M1 ${s1} · M2 ${s2}`;
    let remCount = 0;
    Object.entries(state.profile.remaps || {}).forEach(([k, v]) => {
      const c = Number(k);
      if (c > 2 && c !== v) remCount++;
    });
    $("#qcRemapCount").textContent = remCount ? tx("{n} botones reasignados", { n: remCount }) : tx("Mapeo estándar activo");

    const rgb = state.profile.rgb;
    const modeName = (state.catalog?.rgb_modes || []).find((m) => m.id === rgb.mode)?.label || "RGB";
    $("#qcRgbSummary").textContent = rgb.enabled ? `${tx(modeName).split(" (")[0]} · ${rgb.brightness}%` : tx("Apagado");
    $("#qcRgbSub").textContent = tx("Velocidad: {n}%", { n: rgb.speed });
    $("#qcRgbDot").style.background = rgb.enabled
      ? (rgb.mode === 2 ? "conic-gradient(red, yellow, lime, cyan, blue, magenta, red)" : `rgb(${rgb.r},${rgb.g},${rgb.b})`)
      : "#334155";

    const ls = state.profile.left_stick, rs = state.profile.right_stick;
    $("#qcStickSummary").textContent = tx("Zona muerta {l}% / {r}%", { l: ls.inner_deadzone, r: rs.inner_deadzone });
    $("#qcTrigSummary").textContent = `LT ${state.profile.left_trigger.min_deadzone}–${state.profile.left_trigger.max_limit}% · RT ${state.profile.right_trigger.min_deadzone}–${state.profile.right_trigger.max_limit}%`;
    $("#qcRumbleSummary").textContent = tx("Izq. {l}% · Der. {r}%", { l: state.profile.rumble.left, r: state.profile.rumble.right });
  }

  function renderVerificationUI(ver, forceOption = false, expandBanner = false) {
    const badge = $("#verifyBadge");
    const banner = $("#verifyDetailsBanner");
    const list = $("#verifyDiffsList");
    const btnForce = $("#btnForceSaveFlash");
    state.verification = ver || null;
    state.pendingForceFlash = !!forceOption;

    if (!ver) {
      badge.classList.add("hidden");
      banner.classList.add("hidden");
      return;
    }
    badge.classList.remove("hidden");
    const diffs = Array.isArray(ver.diffs) ? ver.diffs : [];
    if (ver.ok === true) {
      badge.className = "verify-badge ok";
      badge.textContent = tx("Verificado ✔");
    } else if (ver.ok === false) {
      badge.className = "verify-badge warn";
      badge.textContent = tx("Diferencias detectadas ({n})", { n: diffs.length });
    } else {
      badge.className = "verify-badge muted";
      badge.textContent = tx("Sin comprobar");
    }

    $("#verifyBannerTitle").textContent =
      ver.ok === false
        ? tx("Diferencias detectadas tras verificar ({n})", { n: diffs.length })
        : ver.ok === null
          ? tx("Advertencia de verificación: {e}", { e: tx(ver.error || "No se pudo releer") })
          : tx("Verificación completada sin diferencias");

    btnForce.classList.toggle("hidden", !forceOption);
    list.innerHTML = "";
    if (!diffs.length) {
      const p = document.createElement("div");
      p.className = "muted";
      p.textContent = tx(ver.error || "Todos los parámetros comparables coinciden con el mando.");
      list.appendChild(p);
    } else {
      diffs.forEach((d) => {
        const row = document.createElement("div");
        row.className = "verify-diff-row";
        const c1 = document.createElement("code");
        c1.textContent = `${d.section}.${d.field}`;
        const c2 = document.createElement("span");
        c2.textContent = tx("Esperado: {v}", { v: JSON.stringify(d.expected) });
        const c3 = document.createElement("span");
        c3.textContent = tx("Leído: {v}", { v: JSON.stringify(d.actual) });
        const c4 = document.createElement("span");
        c4.className = "muted";
        c4.textContent = d.section;
        row.append(c1, c2, c3, c4);
        list.appendChild(row);
      });
    }
    if (Array.isArray(ver.skipped) && ver.skipped.length) {
      const sk = document.createElement("div");
      sk.className = "verify-skipped-note";
      sk.textContent = tx("Campos omitidos en comparación: {v}", { v: ver.skipped.join(", ") });
      list.appendChild(sk);
    }
    if (expandBanner) {
      banner.classList.remove("hidden");
    }
  }

  function syncMacroRecorderControls() {
    const cal = state.calibration;
    const rec = state.recording;
    const hint = $("#macroCalHint");
    const recBtn = $("#btnRecordMacro");
    if (!hint || !recBtn) return;

    const isRec = !!(rec && rec.active);
    const calValid = !!(cal && cal.valid);
    if (isRec) {
      const elapsed = Number(rec.elapsed_s || 0).toFixed(1);
      const maxS = Number(rec.max_seconds || 30);
      recBtn.textContent = tx("Detener grabación ({e}s / {m}s)", { e: elapsed, m: maxS });
      recBtn.classList.add("macro-rec-active");
      recBtn.disabled = false;
    } else {
      recBtn.textContent = tx("Grabar macro");
      recBtn.classList.remove("macro-rec-active");
      recBtn.disabled = !state.connected || !calValid;
    }

    if (calValid) {
      const warnSuffix =
        Array.isArray(cal.warnings) && cal.warnings.length
          ? ` · ${tx("Aviso:")} ${cal.warnings.map((w) => tx(w)).join(" ")}`
          : "";
      hint.textContent = tx("Calibración lista ({a}/{b} botones)", { a: cal.calibrated_count, b: cal.total_count }) + warnSuffix;
    } else {
      hint.textContent = tx(cal?.reason || "Sin calibrar: pulsa «Calibrar botones» antes de grabar.");
    }
    if (rec?.last_result) {
      renderRecordingQualityUI(rec.last_result);
    }
  }

  function renderRecordingQualityUI(res) {
    const el = $("#macroQualityStats");
    if (!el) return;
    const q = res?.quality || (res && "sample_rate_hz" in res ? res : null);
    if (!q || !q.sample_count) {
      el.classList.add("hidden");
      return;
    }
    const baseTxt =
      tx("Muestreo: {a} muestras/s · Máx. intervalo: {b} ms · Huecos (>20 ms): {c}", { a: q.sample_rate_hz, b: q.max_gap_ms, c: q.gap_count });
    el.textContent = q.warning ? `${baseTxt} — ${tx(q.warning)}` : baseTxt;
    el.classList.toggle("warn", !!(q.has_gaps || q.warning));
    el.classList.remove("hidden");
  }

  function applyRecordingResultToDraft(res) {
    if (!res || !Array.isArray(res.steps)) return;
    const code = Number(res.back_btn || (state.selectedCtrl === "M2" ? 2 : 1));
    const keyStr = String(code);
    delete state.backModeOverride[keyStr];
    if (!state.profile.macros[keyStr]) {
      state.profile.macros[keyStr] = { button_code: code, trigger_mode: 1, steps: [] };
    }
    state.profile.macros[keyStr].button_code = code;
    state.profile.macros[keyStr].steps = res.steps;
    state.profile.remaps[keyStr] = code;
    state.selectedCtrl = code === 2 ? "M2" : "M1";
    renderRecordingQualityUI(res);
    markDirty();
    renderButtonsEditor();
    if (res.steps.length) {
      showToast(
        res.warning || tx("Macro grabado en borrador ({n} pasos). Revisa tiempos antes de aplicar.", { n: res.steps.length }),
        res.truncated || res.quality_warning ? "info" : "ok"
      );
    } else {
      showToast(res.warning || "No se detectaron pulsaciones calibradas durante la grabación.", "info");
    }
  }

  function renderCalibrationModal() {
    const cal = state.calibration;
    const buttons = cal?.buttons || [];
    const grid = $("#calChipsGrid");
    const prog = $("#calStepProgress");
    const prompt = $("#calStepPrompt");
    const btnFinish = $("#btnCalFinish");
    if (!buttons.length) return;

    state.calStepIdx = clamp(state.calStepIdx, 0, buttons.length - 1);
    const cur = buttons[state.calStepIdx];
    const boundCount = buttons.filter((b) => b.bound).length;
    prog.textContent = tx("Paso {a} / {b} · Calibrados: {c}", { a: state.calStepIdx + 1, b: buttons.length, c: boundCount });

    if (!state.calIdleCaptured) {
      prompt.textContent = tx("1. Suelta todos los botones y pulsa «1. Capturar reposo».");
    } else {
      prompt.textContent = tx("2. Mantén pulsado «{btn}» y pulsa «2. Capturar botón» (o «Omitir»).", { btn: tx(cur.label) });
    }

    grid.innerHTML = "";
    buttons.forEach((b, idx) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "cal-chip";
      if (idx === state.calStepIdx) chip.classList.add("current");
      if (b.bound) chip.classList.add("bound");
      else if (b.skipped) chip.classList.add("skipped");
      chip.textContent = `${b.short}${b.bound ? " ✔" : b.skipped ? " ⏭" : ""}`;
      chip.title = tx(b.label);
      chip.onclick = () => {
        state.calStepIdx = idx;
        $("#calErrorMsg").classList.add("hidden");
        renderCalibrationModal();
      };
      grid.appendChild(chip);
    });

    $("#btnCalCaptureStep").disabled = !state.calIdleCaptured;
    $("#btnCalSkipStep").disabled = !state.calIdleCaptured;
    btnFinish.classList.toggle("hidden", boundCount === 0);
  }

  function loadSnapshotToUI(snap, reloadProfile = true) {
    state.lastSnap = snap;
    if (snap.settings) applySettingsToUI(snap.settings);
    if (snap.update) renderUpdateUI(snap.update);
    if (snap.app_version) $("#appVersionLbl").textContent = "v" + snap.app_version;
    if (snap.catalog) {
      const firstInit = !state.catalog;
      state.catalog = snap.catalog;
      if (firstInit) {
        buildStickSlidersOnce();
        buildTriggerFieldsOnce();
        buildRgbSwatches();
        buildTurboControlsOnce();
        buildImuBarsOnce();
      }
    }
    if (reloadProfile && snap.profile) {
      state.backModeOverride = {};
      state.profile = snap.profile;
      state.dirty_ram = !!snap.dirty_ram;
      state.dirty_flash = !!snap.dirty_flash;
      renderButtonsEditor();
      syncStickControls("left_stick");
      syncStickControls("right_stick");
      syncTriggerControls();
      syncRgbControls();
      syncExtrasControls();
      renderAllSummaries();
    }
    if ("calibration" in snap) state.calibration = snap.calibration;
    if ("recording" in snap) state.recording = snap.recording;
    updateConnectionUI(snap);
    updateSyncStatusUI();
    syncMacroRecorderControls();
    if ("verification" in snap) {
      renderVerificationUI(
        snap.verification,
        false,
        snap.verification?.ok === false
      );
    }
  }

  // ---- Animation & 60 FPS Telemetry Loop ----
  function renderLiveTelemetry(s) {
    [svgHome, svgBtn, svgRgb].forEach((w) => w && w.applyTelemetry(s));
    $("#liveLsVal").textContent = `${s.lx}, ${s.ly}`;
    $("#liveRsVal").textContent = `${s.rx}, ${s.ry}`;
    $("#liveLtVal").textContent = s.lt;
    $("#liveRtVal").textContent = s.rt;
    $("#liveLtBar").style.width = ((s.lt / 255) * 100).toFixed(1) + "%";
    $("#liveRtBar").style.width = ((s.rt / 255) * 100).toFixed(1) + "%";
    $("#ltLiveReadout").textContent = `${s.lt} / 255`;
    $("#rtLiveReadout").textContent = `${s.rt} / 255`;
    $("#ltTabFill").style.width = ((s.lt / 255) * 100).toFixed(1) + "%";
    $("#rtTabFill").style.width = ((s.rt / 255) * 100).toFixed(1) + "%";

    const pressed = [];
    if (s.b4 & 0x10) pressed.push("A");
    if (s.b4 & 0x20) pressed.push("B");
    if (s.b4 & 0x40) pressed.push("X");
    if (s.b4 & 0x80) pressed.push("Y");
    if (s.b5 & 0x01) pressed.push("LB");
    if (s.b5 & 0x02) pressed.push("RB");
    if (s.b5 & 0x04) pressed.push("LT");
    if (s.b5 & 0x08) pressed.push("RT");
    if (s.b5 & 0x10) pressed.push("L3");
    if (s.b5 & 0x20) pressed.push("R3");
    if (s.b5 & 0x40) pressed.push("↑");
    if (s.b5 & 0x80) pressed.push("↓");
    if (s.b6 & 0x01) pressed.push("←");
    if (s.b6 & 0x02) pressed.push("→");
    $("#liveBtnsSummary").textContent = pressed.length ? pressed.join(" + ") : tx("En reposo");

    if ($("#tab-sticks").classList.contains("active")) {
      drawStickRingCanvas("left_stick", s);
      drawStickRingCanvas("right_stick", s);
    }
    if ($("#tab-extras").classList.contains("active")) {
      renderImuVisuals(s.imu);
    }
  }

  function startAnimationAndTelemetry() {
    let pollInFlight = false;

    function tickAnim(now) {
      const dt = Math.min(0.1, (now - state.lastFrameTime) / 1000);
      state.lastFrameTime = now;

      if (state.profile?.rgb) {
        const rgb = state.profile.rgb;
        if (rgb.enabled && rgb.mode >= 1) {
          const cycleSec = window.rgbCycleSeconds ? window.rgbCycleSeconds(rgb.mode, rgb.speed) : 12.0;
          if (cycleSec > 0) {
            state.rgbPhase = (state.rgbPhase + ((2 * Math.PI * dt) / cycleSec)) % (2 * Math.PI);
          }
        }
        [svgHome, svgBtn, svgRgb].forEach((w) => w && w.applyRgbFrame(rgb, state.rgbPhase));
      }

      const rumbling = now < state.rumbleUntil;
      [svgHome, svgBtn, svgRgb].forEach((w) => w && w.setRumbleVisual(rumbling, now / 1000));
      requestAnimationFrame(tickAnim);
    }
    requestAnimationFrame(tickAnim);

    let snapInFlight = false;
    async function refreshSnapshotOnEvent() {
      if (snapInFlight) return;
      snapInFlight = true;
      try {
        const snap = await apiGet("/api/state");
        const reload = snap.last_event === "reconnected";
        if (reload) setEditing(null);
        loadSnapshotToUI(snap, reload);
        refreshProfiles();
        if (snap.last_event === "reconnected_keep_edits") {
          showToast("D-Input reconectado automáticamente (tus cambios se conservaron)", "ok");
        } else if (snap.last_event === "reconnected") {
          showToast("Mando conectado y perfil cargado", "ok");
        }
      } catch (_e) {
        // Transient shutdown/reload ignored cleanly
      } finally {
        snapInFlight = false;
      }
    }

    function handleTelemetryPacket(t) {
      if (t.event_seq !== state.event_seq || t.connected !== state.connected || t.mode !== state.mode) {
        refreshSnapshotOnEvent();
      }
      if (t.battery_pct != null) {
        $("#battPct").textContent = `${t.battery_pct}%`;
        $("#battBar").style.width = `${t.battery_pct}%`;
      }
      if (t.sample) {
        state.telemSeq = t.seq;
        state.latestSample = t.sample;
        renderLiveTelemetry(t.sample);
      }
      if (t.recording) {
        const wasActive = !!(state.recording && state.recording.active);
        state.recording = t.recording;
        if (wasActive && !t.recording.active && t.recording.last_result) {
          applyRecordingResultToDraft(t.recording.last_result);
        } else {
          syncMacroRecorderControls();
        }
      }
    }

    // Preferred: one Server-Sent Events stream pushed at ~60 Hz (not throttled like timers
    // when the window is minimized). EventSource reconnects automatically.
    if (typeof EventSource === "function") {
      const es = new EventSource(`/api/stream?token=${encodeURIComponent(STUDIO_TOKEN)}`);
      es.onmessage = (ev) => {
        try {
          handleTelemetryPacket(JSON.parse(ev.data));
        } catch (_e) {
          // Ignore malformed/partial frames
        }
      };
      return;
    }

    // Fallback: 60Hz HTTP/1.1 Keep-Alive telemetry + hot-plug sync poll
    setInterval(async () => {
      if (pollInFlight) return;
      pollInFlight = true;
      try {
        const t = await apiGet(`/api/telemetry?after=${state.telemSeq}`);
        handleTelemetryPacket(t);
      } catch (_e) {
        // Transient shutdown/reload ignored cleanly
      } finally {
        pollInFlight = false;
      }
    }, 16);
  }

  // ---- Wire DOM Listeners ----
  function wireEvents() {
    $$(".nav-item").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
    $$("[data-jump]").forEach((el) =>
      el.addEventListener("click", () => switchTab(el.getAttribute("data-jump")))
    );

    $$("#homeSidePills .pill, #btnSidePills .pill").forEach((p) =>
      p.addEventListener("click", () => syncPreviewSides(p.dataset.side))
    );
    $("#chkShowDock").addEventListener("change", (e) => syncDockToggle(e.target.checked));
    $("#rgbShowDockChk").addEventListener("change", (e) => syncDockToggle(e.target.checked));

    // Back button mode pills
    $$("#backModeSeg .seg-btn").forEach((b) => {
      b.addEventListener("click", () => {
        const code = state.selectedCtrl === "M1" ? 1 : 2;
        const k = String(code);
        const mode = b.dataset.mode;
        if (mode === "off") {
          delete state.backModeOverride[k];
          state.profile.remaps[k] = code;
          state.profile.macros[k] = { trigger_mode: 1, steps: [] };
        } else if (mode === "remap") {
          delete state.backModeOverride[k];
          if ((state.profile.remaps[k] ?? code) === code) state.profile.remaps[k] = 0xa0;
          state.profile.macros[k] = { trigger_mode: 1, steps: [] };
        } else if (mode === "chord") {
          state.backModeOverride[k] = "chord";
          state.profile.remaps[k] = code;
          const prev = state.profile.macros[k]?.steps?.[0]?.buttons || [0xa0, 0xa2];
          state.profile.macros[k] = { trigger_mode: 0, steps: [{ buttons: prev.length > 1 ? prev : [0xa0, 0xa2], hold_ms: 30, wait_ms: 10 }] };
        } else {
          state.backModeOverride[k] = "macro";
          state.profile.remaps[k] = code;
          if (!state.profile.macros[k]?.steps?.length) state.profile.macros[k] = { trigger_mode: 1, steps: [] };
        }
        markDirty();
        renderButtonsEditor();
      });
    });

    $("#btnAddMacroStep").onclick = () => openMacroModal(state.selectedCtrl === "M1" ? 1 : 2, -1);
    $("#btnClearMacro").onclick = () => {
      const k = state.selectedCtrl === "M1" ? "1" : "2";
      state.backModeOverride[k] = "macro";
      if (!state.profile.macros[k]) state.profile.macros[k] = { trigger_mode: 1, steps: [] };
      state.profile.macros[k].steps = [];
      markDirty();
      renderButtonsEditor();
    };
    $("#btnResetAll1to1").onclick = () => {
      (state.catalog?.standard_buttons || []).forEach((b) => (state.profile.remaps[String(b.code)] = b.code));
      markDirty();
      renderButtonsEditor();
    };

    // Stick presets & inversions
    const ST_PRESETS = {
      linear: [10, 100, 30, 30, 70, 70],
      fps: [6, 100, 35, 20, 75, 58],
      agile: [5, 100, 22, 34, 60, 78],
    };
    $$("[data-preset]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const vals = ST_PRESETS[btn.dataset.preset];
        const cfg = state.profile[btn.dataset.target];
        [cfg.inner_deadzone, cfg.outer_limit, cfg.p1_x, cfg.p1_y, cfg.p2_x, cfg.p2_y] = vals;
        syncStickControls(btn.dataset.target);
        markDirty();
      })
    );
    $("#lsInvX").onchange = (e) => { state.profile.left_stick.invert_x = e.target.checked; markDirty(); };
    $("#lsInvY").onchange = (e) => { state.profile.left_stick.invert_y = e.target.checked; markDirty(); };
    $("#rsInvX").onchange = (e) => { state.profile.right_stick.invert_x = e.target.checked; markDirty(); };
    $("#rsInvY").onchange = (e) => { state.profile.right_stick.invert_y = e.target.checked; markDirty(); };

    // Trigger presets
    $$("[data-tpreset]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const cfg = state.profile[btn.dataset.target];
        const isHair = btn.dataset.tpreset === "hair";
        cfg.min_deadzone = isHair ? 2 : 8;
        cfg.max_limit = isHair ? 35 : 95;
        cfg.p1_x = 30; cfg.p1_y = 30; cfg.p2_x = 70; cfg.p2_y = 70;
        syncTriggerControls();
        markDirty();
      })
    );

    // RGB controls
    $("#rgbEnabledChk").onchange = (e) => { state.profile.rgb.enabled = e.target.checked; onRgbEdited(); };
    $$("#rgbModesGrid .mode-tile").forEach((t) =>
      t.addEventListener("click", () => { state.profile.rgb.mode = Number(t.dataset.rmode); onRgbEdited(); })
    );
    $("#rgbBrightRange").oninput = (e) => { state.profile.rgb.brightness = Number(e.target.value); onRgbEdited(); };
    $("#rgbSpeedRange").oninput = (e) => { state.profile.rgb.speed = Number(e.target.value); onRgbEdited(); };

    // Rumble & Turbo
    $("#vibLeftRange").oninput = (e) => {
      state.profile.rumble.left = Number(e.target.value);
      $("#vibLeftVal").textContent = `${state.profile.rumble.left}%`;
      updateRangeFill(e.target);
      markDirty();
    };
    $("#vibRightRange").oninput = (e) => {
      state.profile.rumble.right = Number(e.target.value);
      $("#vibRightVal").textContent = `${state.profile.rumble.right}%`;
      updateRangeFill(e.target);
      markDirty();
    };
    const triggerRumble = async () => {
      state.rumbleUntil = performance.now() + 750;
      try {
        await apiPost("/api/test_rumble", state.profile.rumble);
      } catch (err) {
        showToast(err.message, "err");
      }
    };
    $("#btnHomeTestRumble").onclick = triggerRumble;
    $("#btnExtrasRumble").onclick = triggerRumble;
    $("#btnTurboAllOff").onclick = () => {
      Object.values(state.profile.turbos || {}).forEach((t) => (t.mode = 2));
      syncExtrasControls();
      markDirty();
    };

    // Main actions: Reconnect, Apply RAM, Save Flash, Export, Import, Factory Reset
    const doReconnect = async () => {
      try {
        const snap = await apiPost("/api/reconnect");
        loadSnapshotToUI(snap, !!snap.connected);
        showToast(snap.connected ? tx("Mando leído correctamente") : tx("Modo actual: ") + snap.mode, snap.connected ? "ok" : "info");
      } catch (err) {
        showToast(err.message, "err");
      }
    };
    $("#btnReconnect").onclick = doReconnect;
    $("#btnBannerCheck").onclick = doReconnect;

    $("#btnApplyRam").onclick = async () => {
      setBusy(true, tx("Aplicando cambios en RAM..."));
      try {
        const snap = await apiPost("/api/apply_ram", { profile: state.profile });
        state.busy = false;
        loadSnapshotToUI(snap, true);
        updateSyncStatusUI();
        if (snap.verification?.ok === false) {
          renderVerificationUI(snap.verification, false, true);
          showToast("Aplicado en RAM, pero se detectaron diferencias en la verificación", "err");
        } else {
          const la = snap.last_apply;
          if (la && !la.full && la.changed_count === 0) {
            showToast("Sin cambios que enviar: el mando ya tenía estos ajustes", "ok");
          } else if (la && !la.full) {
            showToast(tx("Ajustes aplicados en RAM: {n} cambio(s) enviados (activos mientras siga encendido)", { n: la.changed_count }), "ok");
          } else {
            showToast("Ajustes aplicados en RAM (activos mientras siga encendido)", "ok");
          }
        }
      } catch (err) {
        state.busy = false;
        updateSyncStatusUI();
        showToast(friendlyError(err.message), "err");
      } finally {
        setBusy(false);
      }
    };

    async function performSaveFlash(force = false) {
      setBusy(true, force ? tx("Forzando guardado en Flash...") : tx("Aplicando y guardando en Flash del mando..."));
      try {
        const snap = await apiPost("/api/save_flash", { profile: state.profile, force, profile_id: state.editingProfileId });
        state.busy = false;
        state.pendingForceFlash = false;
        loadSnapshotToUI(snap, true);
        updateSyncStatusUI();
        if (snap.verification?.ok === false) {
          renderVerificationUI(snap.verification, false, true);
        }
        if (snap.saved_profile) {
          setEditing(snap.saved_profile.id, snap.saved_profile.name);
          showToast(tx("Guardado en el mando y en el perfil «{name}»", { name: tx(snap.saved_profile.name) }), "ok");
        } else {
          showToast(
            state.uiMode === "simple"
              ? "Guardado en el mando. Se mantiene al apagarlo y en todos los modos."
              : "Guardado permanentemente en Flash (conservado incluso en X-Input)",
            "ok"
          );
        }
        refreshProfiles();
      } catch (err) {
        state.busy = false;
        updateSyncStatusUI();
        if (err.data?.verification) {
          renderVerificationUI(err.data.verification, true, true);
        }
        showToast(friendlyError(err.message), "err");
      } finally {
        setBusy(false);
      }
    }

    $("#btnSaveFlash").onclick = () => performSaveFlash(false);
    $("#btnForceSaveFlash").onclick = () => performSaveFlash(true);
    $("#btnCloseVerifyBanner").onclick = () => $("#verifyDetailsBanner").classList.add("hidden");
    $("#verifyBadge").onclick = () => $("#verifyDetailsBanner").classList.toggle("hidden");

    // Button Calibration & Live Macro Recorder
    $("#btnCalibrateButtons").onclick = async () => {
      try {
        const cal = await apiGet("/api/calibration");
        state.calibration = cal;
        state.calIdleCaptured = false;
        const firstPending = (cal.buttons || []).findIndex((b) => !b.bound);
        state.calStepIdx = firstPending >= 0 ? firstPending : 0;
        $("#calErrorMsg").classList.add("hidden");
        renderCalibrationModal();
        $("#calibrationModal").classList.remove("hidden");
      } catch (err) {
        showToast(err.message, "err");
      }
    };
    $("#btnCloseCalModal").onclick = () => $("#calibrationModal").classList.add("hidden");

    $("#btnCalStartIdle").onclick = async () => {
      $("#calErrorMsg").classList.add("hidden");
      try {
        const res = await apiPost("/api/calibration/start", { phase: "reposo", duration_ms: 400 });
        state.calibration = res.calibration;
        state.calIdleCaptured = true;
        state.calStepIdx = 0;
        renderCalibrationModal();
        showToast("Estado en reposo capturado. Ahora calibra cada botón.", "ok");
      } catch (err) {
        $("#calErrorMsg").textContent = tx(err.message);
        $("#calErrorMsg").classList.remove("hidden");
      }
    };

    async function runCalStep(skip) {
      const buttons = state.calibration?.buttons || [];
      const cur = buttons[state.calStepIdx];
      if (!cur) return;
      $("#calErrorMsg").classList.add("hidden");
      try {
        const res = await apiPost("/api/calibration/capture", {
          button_code: cur.code,
          skip,
          duration_ms: 1500,
        });
        state.calibration = res.calibration;
        if (state.calStepIdx + 1 < buttons.length) {
          state.calStepIdx += 1;
        }
        renderCalibrationModal();
      } catch (err) {
        $("#calErrorMsg").textContent = tx(err.message);
        $("#calErrorMsg").classList.remove("hidden");
      }
    }

    $("#btnCalCaptureStep").onclick = () => runCalStep(false);
    $("#btnCalSkipStep").onclick = () => runCalStep(true);
    $("#btnCalFinish").onclick = async () => {
      try {
        const snap = await apiPost("/api/calibration/finish", {});
        $("#calibrationModal").classList.add("hidden");
        loadSnapshotToUI(snap, false);
        showToast("Calibración guardada para grabar macros", "ok");
      } catch (err) {
        $("#calErrorMsg").textContent = tx(err.message);
        $("#calErrorMsg").classList.remove("hidden");
      }
    };
    $("#btnCalReset").onclick = async () => {
      try {
        const snap = await apiPost("/api/calibration/reset", {});
        state.calibration = snap.calibration;
        state.calIdleCaptured = false;
        state.calStepIdx = 0;
        $("#calErrorMsg").classList.add("hidden");
        renderCalibrationModal();
        syncMacroRecorderControls();
        showToast("Calibración reiniciada", "info");
      } catch (err) {
        showToast(err.message, "err");
      }
    };

    $("#btnRecordMacro").onclick = async () => {
      const active = !!(state.recording && state.recording.active);
      if (active) {
        try {
          const res = await apiPost("/api/macro_record/stop", {});
          state.recording = res.recording;
          applyRecordingResultToDraft(res);
        } catch (err) {
          showToast(err.message, "err");
        }
        return;
      }
      const backBtn = state.selectedCtrl === "M2" ? 2 : 1;
      try {
        const recState = await apiPost("/api/macro_record/start", { back_btn: backBtn });
        state.recording = recState;
        syncMacroRecorderControls();
        showToast(
          tx("Grabando macro para M{n} (máx. 30s)... Pulsa tus botones y luego «Detener grabación».", { n: backBtn }),
          "info"
        );
      } catch (err) {
        showToast(err.message, "err");
      }
    };

    $("#btnExportJson").onclick = () => {
      const blob = new Blob([JSON.stringify(state.profile, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "easysmx_d10_perfil.json";
      a.click();
      URL.revokeObjectURL(a.href);
      showToast(tx("Perfil exportado a {f}", { f: "easysmx_d10_perfil.json" }), "ok");
    };
    $("#btnImportJson").onclick = () => $("#importFileInput").click();
    $("#importFileInput").onchange = async (ev) => {
      const f = ev.target.files?.[0];
      if (!f) return;
      try {
        const parsed = JSON.parse(await f.text());
        const res = await apiPost("/api/validate_import", parsed);
        state.profile = res.profile;
        setEditing(null);
        state.dirty_ram = true; state.dirty_flash = true;
        await apiPost("/api/draft", { profile: res.profile }).catch(() => {});
        loadSnapshotToUI({ ...state, profile: res.profile }, true);
        showToast("Perfil importado. Pulsa Aplicar o Guardar en Flash.", "ok");
      } catch (err) {
        showToast(tx("JSON inválido: ") + err.message, "err");
      } finally {
        ev.target.value = "";
      }
    };

    // Backups & Modals
    async function refreshBackupsModal() {
      const host = $("#backupsList");
      host.innerHTML = `<div class="empty-hint">${tx("Cargando respaldos...")}</div>`;
      try {
        const res = await apiGet("/api/backups");
        const items = res.backups || [];
        host.innerHTML = "";
        if (!items.length) {
          host.innerHTML = `<div class="empty-hint">${tx("Aún no hay respaldos guardados. Se crean automáticamente al leer el mando o antes de guardar en Flash.")}</div>`;
          return;
        }
        items.forEach((item) => {
          const row = document.createElement("div");
          row.className = "backup-row";
          const meta = document.createElement("div");
          meta.className = "backup-meta";
          const nameEl = document.createElement("div");
          nameEl.className = "backup-name";
          nameEl.textContent = item.name;
          const subEl = document.createElement("div");
          subEl.className = "backup-sub";
          const kb = item.size >= 1024 ? `${(item.size / 1024).toFixed(1)} KB` : `${item.size} B`;
          subEl.textContent = `${item.created_at} · ${kb}`;
          meta.appendChild(nameEl);
          meta.appendChild(subEl);

          const btn = document.createElement("button");
          btn.className = "btn btn-primary btn-sm";
          btn.textContent = tx("Restaurar borrador");
          btn.onclick = async () => {
            try {
              const snap = await apiPost("/api/restore_backup", { name: item.name });
              setEditing(null);
              $("#backupsModal").classList.add("hidden");
              loadSnapshotToUI(snap, true);
              showToast("Respaldo cargado como borrador. Pulsa Aplicar en RAM o Guardar en Flash.", "ok");
            } catch (err) {
              showToast(err.message, "err");
            }
          };

          row.appendChild(meta);
          row.appendChild(btn);
          host.appendChild(row);
        });
      } catch (err) {
        host.innerHTML = "";
        const errEl = document.createElement("div");
        errEl.className = "empty-hint";
        errEl.textContent = err.message || tx("Error al listar respaldos");
        host.appendChild(errEl);
      }
    }

    $("#btnBackups").onclick = () => {
      $("#backupsModal").classList.remove("hidden");
      refreshBackupsModal();
    };
    $("#btnRefreshBackups").onclick = refreshBackupsModal;
    $("#btnCloseBackupsModal").onclick = () => $("#backupsModal").classList.add("hidden");
    $("#btnCloseBackupsFoot").onclick = () => $("#backupsModal").classList.add("hidden");

    async function copyTextToClipboard(txt) {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(txt);
        return;
      }
      const ta = document.createElement("textarea");
      ta.value = txt;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }

    $("#btnCopyDiagnostics").onclick = async () => {
      try {
        const diag = await apiGet("/api/diagnostics");
        await copyTextToClipboard(JSON.stringify(diag, null, 2));
        showToast("Diagnóstico copiado al portapapeles", "ok");
      } catch (err) {
        showToast(tx("No se pudo copiar el diagnóstico: ") + err.message, "err");
      }
    };

    let lastHidScanData = null;

    async function refreshHidScanModal() {
      const tbody = $("#hidScanTbody");
      tbody.innerHTML = "";
      const waitTr = document.createElement("tr");
      const waitTd = document.createElement("td");
      waitTd.colSpan = 9;
      waitTd.className = "muted";
      waitTd.textContent = tx("Escaneando interfaces HID...");
      waitTr.appendChild(waitTd);
      tbody.appendChild(waitTr);

      const allFlag = $("#chkHidScanAll").checked ? "1" : "0";
      const extraVid = ($("#hidExtraVidInput").value || "").trim();
      const qs = new URLSearchParams({ all: allFlag });
      if (extraVid) qs.set("vid", extraVid);
      try {
        const data = await apiGet(`/api/hid_scan?${qs.toString()}`);
        lastHidScanData = data;
        tbody.innerHTML = "";
        const rows = data.interfaces || [];
        if (!rows.length) {
          const emptyTr = document.createElement("tr");
          const emptyTd = document.createElement("td");
          emptyTd.colSpan = 9;
          emptyTd.className = "muted";
          emptyTd.textContent = tx("No se encontraron interfaces HID con el filtro actual.");
          emptyTr.appendChild(emptyTd);
          tbody.appendChild(emptyTr);
          return;
        }
        rows.forEach((item) => {
          const tr = document.createElement("tr");
          if (item.suspect) tr.className = "hid-row-suspect";

          const addCell = (text, cls = "") => {
            const td = document.createElement("td");
            if (cls) td.className = cls;
            td.textContent = text;
            tr.appendChild(td);
            return td;
          };

          const tdSus = document.createElement("td");
          if (item.suspect) {
            const pill = document.createElement("span");
            pill.className = "hid-suspect-pill";
            pill.textContent = tx("Sí");
            tdSus.appendChild(pill);
          } else {
            tdSus.textContent = "-";
          }
          tr.appendChild(tdSus);

          addCell(item.vid_hex || "-");
          addCell(item.pid_hex || "-");
          addCell(item.mi_label || "-");
          addCell(item.product_name || "-");
          addCell(item.usage_page_hex || "-");
          addCell(item.usage_hex || "-");
          const repTxt = [item.input_report_len, item.output_report_len, item.feature_report_len]
            .map((v) => (v == null ? "-" : String(v)))
            .join(" / ");
          addCell(repTxt);
          const tdPath = addCell(item.path || "-", "hid-path-cell");
          tdPath.title = item.path || "";
          tbody.appendChild(tr);
        });
      } catch (err) {
        tbody.innerHTML = "";
        const errTr = document.createElement("tr");
        const errTd = document.createElement("td");
        errTd.colSpan = 9;
        errTd.className = "muted";
        errTd.textContent = err.message || tx("Error escaneando HID");
        errTr.appendChild(errTd);
        tbody.appendChild(errTr);
      }
    }

    $("#btnHidScan").onclick = () => {
      $("#hidScanModal").classList.remove("hidden");
      refreshHidScanModal();
    };
    $("#chkHidScanAll").onchange = refreshHidScanModal;
    $("#btnRefreshHidScan").onclick = refreshHidScanModal;
    $("#btnCloseHidScanModal").onclick = () => $("#hidScanModal").classList.add("hidden");
    $("#btnCloseHidScanFoot").onclick = () => $("#hidScanModal").classList.add("hidden");
    $("#btnCopyHidScanJson").onclick = async () => {
      if (!lastHidScanData) {
        showToast("Ejecuta un escaneo primero", "err");
        return;
      }
      try {
        await copyTextToClipboard(JSON.stringify(lastHidScanData, null, 2));
        showToast("Tabla HID copiada en JSON", "ok");
      } catch (err) {
        showToast(tx("No se pudo copiar JSON: ") + err.message, "err");
      }
    };

    $("#btnCloseMacroModal").onclick = () => $("#macroModal").classList.add("hidden");
    $("#btnCancelMacroModal").onclick = () => $("#macroModal").classList.add("hidden");
    $("#btnFactoryReset").onclick = () => $("#factoryModal").classList.remove("hidden");
    $("#btnCloseFactoryModal").onclick = () => $("#factoryModal").classList.add("hidden");
    $("#btnCancelFactory").onclick = () => $("#factoryModal").classList.add("hidden");
    $("#btnConfirmFactory").onclick = async () => {
      $("#factoryModal").classList.add("hidden");
      setBusy(true, tx("Restableciendo valores de fábrica..."));
      try {
        const snap = await apiPost("/api/factory_reset");
        state.busy = false;
        setEditing(null);
        refreshProfiles();
        loadSnapshotToUI(snap, true);
        showToast("Valores de fábrica restaurados en Flash", "ok");
      } catch (err) {
        state.busy = false;
        showToast(err.message, "err");
      } finally {
        setBusy(false);
      }
    };

    // Warn before closing with edits that are not stored in Flash yet. Must not send /api/bye
    // here: if the user cancels the dialog the window stays open.
    window.addEventListener("beforeunload", (e) => {
      if (state.dirty_ram || state.dirty_flash) {
        e.preventDefault();
        e.returnValue = "";
      }
    });

    // Fires only when the page really goes away (close or reload).
    window.addEventListener("pagehide", () => {
      if (navigator.sendBeacon) {
        const blob = new Blob([JSON.stringify({ token: STUDIO_TOKEN })], {
          type: "application/json",
        });
        navigator.sendBeacon("/api/bye", blob);
      }
    });
  }

  // ---- Language ----
  function applyLanguage(setting, rerender = true) {
    const I = window.D10I18n;
    I.setLanguage(I.detectLanguage(setting));
    I.translateStaticDom(document.body);
    $$("[data-i18n-key]").forEach((el) => (el.textContent = tx(el.dataset.i18nKey)));
    applyUiMode(state.uiMode);
    if (state.profilesState) renderProfileCards();
    if (state.editingProfileId) setEditing(state.editingProfileId, state.editingProfileName);
    if (!rerender || !state.profile) return;
    buildRgbSwatches();
    renderButtonsEditor();
    renderAllSummaries();
    syncStickControls("left_stick");
    syncStickControls("right_stick");
    syncExtrasControls();
    syncMacroRecorderControls();
    if (state.lastSnap) {
      updateConnectionUI(state.lastSnap);
      if (state.lastSnap.update) renderUpdateUI(state.lastSnap.update);
    }
    updateSyncStatusUI();
    renderVerificationUI(state.verification, state.pendingForceFlash, false);
  }

  // ---- App settings & update notice ----
  function applyUiMode(mode) {
    state.uiMode = mode === "advanced" ? "advanced" : "simple";
    const simple = state.uiMode === "simple";
    document.body.classList.toggle("mode-simple", simple);
    $("#uiModeSelect").value = state.uiMode;
    $("#btnUiModeChip").textContent = simple ? tx("Modo simple · cambiar") : tx("Modo avanzado · cambiar");
    $("#btnSaveFlash").textContent = simple ? tx("Guardar en el mando") : tx("Guardar en Flash (Permanente)");
    $("#btnApplyRam").textContent = simple ? tx("Probar sin guardar") : tx("Aplicar en RAM");
    if (state.lastSnap) updateConnectionUI(state.lastSnap);
    updateSyncStatusUI();
  }

  function friendlyError(msg) {
    if (state.uiMode !== "simple" || !msg) return msg;
    if (/^Fallo en el paso/.test(msg) || /WinError|MI_02|HID/.test(msg)) {
      return tx("No se pudieron guardar los cambios en el mando. Revisa el cable y vuelve a intentarlo.");
    }
    return msg;
  }

  async function setUiMode(mode) {
    applyUiMode(mode);
    try {
      await apiPost("/api/settings", { ui_mode: state.uiMode });
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  function renderOnboardingStatus() {
    const el = $("#onboardingStatus");
    if (!el) return;
    el.classList.toggle("ok", !!state.connected);
    el.textContent = state.connected
      ? tx("✓ Mando conectado y listo")
      : state.mode === "xinput"
        ? tx("El mando está en X-Input: mantén Select + Start 2 segundos")
        : tx("Esperando al mando...");
  }

  function showOnboarding() {
    renderOnboardingStatus();
    $("#onboardingModal").classList.remove("hidden");
  }

  function applySettingsToUI(settings) {
    if (settings.ui_mode) applyUiMode(settings.ui_mode);
    if (settings.onboarding_done === false && !state.onboardingShown) {
      state.onboardingShown = true;
      showOnboarding();
    }
    $("#langSelect").value = settings.language || "";
    $("#chkUpdateCheck").checked = !!settings.update_check;
  }

  function dismissedUpdate() {
    try {
      return localStorage.getItem("d10.dismissedUpdate") || "";
    } catch (_e) {
      return "";
    }
  }

  function renderUpdateUI(upd) {
    const lbl = $("#updateStatusLbl");
    if (upd.error) lbl.textContent = tx("No se pudo comprobar: {e}", { e: upd.error });
    else if (upd.newer) lbl.textContent = tx("Hay una versión nueva: {v}", { v: upd.latest });
    else if (upd.latest) lbl.textContent = tx("Estás usando la última versión ({v}).", { v: upd.current });
    else lbl.textContent = tx("Versión {v}", { v: upd.current });
    const showBanner = !!(upd.enabled && upd.newer && upd.latest && dismissedUpdate() !== upd.latest);
    $("#updateBannerTitle").textContent = tx("Nueva versión disponible: {v}", { v: upd.latest || "" });
    $("#updateBanner").classList.toggle("hidden", !showBanner);
  }

  function wireSettingsAndProfiles() {
    $("#uiModeSelect").addEventListener("change", (e) => setUiMode(e.target.value));
    $("#btnShowOnboarding").onclick = showOnboarding;
    $("#btnOnboardingDone").onclick = async () => {
      $("#onboardingModal").classList.add("hidden");
      switchTab("profiles");
      refreshProfiles();
      try {
        await apiPost("/api/settings", { onboarding_done: true });
      } catch (_e) {
        // Not critical: the guide simply shows again next time
      }
    };
    $("#btnUiModeChip").onclick = () => setUiMode(state.uiMode === "simple" ? "advanced" : "simple");
    $("#btnSimpleBackups").onclick = () => $("#btnBackups").click();
    $("#btnSimpleDiagnostics").onclick = () => $("#btnCopyDiagnostics").click();
    $("#btnSimpleFactory").onclick = () => $("#btnFactoryReset").click();
    $("#langSelect").addEventListener("change", async (e) => {
      const value = e.target.value || null;
      applyLanguage(value, true);
      try {
        await apiPost("/api/settings", { language: value });
      } catch (err) {
        showToast(err.message, "err");
      }
    });
    $("#chkUpdateCheck").addEventListener("change", async (e) => {
      try {
        const res = await apiPost("/api/settings", { update_check: e.target.checked });
        renderUpdateUI(res.update);
      } catch (err) {
        showToast(err.message, "err");
      }
    });
    $("#btnCheckUpdates").onclick = async () => {
      $("#updateStatusLbl").textContent = tx("Comprobando...");
      try {
        const res = await apiPost("/api/update_check", {});
        renderUpdateUI(res.update);
      } catch (err) {
        showToast(err.message, "err");
      }
    };
    $("#btnUpdateOpen").onclick = () => apiPost("/api/open_release", {}).catch((err) => showToast(err.message, "err"));
    $("#btnUpdateDismiss").onclick = () => {
      const latest = state.lastSnap?.update?.latest || "";
      try {
        localStorage.setItem("d10.dismissedUpdate", latest);
      } catch (_e) {
        // Storage unavailable: hide for this session only
      }
      $("#updateBanner").classList.add("hidden");
    };

    wireProfilesTab();
  }

  // ---- Profiles 2.0: "Mis perfiles" tab ----
  const PROFILE_ICONS = ["🎮", "🎯", "🏎️", "🕹️", "⚔️", "⚽", "⭐", "🌙"];
  let profileTemplates = null;

  function profileName(item) {
    return tx(item.name);
  }

  function setEditing(id, name) {
    state.editingProfileId = id || null;
    state.editingProfileName = name || "";
    const pill = $("#editingPill");
    pill.classList.toggle("hidden", !state.editingProfileId);
    $("#editingName").textContent = state.editingProfileName ? tx(state.editingProfileName) : "";
  }

  async function refreshProfiles() {
    try {
      state.profilesState = await apiGet("/api/profiles");
    } catch (err) {
      $("#profilesActiveLine").textContent = err.message;
      return;
    }
    renderProfileCards();
  }

  function renderProfileCards() {
    const ps = state.profilesState || { profiles: [] };
    const host = $("#profileCards");
    host.innerHTML = "";
    const activeItem = (ps.profiles || []).find((p) => p.id === ps.active_id);
    $("#profilesActiveLine").textContent = !ps.connected
      ? tx("Conecta el mando con el cable para activar perfiles.")
      : activeItem
        ? tx("Tu mando tiene activo: {name}", { name: profileName(activeItem) })
        : tx("Tu mando tiene ajustes personalizados (no coinciden con ningún perfil).");
    $("#btnUndoActivation").classList.toggle("hidden", !ps.can_undo);

    if (!(ps.profiles || []).length) {
      const empty = document.createElement("div");
      empty.className = "empty-hint";
      empty.textContent = tx("Aún no tienes perfiles. Crea uno con «+ Nuevo perfil».");
      host.appendChild(empty);
      return;
    }
    ps.profiles.forEach((item) => {
      const isActive = item.id === ps.active_id;
      const card = document.createElement("div");
      card.className = "profile-card" + (isActive ? " active" : "");

      const head = document.createElement("div");
      head.className = "profile-card-head";
      const icon = document.createElement("span");
      icon.className = "profile-icon";
      icon.textContent = item.icon || "🎮";
      head.appendChild(icon);
      if (isActive) {
        const badge = document.createElement("span");
        badge.className = "profile-active-badge";
        badge.textContent = tx("Activo");
        head.appendChild(badge);
      }
      const name = document.createElement("div");
      name.className = "profile-name";
      name.textContent = profileName(item);

      const btnActivate = document.createElement("button");
      btnActivate.className = "btn btn-sm btn-full " + (isActive ? "btn-subtle" : "btn-success");
      btnActivate.textContent = isActive ? tx("Activo en el mando ✓") : tx("Activar");
      btnActivate.disabled = !ps.connected || state.busy;
      btnActivate.title = ps.connected ? "" : tx("Conecta el mando con el cable para activar perfiles.");
      btnActivate.onclick = () => activateProfile(item);

      const row = document.createElement("div");
      row.className = "profile-actions";
      [
        ["Editar", () => editProfile(item)],
        ["Renombrar", () => renameProfile(item)],
        ["Duplicar", () => duplicateProfile(item)],
        ["Exportar", () => exportProfile(item)],
        ...(state.demo ? [] : [["Acceso directo", () => createShortcut(item)]]),
        ["Borrar", () => deleteProfile(item)],
      ].forEach(([lbl, fn]) => {
        const b = document.createElement("button");
        b.className = "link-btn" + (lbl === "Borrar" ? " danger" : "");
        b.textContent = tx(lbl);
        b.onclick = fn;
        row.appendChild(b);
      });

      card.append(head, name, btnActivate, row);
      host.appendChild(card);
    });
  }

  async function activateProfile(item) {
    if (!state.connected) {
      showToast("Conecta el mando con el cable para activar perfiles.", "err");
      return;
    }
    if (state.dirty_ram && !window.confirm(tx("Tienes cambios sin guardar en el editor. ¿Activar «{name}» y descartarlos?", { name: profileName(item) }))) {
      return;
    }
    setBusy(true, tx("Activando «{name}»...", { name: profileName(item) }));
    try {
      const snap = await apiPost("/api/profiles/activate", { id: item.id });
      state.busy = false;
      setEditing(null);
      loadSnapshotToUI(snap, true);
      state.profilesState = snap.profiles_state;
      renderProfileCards();
      showToast(
        tx("«{name}» activado y guardado en el mando", { name: profileName(item) }),
        "ok",
        snap.profiles_state?.can_undo ? { label: "Deshacer", onClick: undoActivation } : null
      );
    } catch (err) {
      state.busy = false;
      if (err.data?.verification) renderVerificationUI(err.data.verification, false, true);
      showToast(friendlyError(err.message), "err");
    } finally {
      setBusy(false);
      renderProfileCards();
    }
  }

  async function undoActivation() {
    setBusy(true, tx("Restaurando los ajustes anteriores..."));
    try {
      const snap = await apiPost("/api/profiles/undo", {});
      state.busy = false;
      setEditing(null);
      loadSnapshotToUI(snap, true);
      state.profilesState = snap.profiles_state;
      showToast("Se restauraron los ajustes anteriores", "ok");
    } catch (err) {
      state.busy = false;
      showToast(friendlyError(err.message), "err");
    } finally {
      setBusy(false);
      renderProfileCards();
    }
  }

  async function editProfile(item) {
    if (state.dirty_ram && state.editingProfileId !== item.id &&
        !window.confirm(tx("Tienes cambios sin guardar en el editor. ¿Abrir «{name}» y descartarlos?", { name: profileName(item) }))) {
      return;
    }
    try {
      const snap = await apiPost("/api/profiles/load", { id: item.id });
      loadSnapshotToUI(snap, true);
      setEditing(item.id, item.name);
      switchTab("buttons");
      showToast(tx("Editando «{name}». Cuando termines, pulsa «Guardar en el mando».", { name: profileName(item) }), "info");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function renameProfile(item) {
    const next = window.prompt(tx("Nuevo nombre para «{name}»:", { name: profileName(item) }), profileName(item));
    if (next == null || !next.trim() || next.trim() === profileName(item)) return;
    try {
      const res = await apiPost("/api/profiles/rename", { id: item.id, name: next });
      if (state.editingProfileId === item.id) setEditing(res.renamed.id, res.renamed.name);
      state.profilesState = res;
      renderProfileCards();
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function duplicateProfile(item) {
    try {
      const res = await apiPost("/api/profiles/duplicate", { id: item.id, suffix: tx("copia") });
      state.profilesState = res;
      renderProfileCards();
      showToast(tx("Perfil «{name}» guardado", { name: res.created.name }), "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function exportProfile(item) {
    try {
      const info = await apiGet(`/api/profiles/get?id=${encodeURIComponent(item.id)}`);
      const data = { ...info.profile, studio_meta: { name: info.name, icon: info.icon } };
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${profileName(item).replace(/[\\/:*?"<>|]+/g, "_")}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
      showToast(tx("Perfil exportado a {f}", { f: a.download }), "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function createShortcut(item) {
    try {
      const res = await apiPost("/api/profiles/shortcut", { id: item.id });
      showToast(tx("Acceso directo «{file}» creado en el escritorio. Úsalo con el mando conectado por cable.", { file: res.file.replace(/\.lnk$/i, "") }), "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  async function deleteProfile(item) {
    if (!window.confirm(tx("¿Borrar el perfil «{name}»?", { name: profileName(item) }))) return;
    try {
      state.profilesState = await apiPost("/api/profiles/delete", { id: item.id });
      if (state.editingProfileId === item.id) setEditing(null);
      renderProfileCards();
      showToast("Perfil borrado", "info");
    } catch (err) {
      showToast(err.message, "err");
    }
  }

  function nameTaken(name) {
    const n = name.trim().toLocaleLowerCase();
    return (state.profilesState?.profiles || []).some((p) => p.name.toLocaleLowerCase() === n || profileName(p).toLocaleLowerCase() === n);
  }

  async function openNewProfileForm() {
    const baseSel = $("#newProfileBase");
    if (!profileTemplates) {
      try {
        profileTemplates = (await apiGet("/api/profiles/templates")).templates || [];
      } catch (_e) {
        profileTemplates = [];
      }
    }
    baseSel.innerHTML = "";
    const cur = document.createElement("option");
    cur.value = "current";
    cur.textContent = tx("Los ajustes que tienes ahora en el editor");
    baseSel.appendChild(cur);
    profileTemplates.forEach((tpl) => {
      const o = document.createElement("option");
      o.value = "tpl:" + tpl.key;
      o.textContent = `${tpl.icon} ${tx("Plantilla")}: ${tx(tpl.name)}`;
      baseSel.appendChild(o);
    });
    const iconSel = $("#newProfileIcon");
    if (!iconSel.options.length) {
      PROFILE_ICONS.forEach((ic) => {
        const o = document.createElement("option");
        o.value = ic;
        o.textContent = ic;
        iconSel.appendChild(o);
      });
    }
    $("#newProfileName").value = "";
    $("#newProfileHint").textContent = "";
    $("#newProfileCard").classList.remove("hidden");
    $("#newProfileName").focus();
  }

  async function createProfile() {
    const name = $("#newProfileName").value.trim();
    if (!name) {
      $("#newProfileHint").textContent = tx("Escribe un nombre para el perfil.");
      return;
    }
    if (nameTaken(name) && !window.confirm(tx("Ya existe un perfil llamado «{name}». ¿Reemplazarlo?", { name }))) return;
    const base = $("#newProfileBase").value;
    let profile = state.profile;
    if (base.startsWith("tpl:")) {
      profile = (profileTemplates || []).find((t) => "tpl:" + t.key === base)?.profile || state.profile;
    }
    try {
      const res = await apiPost("/api/profiles/save", { name, profile, icon: $("#newProfileIcon").value });
      state.profilesState = res;
      $("#newProfileCard").classList.add("hidden");
      renderProfileCards();
      showToast(tx("Perfil «{name}» guardado", { name: res.saved.name }), "ok");
    } catch (err) {
      $("#newProfileHint").textContent = err.message;
    }
  }

  async function importProfileFile(file) {
    try {
      const parsed = JSON.parse(await file.text());
      const res = await apiPost("/api/validate_import", parsed);
      const meta = parsed.studio_meta || {};
      let name = (typeof meta.name === "string" && meta.name.trim()) || file.name.replace(/\.json$/i, "");
      if (nameTaken(name) && !window.confirm(tx("Ya existe un perfil llamado «{name}». ¿Reemplazarlo?", { name }))) return;
      const saved = await apiPost("/api/profiles/save", { name, profile: res.profile, icon: meta.icon });
      state.profilesState = saved;
      renderProfileCards();
      showToast(tx("Perfil «{name}» importado", { name: saved.saved.name }), "ok");
    } catch (err) {
      showToast(tx("JSON inválido: ") + err.message, "err");
    }
  }

  function wireProfilesTab() {
    $("#btnProfiles").onclick = () => switchTab("profiles");
    $("#btnNewProfile").onclick = openNewProfileForm;
    $("#btnCancelNewProfile").onclick = () => $("#newProfileCard").classList.add("hidden");
    $("#btnCreateProfile").onclick = createProfile;
    $("#newProfileName").addEventListener("keydown", (e) => {
      if (e.key === "Enter") createProfile();
    });
    $("#btnUndoActivation").onclick = undoActivation;
    $("#btnStopEditing").onclick = () => setEditing(null);
    $("#btnProfilesImportTab").onclick = () => $("#profileImportInput").click();
    $("#profileImportInput").onchange = async (ev) => {
      const f = ev.target.files?.[0];
      if (f) await importProfileFile(f);
      ev.target.value = "";
    };
    $$('.nav-item[data-tab="profiles"]').forEach((b) => b.addEventListener("click", refreshProfiles));
  }

  // ---- Init ----
  async function boot() {
    const onSelectCtrl = (cid) => {
      if (NON_REMAPPABLE_CTRLS[cid]) {
        showToast(NON_REMAPPABLE_CTRLS[cid], "info");
        [svgHome, svgBtn].forEach((w) => w && w.setSelected(state.selectedCtrl));
        return;
      }
      state.selectedCtrl = cid;
      if (cid === "M1" || cid === "M2") syncPreviewSides("rear");
      renderButtonsEditor();
      if ($("#tab-home").classList.contains("active")) switchTab("buttons");
    };
    svgHome = new globalThis.D10SvgWidget($("#homeSvgHost"), { onSelect: onSelectCtrl });
    svgBtn = new globalThis.D10SvgWidget($("#btnSvgHost"), { onSelect: onSelectCtrl });
    svgRgb = new globalThis.D10SvgWidget($("#rgbSvgHost"), { onSelect: () => switchTab("rgb") });

    wireEvents();
    wireSettingsAndProfiles();
    drawColorWheelOnce();

    const snap = await apiGet("/api/state");
    applyLanguage(snap.settings ? snap.settings.language : null, false);
    loadSnapshotToUI(snap, true);
    const params = new URLSearchParams(window.location.search);
    if (params.get("side")) syncPreviewSides(params.get("side"));
    if (params.get("dock") === "1") syncDockToggle(true);
    if (params.get("tab")) switchTab(params.get("tab"));
    else if (state.uiMode === "simple") switchTab("profiles");
    refreshProfiles();
    startAnimationAndTelemetry();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
