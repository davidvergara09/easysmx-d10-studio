/* Crisp interactive EasySMX D10 SVG renderer with calibrated RGB effects and 60fps telemetry */
(function (global) {
  "use strict";

  function hsvToRgb(h, s, v) {
    const i = Math.floor(h * 6);
    const f = h * 6 - i;
    const p = v * (1 - s);
    const q = v * (1 - f * s);
    const t = v * (1 - (1 - f) * s);
    let r = 0, g = 0, b = 0;
    switch (i % 6) {
      case 0: r = v; g = t; b = p; break;
      case 1: r = q; g = v; b = p; break;
      case 2: r = p; g = v; b = t; break;
      case 3: r = p; g = q; b = v; break;
      case 4: r = t; g = p; b = v; break;
      case 5: r = v; g = p; b = q; break;
    }
    return [Math.round(r * 255), Math.round(g * 255), Math.round(b * 255)];
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function rgbHex(r, g, b) {
    return (
      "#" +
      clamp(Math.round(r), 0, 255).toString(16).padStart(2, "0") +
      clamp(Math.round(g), 0, 255).toString(16).padStart(2, "0") +
      clamp(Math.round(b), 0, 255).toString(16).padStart(2, "0")
    );
  }

  const RAINBOW_6 = [
    [255, 0, 0],
    [255, 255, 0],
    [0, 255, 0],
    [0, 255, 255],
    [0, 0, 255],
    [255, 0, 255],
  ];

  const WATERFALL_12 = [
    [255, 0, 0],
    [255, 128, 0],
    [255, 255, 0],
    [128, 255, 0],
    [0, 255, 0],
    [0, 255, 128],
    [0, 255, 255],
    [0, 128, 255],
    [0, 0, 255],
    [128, 0, 255],
    [255, 0, 255],
    [255, 0, 128],
  ];

  const WATERFALL_L_OFFS = [0, 1, 2, 3, 4, 5, 6];
  const WATERFALL_R_OFFS = [0, 1, 2, 3, 4, 5, 6];

  function rgbCycleSeconds(mode, speed) {
    const spd = clamp(Math.round(Number(speed) || 0), 0, 100);
    if (mode === 1) return (2 * (2 * (100 - spd) + 100)) * 0.01;   // 6.0s .. 2.0s
    if (mode === 2) return (6 * (2 * (100 - spd) + 100)) * 0.01;   // 18.0s .. 6.0s
    if (mode === 3) return (12 * ((100 - spd) + 10)) * 0.01;       // 13.2s .. 1.2s
    return 0;
  }

  function lerpRgbHex(c0, c1, t, br) {
    return rgbHex(
      (c0[0] + (c1[0] - c0[0]) * t) * br,
      (c0[1] + (c1[1] - c0[1]) * t) * br,
      (c0[2] + (c1[2] - c0[2]) * t) * br
    );
  }

  /**
   * Firmware-verified EasySMX D10 hardware RGB synthesis (`0x135c8` + `0x13a34` on 10ms tick):
   * - mode 0 (Fijo): Solid uniform custom color
   * - mode 1 (Respiración): Linear triangle fade 0 <-> color across all 14 LEDs
   * - mode 2 (Arcoíris): All 14 LEDs uniform solid, linear 6-vertex spectrum cycle
   * - mode 3 (Cascada): 12-frame chasing 14-LED rainbow wave (`L[0..6]`, `R[7..13]`)
   */
  function computeRgbColors(cfg, phaseRad) {
    if (!cfg || !cfg.enabled || cfg.brightness <= 0) {
      return {
        active: false,
        multiZone: false,
        leds14: Array(14).fill("#1c2432"),
        leftHex: "#1c2432",
        rightHex: "#1c2432",
        dockHex: "#1c2432",
        glowOpacity: 0,
      };
    }
    const br = Math.max(0.14, clamp(cfg.brightness, 0, 100) / 100);
    if (cfg.mode === 0) {
      const hx = rgbHex(cfg.r * br, cfg.g * br, cfg.b * br);
      return {
        active: true,
        multiZone: false,
        leds14: Array(14).fill(hx),
        leftHex: hx,
        rightHex: hx,
        dockHex: hx,
        glowOpacity: 0.72 * br,
      };
    }

    const u = ((phaseRad / (2 * Math.PI)) % 1 + 1) % 1;
    if (cfg.mode === 1) {
      const wave = 1.0 - Math.abs(2.0 * u - 1.0);
      const k = br * wave;
      const hx = rgbHex(cfg.r * k, cfg.g * k, cfg.b * k);
      return {
        active: true,
        multiZone: false,
        leds14: Array(14).fill(hx),
        leftHex: hx,
        rightHex: hx,
        dockHex: hx,
        glowOpacity: 0.78 * k,
      };
    }
    if (cfg.mode === 2) {
      const pos = u * 6;
      const f0 = Math.floor(pos) % 6;
      const f1 = (f0 + 1) % 6;
      const t = pos - Math.floor(pos);
      const hx = lerpRgbHex(RAINBOW_6[f0], RAINBOW_6[f1], t, br);
      return {
        active: true,
        multiZone: false,
        leds14: Array(14).fill(hx),
        leftHex: hx,
        rightHex: hx,
        dockHex: hx,
        glowOpacity: 0.74 * br,
      };
    }

    // Mode 3: Cascada (12 frames x 14 LEDs from firmware table 0x29db8)
    const pos = u * 12;
    const f0 = Math.floor(pos) % 12;
    const f1 = (f0 + 1) % 12;
    const t = pos - Math.floor(pos);
    const leds14 = [];
    for (let i = 0; i < 7; i++) {
      leds14.push(
        lerpRgbHex(
          WATERFALL_12[(f0 + WATERFALL_L_OFFS[i]) % 12],
          WATERFALL_12[(f1 + WATERFALL_L_OFFS[i]) % 12],
          t,
          br
        )
      );
    }
    for (let i = 0; i < 7; i++) {
      leds14.push(
        lerpRgbHex(
          WATERFALL_12[(f0 + WATERFALL_R_OFFS[i]) % 12],
          WATERFALL_12[(f1 + WATERFALL_R_OFFS[i]) % 12],
          t,
          br
        )
      );
    }
    return {
      active: true,
      multiZone: true,
      leds14,
      leftHex: leds14[3],
      rightHex: leds14[10],
      dockHex: leds14[3],
      glowOpacity: 0.76 * br,
    };
  }

  let _uidCounter = 0;

  class D10SvgWidget {
    constructor(hostEl, options = {}) {
      this.hostEl = hostEl;
      this.onSelect = options.onSelect || null;
      this.side = "front";
      this.showDock = false;
      this.selectedCtrl = null;
      this.uid = "d10_" + (++_uidCounter);
      this._buildSvg();
    }

    _buildSvg() {
      const id = this.uid;
      this.hostEl.innerHTML = `
<svg class="d10-svg" viewBox="0 0 560 400" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <radialGradient id="${id}_stageGlow" cx="50%" cy="46%" r="48%">
      <stop offset="0%" stop-color="#1e3354" stop-opacity="0.55"/>
      <stop offset="100%" stop-color="#070a10" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="${id}_bodyGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#273244"/>
      <stop offset="45%" stop-color="#1a2230"/>
      <stop offset="100%" stop-color="#121824"/>
    </linearGradient>
    <linearGradient id="${id}_faceGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#2c384d"/>
      <stop offset="100%" stop-color="#1a2332"/>
    </linearGradient>
    <linearGradient id="${id}_gripWindow" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0e141f" stop-opacity="0.92"/>
      <stop offset="100%" stop-color="#0a0e16" stop-opacity="0.95"/>
    </linearGradient>
    <linearGradient id="${id}_bumperGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#3c4b64"/>
      <stop offset="100%" stop-color="#253042"/>
    </linearGradient>
    <filter id="${id}_shadow" x="-20%" y="-20%" width="140%" height="145%">
      <feDropShadow dx="0" dy="14" stdDeviation="12" flood-color="#000000" flood-opacity="0.72"/>
    </filter>
    <filter id="${id}_rgbBloom" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur stdDeviation="8" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
    <linearGradient id="${id}_leftGrad" x1="90" y1="184" x2="150" y2="252" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#00d4ff"/><stop offset="17%" stop-color="#00d4ff"/><stop offset="33%" stop-color="#00d4ff"/>
      <stop offset="50%" stop-color="#00d4ff"/><stop offset="67%" stop-color="#00d4ff"/><stop offset="83%" stop-color="#00d4ff"/>
      <stop offset="100%" stop-color="#00d4ff"/>
    </linearGradient>
    <linearGradient id="${id}_rightGrad" x1="470" y1="184" x2="410" y2="252" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#00d4ff"/><stop offset="17%" stop-color="#00d4ff"/><stop offset="33%" stop-color="#00d4ff"/>
      <stop offset="50%" stop-color="#00d4ff"/><stop offset="67%" stop-color="#00d4ff"/><stop offset="83%" stop-color="#00d4ff"/>
      <stop offset="100%" stop-color="#00d4ff"/>
    </linearGradient>
  </defs>

  <ellipse cx="280" cy="184" rx="240" ry="150" fill="url(#${id}_stageGlow)"/>

  <!-- Optional Synchronized Charging Dock -->
  <g class="dock-group hidden" data-role="dock">
    <polygon points="196,336 364,336 382,380 178,380" fill="#17202e" stroke="#475569" stroke-width="1.5"/>
    <polygon points="205,342 355,342 368,372 192,372" fill="#0f1520"/>
    <path d="M 225,349 L 280,373 L 335,349" fill="none" data-rgb="dock-bloom" stroke="#00d4ff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" opacity="0.5" filter="url(#${id}_rgbBloom)"/>
    <path d="M 225,349 L 280,373 L 335,349" fill="none" data-rgb="dock-core" stroke="#00d4ff" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>
  </g>

  <!-- FRONT VIEW -->
  <g data-view="front" filter="url(#${id}_shadow)">
    <!-- Analog Triggers LT / RT peeking at top -->
    <g class="ctrl-hit" data-ctrl="LT">
      <path d="M 118,86 L 128,48 Q 152,41 182,48 L 190,82 Z" fill="#273244" stroke="#5b6d88" stroke-width="1.5"/>
      <rect x="134" y="53" width="0" height="5" rx="2.5" fill="#00d4ff" data-trig="LT"/>
      <text x="155" y="42" text-anchor="middle" fill="#8a9bb2" font-size="10" font-weight="700">LT</text>
      <circle cx="155" cy="64" r="18" class="press-ring" data-press="LT"/>
    </g>
    <g class="ctrl-hit" data-ctrl="RT">
      <path d="M 442,86 L 432,48 Q 408,41 378,48 L 370,82 Z" fill="#273244" stroke="#5b6d88" stroke-width="1.5"/>
      <rect x="426" y="53" width="0" height="5" rx="2.5" fill="#00d4ff" data-trig="RT"/>
      <text x="405" y="42" text-anchor="middle" fill="#8a9bb2" font-size="10" font-weight="700">RT</text>
      <circle cx="405" cy="64" r="18" class="press-ring" data-press="RT"/>
    </g>

    <!-- Bumpers LB / RB -->
    <g class="ctrl-hit" data-ctrl="LB">
      <path d="M 103,104 C 110,72 158,64 198,74 L 196,94 L 106,112 Z" fill="url(#${id}_bumperGrad)" stroke="#64748b" stroke-width="1.5"/>
      <circle cx="150" cy="84" r="14" class="press-ring" data-press="LB"/>
    </g>
    <g class="ctrl-hit" data-ctrl="RB">
      <path d="M 457,104 C 450,72 402,64 362,74 L 364,94 L 454,112 Z" fill="url(#${id}_bumperGrad)" stroke="#64748b" stroke-width="1.5"/>
      <circle cx="410" cy="84" r="14" class="press-ring" data-press="RB"/>
    </g>

    <!-- Main Sculpted EasySMX D10 Body Silhouette -->
    <path d="M 280,74 C 334,74 378,76 418,90 C 450,101 472,130 486,184 C 498,232 508,278 494,314 C 483,339 456,342 436,324 C 412,302 388,266 346,257 C 322,252 300,252 280,252 C 260,252 238,252 214,257 C 172,266 148,302 124,324 C 104,342 77,339 66,314 C 52,278 62,232 74,184 C 88,130 110,101 142,90 C 182,76 226,74 280,74 Z"
      fill="url(#${id}_bodyGrad)" stroke="#586a85" stroke-width="2"/>

    <!-- Subtle Faceplate Inner Seam -->
    <path d="M 280,81 C 328,81 368,84 404,96 C 430,105 448,128 456,172 L 420,214 C 392,240 356,246 280,246 C 204,246 168,240 140,214 L 104,172 C 112,128 130,105 156,96 C 192,84 232,81 280,81 Z"
      fill="url(#${id}_faceGrad)" stroke="#3e4f68" stroke-width="1.2" opacity="0.88"/>

    <!-- Translucent Smoked Polycarbonate Lower Grips -->
    <path d="M 94,192 C 77,228 67,274 77,308 C 85,326 105,329 121,313 C 141,293 158,262 172,246 L 136,214 Z"
      fill="url(#${id}_gripWindow)" stroke="#3b4c66" stroke-width="1.3"/>
    <path d="M 466,192 C 483,228 493,274 483,308 C 475,326 455,329 439,313 C 419,293 402,262 388,246 L 424,214 Z"
      fill="url(#${id}_gripWindow)" stroke="#3b4c66" stroke-width="1.3"/>

    <!-- Visible Internal Eccentric Rumble Motors inside translucent grips -->
    <g data-rumble="left" transform="translate(106,258) rotate(17)">
      <rect x="-10" y="-22" width="20" height="26" rx="4" fill="#1e293b" stroke="#475569" stroke-width="1.2"/>
      <path d="M -15,5 L 15,5 A 15,15 0 0 1 -15,5 Z" fill="#94a3b8" opacity="0.72"/>
    </g>
    <g data-rumble="right" transform="translate(454,258) rotate(-17)">
      <rect x="-10" y="-22" width="20" height="26" rx="4" fill="#1e293b" stroke="#475569" stroke-width="1.2"/>
      <path d="M -12,5 L 12,5 A 12,12 0 0 1 -12,5 Z" fill="#94a3b8" opacity="0.72"/>
    </g>

    <!-- Soft Ambient RGB Diffusion inside translucent grips -->
    <ellipse cx="112" cy="248" rx="28" ry="42" transform="rotate(18 112 248)" data-rgb="left-bleed" fill="#00d4ff" opacity="0.24" filter="url(#${id}_rgbBloom)"/>
    <ellipse cx="448" cy="248" rx="28" ry="42" transform="rotate(-18 448 248)" data-rgb="right-bleed" fill="#00d4ff" opacity="0.24" filter="url(#${id}_rgbBloom)"/>

    <!-- Characteristic D10 Angled Light-Pipe Strips on Front Grip Seams -->
    <path d="M 90,184 Q 124,212 150,252" fill="none" stroke="#0c111a" stroke-width="8" stroke-linecap="round"/>
    <path d="M 470,184 Q 436,212 410,252" fill="none" stroke="#0c111a" stroke-width="8" stroke-linecap="round"/>
    <path d="M 90,184 Q 124,212 150,252" fill="none" data-rgb="left-bloom" stroke="#00d4ff" stroke-width="9" stroke-linecap="round" opacity="0.65" filter="url(#${id}_rgbBloom)"/>
    <path d="M 470,184 Q 436,212 410,252" fill="none" data-rgb="right-bloom" stroke="#00d4ff" stroke-width="9" stroke-linecap="round" opacity="0.65" filter="url(#${id}_rgbBloom)"/>
    <path d="M 90,184 Q 124,212 150,252" fill="none" data-rgb="left-core" stroke="#00d4ff" stroke-width="4.4" stroke-linecap="round"/>
    <path d="M 470,184 Q 436,212 410,252" fill="none" data-rgb="right-core" stroke="#00d4ff" stroke-width="4.4" stroke-linecap="round"/>

    <!-- Center Cluster: Home (status LED), Select (-), Start (+), M Button -->
    <g class="ctrl-hit" data-ctrl="Home">
      <circle cx="280" cy="116" r="14" fill="#182130" stroke="#94a3b8" stroke-width="1.6"/>
      <text x="280" y="120" text-anchor="middle" fill="#cbd5e1" font-size="11" font-weight="800">D</text>
      <circle cx="280" cy="116" r="16" class="press-ring" data-press="Home"/>
    </g>
    <g class="ctrl-hit" data-ctrl="Select">
      <circle cx="238" cy="150" r="9.5" fill="#1c2638" stroke="#64748b" stroke-width="1.5"/>
      <rect x="234" y="149" width="8" height="2" rx="1" fill="#cbd5e1"/>
      <circle cx="238" cy="150" r="12" class="press-ring" data-press="Select"/>
    </g>
    <g class="ctrl-hit" data-ctrl="Start">
      <circle cx="322" cy="150" r="9.5" fill="#1c2638" stroke="#64748b" stroke-width="1.5"/>
      <path d="M 318,150 h 8 M 322,146 v 8" stroke="#cbd5e1" stroke-width="1.8" stroke-linecap="round"/>
      <circle cx="322" cy="150" r="12" class="press-ring" data-press="Start"/>
    </g>
    <g>
      <circle cx="280" cy="176" r="8.5" fill="#182130" stroke="#00d4ff" stroke-opacity="0.55" stroke-width="1.3"/>
      <text x="280" y="179" text-anchor="middle" fill="#7dd3fc" font-size="8.5" font-weight="800">M</text>
    </g>
    <text x="280" y="210" text-anchor="middle" fill="#64748b" font-size="9" font-weight="700" letter-spacing="1.6">EASYSMX</text>

    <!-- Left TMR Stick (LS) -->
    <g class="ctrl-hit" data-ctrl="LS">
      <circle cx="172" cy="152" r="34" fill="#0d121c" stroke="#475569" stroke-width="2"/>
      <circle cx="172" cy="152" r="27" fill="none" stroke="#1e293b" stroke-width="1.5"/>
      <g data-stick="LS" transform="translate(0,0)">
        <circle cx="172" cy="152" r="23" fill="#2c374b" stroke="#8597b3" stroke-width="1.6"/>
        <circle cx="172" cy="152" r="17" fill="#1c2434" stroke="#475569" stroke-width="1.2"/>
        <circle cx="172" cy="152" r="8" fill="none" stroke="#00d4ff" stroke-opacity="0.45" stroke-width="1.4"/>
        <circle cx="172" cy="152" r="24" class="press-ring" data-press="LS"/>
      </g>
    </g>

    <!-- Right TMR Stick (RS) -->
    <g class="ctrl-hit" data-ctrl="RS">
      <circle cx="346" cy="214" r="34" fill="#0d121c" stroke="#475569" stroke-width="2"/>
      <circle cx="346" cy="214" r="27" fill="none" stroke="#1e293b" stroke-width="1.5"/>
      <g data-stick="RS" transform="translate(0,0)">
        <circle cx="346" cy="214" r="23" fill="#2c374b" stroke="#8597b3" stroke-width="1.6"/>
        <circle cx="346" cy="214" r="17" fill="#1c2434" stroke="#475569" stroke-width="1.2"/>
        <circle cx="346" cy="214" r="8" fill="none" stroke="#00d4ff" stroke-opacity="0.45" stroke-width="1.4"/>
        <circle cx="346" cy="214" r="24" class="press-ring" data-press="RS"/>
      </g>
    </g>

    <!-- EasyPos Floating 8-Way D-Pad -->
    <g>
      <circle cx="216" cy="214" r="31" fill="#0d121c" stroke="#475569" stroke-width="1.6"/>
      <rect x="206" y="188" width="20" height="52" rx="4" fill="#2b364a" stroke="#64748b" stroke-width="1.2"/>
      <rect x="190" y="204" width="52" height="20" rx="4" fill="#2b364a" stroke="#64748b" stroke-width="1.2"/>
      <circle cx="216" cy="214" r="8" fill="#1b2434"/>
      <g class="ctrl-hit" data-ctrl="D_UP"><circle cx="216" cy="195" r="10" fill="transparent"/><circle cx="216" cy="195" r="9" class="press-ring" data-press="D_UP"/></g>
      <g class="ctrl-hit" data-ctrl="D_DOWN"><circle cx="216" cy="233" r="10" fill="transparent"/><circle cx="216" cy="233" r="9" class="press-ring" data-press="D_DOWN"/></g>
      <g class="ctrl-hit" data-ctrl="D_LEFT"><circle cx="197" cy="214" r="10" fill="transparent"/><circle cx="197" cy="214" r="9" class="press-ring" data-press="D_LEFT"/></g>
      <g class="ctrl-hit" data-ctrl="D_RIGHT"><circle cx="235" cy="214" r="10" fill="transparent"/><circle cx="235" cy="214" r="9" class="press-ring" data-press="D_RIGHT"/></g>
    </g>

    <!-- Mechanical ABXY Face Buttons -->
    <g class="ctrl-hit" data-ctrl="Y">
      <circle cx="388" cy="122" r="14" fill="#161f2e" stroke="#fbbf24" stroke-width="2"/>
      <text x="388" y="126.5" text-anchor="middle" fill="#fbbf24" font-size="13" font-weight="800">Y</text>
      <circle cx="388" cy="122" r="16" class="press-ring" data-press="Y"/>
    </g>
    <g class="ctrl-hit" data-ctrl="B">
      <circle cx="418" cy="152" r="14" fill="#161f2e" stroke="#f87171" stroke-width="2"/>
      <text x="418" y="156.5" text-anchor="middle" fill="#f87171" font-size="13" font-weight="800">B</text>
      <circle cx="418" cy="152" r="16" class="press-ring" data-press="B"/>
    </g>
    <g class="ctrl-hit" data-ctrl="A">
      <circle cx="388" cy="182" r="14" fill="#161f2e" stroke="#34d399" stroke-width="2"/>
      <text x="388" y="186.5" text-anchor="middle" fill="#34d399" font-size="13" font-weight="800">A</text>
      <circle cx="388" cy="182" r="16" class="press-ring" data-press="A"/>
    </g>
    <g class="ctrl-hit" data-ctrl="X">
      <circle cx="358" cy="152" r="14" fill="#161f2e" stroke="#60a5fa" stroke-width="2"/>
      <text x="358" y="156.5" text-anchor="middle" fill="#60a5fa" font-size="13" font-weight="800">X</text>
      <circle cx="358" cy="152" r="16" class="press-ring" data-press="X"/>
    </g>

    <!-- Front selection ring -->
    <circle cx="-100" cy="-100" r="20" class="sel-ring hidden" data-role="selRingFront"/>
  </g>

  <!-- REAR VIEW (horizontally mirrored: flipping controller places M2/RT on left, M1/LT on right) -->
  <g data-view="rear" class="hidden" filter="url(#${id}_shadow)">
    <!-- Rear Triggers + Trigger Lock Housings -->
    <g class="ctrl-hit" data-ctrl="RT">
      <path d="M 118,86 L 128,48 Q 152,41 182,48 L 190,82 Z" fill="#2c384b" stroke="#64748b" stroke-width="1.5"/>
      <rect x="134" y="53" width="0" height="5" rx="2.5" fill="#00d4ff" data-trig="RT-rear"/>
      <text x="155" y="42" text-anchor="middle" fill="#8a9bb2" font-size="10" font-weight="700">RT</text>
      <circle cx="155" cy="64" r="18" class="press-ring" data-press="RT"/>
    </g>
    <g class="ctrl-hit" data-ctrl="LT">
      <path d="M 442,86 L 432,48 Q 408,41 378,48 L 370,82 Z" fill="#2c384b" stroke="#64748b" stroke-width="1.5"/>
      <rect x="426" y="53" width="0" height="5" rx="2.5" fill="#00d4ff" data-trig="LT-rear"/>
      <text x="405" y="42" text-anchor="middle" fill="#8a9bb2" font-size="10" font-weight="700">LT</text>
      <circle cx="405" cy="64" r="18" class="press-ring" data-press="LT"/>
    </g>

    <path d="M 280,74 C 334,74 378,76 418,90 C 450,101 472,130 486,184 C 498,232 508,278 494,314 C 483,339 456,342 436,324 C 412,302 388,266 346,257 C 322,252 300,252 280,252 C 260,252 238,252 214,257 C 172,266 148,302 124,324 C 104,342 77,339 66,314 C 52,278 62,232 74,184 C 88,130 110,101 142,90 C 182,76 226,74 280,74 Z"
      fill="#151d2a" stroke="#586a85" stroke-width="2"/>

    <!-- Trigger Locks (Mirrored: RT on Left, LT on Right) -->
    <rect x="138" y="96" width="38" height="22" rx="6" fill="#0d131d" stroke="#475569" stroke-width="1.2"/>
    <rect x="143" y="101" width="16" height="12" rx="4" fill="#00d4ff" opacity="0.8"/>
    <text x="157" y="131" text-anchor="middle" fill="#64748b" font-size="8.5" font-weight="700">LOCK RT</text>

    <rect x="384" y="96" width="38" height="22" rx="6" fill="#0d131d" stroke="#475569" stroke-width="1.2"/>
    <rect x="401" y="101" width="16" height="12" rx="4" fill="#00d4ff" opacity="0.8"/>
    <text x="403" y="131" text-anchor="middle" fill="#64748b" font-size="8.5" font-weight="700">LOCK LT</text>

    <!-- Center X/D Switch + Dock Pogo Contacts -->
    <rect x="248" y="130" width="64" height="58" rx="9" fill="#101723" stroke="#3e4f68" stroke-width="1.2"/>
    <text x="280" y="147" text-anchor="middle" fill="#8a9bb2" font-size="9" font-weight="700">X / D MODE</text>
    <rect x="262" y="156" width="36" height="16" rx="8" fill="#090d14" stroke="#475569"/>
    <rect x="280" y="159" width="14" height="10" rx="5" fill="#10b981"/>
    <g fill="#d4af37" opacity="0.85">
      <circle cx="262" cy="230" r="3"/><circle cx="271" cy="230" r="3"/><circle cx="280" cy="230" r="3"/><circle cx="289" cy="230" r="3"/><circle cx="298" cy="230" r="3"/>
    </g>

    <!-- Subtle wrap RGB edge glow along outer grip flanks (Right grip LEDs appear on left when flipped) -->
    <path d="M 88,186 C 78,214 73,238 72,262" fill="none" data-rgb="right-bloom" stroke="#00d4ff" stroke-width="7" stroke-linecap="round" opacity="0.5" filter="url(#${id}_rgbBloom)"/>
    <path d="M 472,186 C 482,214 487,238 488,262" fill="none" data-rgb="left-bloom" stroke="#00d4ff" stroke-width="7" stroke-linecap="round" opacity="0.5" filter="url(#${id}_rgbBloom)"/>
    <path d="M 88,186 C 78,214 73,238 72,262" fill="none" data-rgb="right-core" stroke="#00d4ff" stroke-width="2.5" stroke-linecap="round"/>
    <path d="M 472,186 C 482,214 487,238 488,262" fill="none" data-rgb="left-core" stroke="#00d4ff" stroke-width="2.5" stroke-linecap="round"/>

    <!-- Prominent Ergonomic M2 (Left) & M1 (Right) Back Paddles + Live Callouts -->
    <g class="ctrl-hit" data-ctrl="M2">
      <path d="M 164,174 L 210,166 L 214,218 L 168,226 Z" fill="#233046" stroke="#00d4ff" stroke-width="2"/>
      <text x="190" y="201" text-anchor="middle" fill="#fff" font-size="13" font-weight="800">M2</text>
      <circle cx="190" cy="196" r="24" class="press-ring" data-press="M2"/>
    </g>
    <g class="ctrl-hit" data-ctrl="M1">
      <path d="M 396,174 L 350,166 L 346,218 L 392,226 Z" fill="#233046" stroke="#00d4ff" stroke-width="2"/>
      <text x="370" y="201" text-anchor="middle" fill="#fff" font-size="13" font-weight="800">M1</text>
      <circle cx="370" cy="196" r="24" class="press-ring" data-press="M1"/>
    </g>

    <!-- Callout Leader Badges -->
    <line x1="140" y1="198" x2="166" y2="198" stroke="#00d4ff" stroke-width="1.5"/>
    <rect x="34" y="182" width="106" height="32" rx="8" fill="#0d1524" stroke="#00d4ff" stroke-width="1.4"/>
    <text x="87" y="202" text-anchor="middle" fill="#00d4ff" font-size="11.5" font-weight="700" data-callout="M2">M2 → Y</text>

    <line x1="394" y1="198" x2="420" y2="198" stroke="#00d4ff" stroke-width="1.5"/>
    <rect x="420" y="182" width="106" height="32" rx="8" fill="#0d1524" stroke="#00d4ff" stroke-width="1.4"/>
    <text x="473" y="202" text-anchor="middle" fill="#00d4ff" font-size="11.5" font-weight="700" data-callout="M1">M1 → A</text>

    <circle cx="-100" cy="-100" r="28" class="sel-ring hidden" data-role="selRingRear"/>
  </g>
</svg>
<style>
  .d10-svg .ctrl-hit { cursor: pointer; }
  .d10-svg .ctrl-hit:hover { filter: brightness(1.22); }
  .d10-svg .press-ring { fill: rgba(0, 212, 255, 0.28); stroke: #00d4ff; stroke-width: 2.5; opacity: 0; pointer-events: none; transition: opacity 0.05s; }
  .d10-svg .press-ring.lit { opacity: 1; }
  .d10-svg .sel-ring { fill: rgba(16, 185, 129, 0.14); stroke: #10b981; stroke-width: 2.5; stroke-dasharray: 4 3; pointer-events: none; }
</style>`;

      this.svg = this.hostEl.querySelector("svg");
      this.svg.querySelectorAll(".ctrl-hit").forEach((el) => {
        el.addEventListener("click", () => {
          const cid = el.getAttribute("data-ctrl");
          this.setSelected(cid);
          if (this.onSelect) this.onSelect(cid);
        });
      });
    }

    setSide(side) {
      this.side = side === "rear" ? "rear" : "front";
      this.svg.querySelector('[data-view="front"]').classList.toggle("hidden", this.side !== "front");
      this.svg.querySelector('[data-view="rear"]').classList.toggle("hidden", this.side !== "rear");
      this._refreshSelectedRing();
    }

    setShowDock(show) {
      this.showDock = !!show;
      this.svg.querySelector('[data-role="dock"]').classList.toggle("hidden", !this.showDock);
    }

    setBackCallouts(m1Text, m2Text) {
      const c1 = this.svg.querySelector('[data-callout="M1"]');
      const c2 = this.svg.querySelector('[data-callout="M2"]');
      if (c1) c1.textContent = m1Text;
      if (c2) c2.textContent = m2Text;
    }

    setSelected(cid) {
      this.selectedCtrl = cid;
      this._refreshSelectedRing();
    }

    _refreshSelectedRing() {
      const rF = this.svg.querySelector('[data-role="selRingFront"]');
      const rR = this.svg.querySelector('[data-role="selRingRear"]');
      rF.classList.add("hidden");
      rR.classList.add("hidden");
      if (!this.selectedCtrl) return;
      const target = this.svg.querySelector(`[data-view="${this.side}"] [data-press="${this.selectedCtrl}"]`);
      if (!target) return;
      const ring = this.side === "front" ? rF : rR;
      ring.setAttribute("cx", target.getAttribute("cx"));
      ring.setAttribute("cy", target.getAttribute("cy"));
      ring.setAttribute("r", String(Number(target.getAttribute("r") || 14) + 5));
      ring.classList.remove("hidden");
    }

    applyRgbFrame(rgbCfg, phaseRad) {
      const frame = computeRgbColors(rgbCfg, phaseRad);
      let leftStroke = frame.leftHex;
      let rightStroke = frame.rightHex;
      if (frame.active && frame.multiZone) {
        const lgStops = this.svg.querySelectorAll(`#${this.uid}_leftGrad stop`);
        const rgStops = this.svg.querySelectorAll(`#${this.uid}_rightGrad stop`);
        for (let i = 0; i < 7; i++) {
          if (lgStops[i]) lgStops[i].setAttribute("stop-color", frame.leds14[i]);
          if (rgStops[i]) rgStops[i].setAttribute("stop-color", frame.leds14[7 + i]);
        }
        leftStroke = `url(#${this.uid}_leftGrad)`;
        rightStroke = `url(#${this.uid}_rightGrad)`;
      }

      this.svg.querySelectorAll('[data-view="front"] [data-rgb="left-core"]').forEach((el) => el.setAttribute("stroke", leftStroke));
      this.svg.querySelectorAll('[data-view="front"] [data-rgb="right-core"]').forEach((el) => el.setAttribute("stroke", rightStroke));
      this.svg.querySelectorAll('[data-view="front"] [data-rgb="left-bloom"]').forEach((el) => {
        el.setAttribute("stroke", leftStroke);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity) : "0");
      });
      this.svg.querySelectorAll('[data-view="front"] [data-rgb="right-bloom"]').forEach((el) => {
        el.setAttribute("stroke", rightStroke);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity) : "0");
      });
      this.svg.querySelectorAll('[data-view="rear"] [data-rgb="left-core"]').forEach((el) => el.setAttribute("stroke", frame.leftHex));
      this.svg.querySelectorAll('[data-view="rear"] [data-rgb="right-core"]').forEach((el) => el.setAttribute("stroke", frame.rightHex));
      this.svg.querySelectorAll('[data-view="rear"] [data-rgb="left-bloom"]').forEach((el) => {
        el.setAttribute("stroke", frame.leftHex);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity) : "0");
      });
      this.svg.querySelectorAll('[data-view="rear"] [data-rgb="right-bloom"]').forEach((el) => {
        el.setAttribute("stroke", frame.rightHex);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity) : "0");
      });
      this.svg.querySelectorAll('[data-rgb="left-bleed"]').forEach((el) => {
        el.setAttribute("fill", frame.leftHex);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity * 0.34) : "0");
      });
      this.svg.querySelectorAll('[data-rgb="right-bleed"]').forEach((el) => {
        el.setAttribute("fill", frame.rightHex);
        el.setAttribute("opacity", frame.active ? String(frame.glowOpacity * 0.34) : "0");
      });
      const dc = this.svg.querySelector('[data-rgb="dock-core"]');
      const db = this.svg.querySelector('[data-rgb="dock-bloom"]');
      if (dc) dc.setAttribute("stroke", frame.dockHex);
      if (db) {
        db.setAttribute("stroke", frame.dockHex);
        db.setAttribute("opacity", frame.active ? String(frame.glowOpacity * 0.72) : "0");
      }
    }

    applyTelemetry(s) {
      if (!s) {
        this.svg.querySelectorAll(".press-ring.lit").forEach((el) => el.classList.remove("lit"));
        this.svg.querySelector('[data-stick="LS"]').setAttribute("transform", "translate(0,0)");
        this.svg.querySelector('[data-stick="RS"]').setAttribute("transform", "translate(0,0)");
        this.svg.querySelector('[data-trig="LT"]').setAttribute("width", "0");
        this.svg.querySelector('[data-trig="RT"]').setAttribute("width", "0");
        const ltR = this.svg.querySelector('[data-trig="LT-rear"]');
        const rtR = this.svg.querySelector('[data-trig="RT-rear"]');
        if (ltR) ltR.setAttribute("width", "0");
        if (rtR) rtR.setAttribute("width", "0");
        return;
      }
      const ldx = ((s.lx - 128) / 128) * 14;
      const ldy = ((s.ly - 128) / 128) * 14;
      const rdx = ((s.rx - 128) / 128) * 14;
      const rdy = ((s.ry - 128) / 128) * 14;
      this.svg.querySelector('[data-stick="LS"]').setAttribute("transform", `translate(${ldx.toFixed(1)},${ldy.toFixed(1)})`);
      this.svg.querySelector('[data-stick="RS"]').setAttribute("transform", `translate(${rdx.toFixed(1)},${rdy.toFixed(1)})`);

      const ltW = (s.lt / 255) * 44;
      const rtW = (s.rt / 255) * 44;
      this.svg.querySelector('[data-trig="LT"]').setAttribute("width", ltW.toFixed(1));
      const rtBar = this.svg.querySelector('[data-trig="RT"]');
      rtBar.setAttribute("x", (426 - rtW).toFixed(1));
      rtBar.setAttribute("width", rtW.toFixed(1));
      const rtRear = this.svg.querySelector('[data-trig="RT-rear"]');
      if (rtRear) rtRear.setAttribute("width", rtW.toFixed(1));
      const ltRear = this.svg.querySelector('[data-trig="LT-rear"]');
      if (ltRear) {
        ltRear.setAttribute("x", (426 - ltW).toFixed(1));
        ltRear.setAttribute("width", ltW.toFixed(1));
      }

      const map = {
        A: (s.b4 & 0x10) !== 0,
        B: (s.b4 & 0x20) !== 0,
        X: (s.b4 & 0x40) !== 0,
        Y: (s.b4 & 0x80) !== 0,
        Select: (s.b4 & 0x04) !== 0,
        Start: (s.b4 & 0x08) !== 0,
        LB: (s.b5 & 0x01) !== 0,
        RB: (s.b5 & 0x02) !== 0,
        LT: (s.b5 & 0x04) !== 0 || s.lt > 25,
        RT: (s.b5 & 0x08) !== 0 || s.rt > 25,
        LS: (s.b5 & 0x10) !== 0,
        RS: (s.b5 & 0x20) !== 0,
        D_UP: (s.b5 & 0x40) !== 0,
        D_DOWN: (s.b5 & 0x80) !== 0,
        D_LEFT: (s.b6 & 0x01) !== 0,
        D_RIGHT: (s.b6 & 0x02) !== 0,
        Home: (s.b6 & 0x40) !== 0,
      };
      this.svg.querySelectorAll(".press-ring").forEach((el) => {
        const k = el.getAttribute("data-press");
        el.classList.toggle("lit", !!map[k]);
      });
    }

    setRumbleVisual(active, tSec) {
      const lm = this.svg.querySelector('[data-rumble="left"]');
      const rm = this.svg.querySelector('[data-rumble="right"]');
      if (!active) {
        lm.setAttribute("transform", "translate(106,258) rotate(17)");
        rm.setAttribute("transform", "translate(454,258) rotate(-17)");
        return;
      }
      const jx = Math.sin(tSec * 65) * 2.2;
      const jy = Math.cos(tSec * 78) * 1.8;
      lm.setAttribute("transform", `translate(${(106 + jx).toFixed(1)},${(258 + jy).toFixed(1)}) rotate(${(17 + jx * 2).toFixed(1)})`);
      rm.setAttribute("transform", `translate(${(454 - jx).toFixed(1)},${(258 - jy).toFixed(1)}) rotate(${(-17 - jx * 2).toFixed(1)})`);
    }
  }

  global.D10SvgWidget = D10SvgWidget;
  global.computeControllerRgbFrame = computeRgbColors;
  global.rgbCycleSeconds = rgbCycleSeconds;
  global.hsvToRgb = hsvToRgb;
})(window);
