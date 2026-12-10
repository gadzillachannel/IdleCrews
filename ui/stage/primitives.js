/**
 * IdleCrews Stage Primitives, Constants & Future Extension Registry
 *
 * Zero-dependency shared math/drawing helpers + `window.IdleCrewsRegistry`
 * so adding sponsor shirts/jerseys, planted 3D stage flags, hats, back items,
 * hand tools, or custom hologram screen modes later takes ~15 lines with ZERO
 * edits to core engine files.
 */
(function (global) {
  "use strict";

  const PALETTES = [
    { body: "#60a5fa", hi: "#dbeafe", rim: "#1e3a8a", accent: "#38bdf8" },
    { body: "#f472b6", hi: "#fce7f3", rim: "#9d174d", accent: "#fb7185" },
    { body: "#a78bfa", hi: "#ede9fe", rim: "#5b21b6", accent: "#c084fc" },
    { body: "#34d399", hi: "#d1fae5", rim: "#065f46", accent: "#2dd4bf" },
    { body: "#fbbf24", hi: "#fef3c7", rim: "#92400e", accent: "#f59e0b" },
    { body: "#fb923c", hi: "#ffedd5", rim: "#9a3412", accent: "#f97316" },
  ];

  const PROJ_COLORS = [
    { color: "#38bdf8", lightColor: "#0369a1", rgb: "56,189,248" },
    { color: "#c084fc", lightColor: "#7c3aed", rgb: "192,132,252" },
    { color: "#34d399", lightColor: "#047857", rgb: "52,211,153" },
    { color: "#f59e0b", lightColor: "#b45309", rgb: "245,158,11" },
    { color: "#f472b6", lightColor: "#be185d", rgb: "244,114,182" },
    { color: "#2dd4bf", lightColor: "#0f766e", rgb: "45,212,191" },
  ];

  const ACT_INFO = {
    coding:        { color: "#38bdf8", lightColor: "#0369a1", rgb: "56,189,248",  tag: "CODE",     glyphs: ["{ }", "</>", "fn()"] },
    terminal:      { color: "#f59e0b", lightColor: "#b45309", rgb: "245,158,11",  tag: "RUN",      glyphs: [">_", "$", "⚙"] },
    local_ai:      { color: "#4ade80", lightColor: "#15803d", rgb: "74,222,128",  tag: "LOCAL AI", glyphs: ["LOC", "AI", "GPU"] },
    generating:    { color: "#ec4899", lightColor: "#be185d", rgb: "236,72,153",  tag: "GEN ART",  glyphs: ["ART", "IMG", "✦"] },
    web:           { color: "#06b6d4", lightColor: "#0e7490", rgb: "6,182,212",   tag: "WEB",      glyphs: ["WEB", "www", "://"] },
    reading:       { color: "#2dd4bf", lightColor: "#0f766e", rgb: "45,212,191",  tag: "DOCS",     glyphs: ["≡", "MD", "§"] },
    visual_qa:     { color: "#f472b6", lightColor: "#be185d", rgb: "244,114,182", tag: "QA",       glyphs: ["[+]", "px", "◉"] },
    planning:      { color: "#4ade80", lightColor: "#15803d", rgb: "74,222,128",  tag: "PLAN",     glyphs: ["✓", "1.", "2."] },
    thinking:      { color: "#c084fc", lightColor: "#7c3aed", rgb: "192,132,252", tag: "GATHER",   glyphs: ["✦", "◈", "◇"] },
    commanding:    { color: "#fbbf24", lightColor: "#a16207", rgb: "251,191,36",  tag: "CMD",      glyphs: ["⚡", "→", "★"] },
    communicating: { color: "#38bdf8", lightColor: "#0369a1", rgb: "56,189,248",  tag: "SYNC",     glyphs: ["⇄", "💬", "◎"] },
    waiting:       { color: "#facc15", lightColor: "#a16207", rgb: "250,204,21",  tag: "ASK",      glyphs: ["?", "!"] },
    idle:          { color: "#34d399", lightColor: "#047857", rgb: "52,211,153",  tag: "DONE",     glyphs: ["✓"] },
  };

  // Polyfill CanvasRenderingContext2D.prototype.roundRect for Safari < 16.0 (2019 Intel Macs) & older Firefox!
  if (typeof global.CanvasRenderingContext2D !== "undefined" && !global.CanvasRenderingContext2D.prototype.roundRect) {
    global.CanvasRenderingContext2D.prototype.roundRect = function (x, y, w, h, radii) {
      let r = 0;
      if (typeof radii === "number") r = radii;
      else if (Array.isArray(radii) && radii.length > 0) r = Number(radii[0]) || 0;
      if (w < 0) { x += w; w = -w; }
      if (h < 0) { y += h; h = -h; }
      r = Math.max(0, Math.min(r, w * 0.5, h * 0.5));
      this.moveTo(x + r, y);
      this.arcTo(x + w, y, x + w, y + h, r);
      this.arcTo(x + w, y + h, x, y + h, r);
      this.arcTo(x, y + h, x, y, r);
      this.arcTo(x, y, x + w, y, r);
      this.closePath();
      return this;
    };
  }

  const UI_FONT = "system-ui, -apple-system, 'Segoe UI', 'Sukhumvit Set', 'Leelawadee UI', 'Hiragino Sans', 'Yu Gothic UI', 'PingFang SC', 'Microsoft YaHei UI', 'Apple SD Gothic Neo', 'Malgun Gothic', 'Noto Sans Thai', 'Noto Sans CJK JP', 'Noto Sans CJK SC', 'Noto Sans CJK KR', sans-serif";
  const AVATAR_THEMES = ["smart_mix", "random_mix", "explorer", "critter", "astro", "classic"];

  // 0-token local topic matchers (disabled automatically in Privacy: Minimal!)
  const TOPIC_RULES = [
    { topic: "art",   re: /(video|vfx|art|design|youtube|tiktok|reel|render|illust|photo|draw|edit|anim|music|audio|วิดีโอ|ภาพ|ดีไซน์|ตัดต่อ|ช่อง|กราฟิก|デザイン|動画|画像|イラスト|編集|音楽|设计|视频|图片|剪辑|插画|디자인|영상|이미지|편집|그림)/i },
    { topic: "study", re: /(english|japanese|tutor|learn|study|doc|read|book|exam|course|vocab|grammar|jlpt|kanji|ภาษา|เรียน|หนังสือ|ติว|สอบ|อ่าน|学習|勉強|英語|日本語|読書|試験|単語|学习|英语|日语|读书|考试|教程|공부|학습|영어|일본어|독서|시험)/i },
    { topic: "life",  re: /(life|plan|finance|mind|psych|health|habit|diary|personal|tax|money|invest|chill|วางแผน|ชีวิต|จิตวิทยา|การเงิน|สุขภาพ|ส่วนตัว|生活|計画|健康|日記|家計|投資|税金|个人|生活|计划|财务|健康|日记|개인|계획|건강|일기|재무|투자)/i },
    { topic: "data",  re: /(analytic|data|metric|gpu|server|local.?ai|ollama|comfy|lm.?studio|quant|bench|stock|trade|db|sql|สถิติ|ข้อมูล|เซิร์ฟเวอร์|หุ้น|データ|分析|統計|サーバー|株価|数据|分析|统计|服务器|股票|데이터|분석|통계|서버|주식)/i },
    { topic: "dev",   re: /(dev|code|app|web|fix|bug|build|cli|ide|engine|overlay|api|script|git|test|qa|idlecrews|python|js|ts|rust|โค้ด|โปรแกรม|เว็บ|แอป|開発|コード|バグ|修正|テスト|アプリ|开发|代码|修复|测试|程序|개발|코드|버그|수정|테스트|앱)/i },
  ];

  const REDACTED_BUCKET_RE = /^(private|finance|health|personal)(\s+#\d+)?$/i;
  const THAI_COMB_RE = /[\u0e31\u0e33\u0e34-\u0e3a\u0e47-\u0e4e]/;

  function safeModIdx(val, len) {
    if (!len || len <= 0) return 0;
    const n = Number(val);
    if (!Number.isFinite(n)) return 0;
    const i = Math.trunc(n);
    return ((i % len) + len) % len;
  }

  function getActInfo(key) {
    return (typeof key === "string" && Object.prototype.hasOwnProperty.call(ACT_INFO, key))
      ? ACT_INFO[key]
      : ACT_INFO.coding;
  }

  const clamp = (v, lo, hi) => (lo > hi ? (lo + hi) * 0.5 : (v < lo ? lo : v > hi ? hi : v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const lerpAngle = (a, b, t) => a + Math.atan2(Math.sin(b - a), Math.cos(b - a)) * t;
  const easeOut = (t) => 1 - Math.pow(1 - clamp(t, 0, 1), 3);

  function hashStr(s) {
    let h = 2166136261;
    const str = String(s || "");
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return Math.abs(h);
  }

  const _graphemeSeg = (typeof Intl !== "undefined" && typeof Intl.Segmenter === "function")
    ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
    : null;
  const CLUSTER_EXT_RE = /[\u200d\ufe0e\ufe0f\u0e31\u0e33\u0e34-\u0e3a\u0e47-\u0e4e\u{1f3fb}-\u{1f3ff}\p{M}]/u;

  function trimLabel(s, max) {
    const raw = String(s || "").trim();
    if (!raw) return "";
    if (_graphemeSeg) {
      const segs = Array.from(_graphemeSeg.segment(raw), (x) => x.segment);
      if (segs.length <= max) return raw;
      let end = Math.max(1, max - 1);
      // Avoid splitting Thai sara-aa (\u0e32) immediately following a tone mark (\u0e48-\u0e4b)
      if (end < segs.length && segs[end] === "\u0e32" && /[\u0e48-\u0e4b]$/.test(segs[end - 1])) {
        end = Math.max(1, end - 1);
      }
      const cut = segs.slice(0, end).join("").replace(/[\u0e40-\u0e44.\s·\-&,:/|(…]+$/, "");
      return `${cut || segs.slice(0, Math.max(1, max - 1)).join("").trim()}…`;
    }
    const chars = Array.from(raw);
    if (chars.length <= max) return chars.join("");
    let end = Math.max(1, max - 1);
    while (end > 0 && end < chars.length && (CLUSTER_EXT_RE.test(chars[end]) || chars[end - 1] === "\u200d" || (chars[end] === "\u0e32" && /[\u0e48-\u0e4b]/.test(chars[end - 1])))) {
      end--;
      while (end > 0 && (CLUSTER_EXT_RE.test(chars[end - 1]) || chars[end - 1] === "\u200d")) end--;
      if (end > 0) end--;
    }
    const cut = chars.slice(0, end).join("").replace(/[\u0e40-\u0e44.\s·\-&,:/|(…\u200d]+$/, "");
    return `${cut || chars.slice(0, Math.max(1, max - 1)).join("").trim()}…`;
  }

  function mixHex(hex1, hex2, t) {
    const parse = (h) => {
      if (typeof h !== "string") return [255, 255, 255];
      let s = h.trim().replace(/^#/, "");
      if (s.length === 3) s = s[0] + s[0] + s[1] + s[1] + s[2] + s[2];
      if (s.length < 6) return [255, 255, 255];
      const r = parseInt(s.slice(0, 2), 16);
      const g = parseInt(s.slice(2, 4), 16);
      const b = parseInt(s.slice(4, 6), 16);
      return [Number.isFinite(r) ? r : 255, Number.isFinite(g) ? g : 255, Number.isFinite(b) ? b : 255];
    };
    const u = clamp(Number.isFinite(Number(t)) ? Number(t) : 0, 0, 1);
    const a = parse(hex1), b = parse(hex2);
    return `rgb(${Math.round(lerp(a[0], b[0], u))},${Math.round(lerp(a[1], b[1], u))},${Math.round(lerp(a[2], b[2], u))})`;
  }

  // Smooth squishy pear-mochi contour (wider plush cheeks, soft rounded crown — Chroma-Key crisp!)
  function mochiHeadPath(ctx, cx, cy, rx, ry, cheekBulge = 0.085) {
    if (!Number.isFinite(cx) || !Number.isFinite(cy) || !Number.isFinite(rx) || !Number.isFinite(ry) || rx <= 0 || ry <= 0) {
      return;
    }
    if (cheekBulge <= 0.001) {
      ctx.beginPath();
      ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
      return;
    }
    const topY = cy - ry, botY = cy + ry;
    const wTop = rx * (1 - cheekBulge * 0.45);
    const wBot = rx * (1 + cheekBulge);
    ctx.beginPath();
    ctx.moveTo(cx, topY);
    ctx.bezierCurveTo(cx + wTop * 0.62, topY, cx + wBot, cy - ry * 0.25, cx + wBot, cy + ry * 0.14);
    ctx.bezierCurveTo(cx + wBot, cy + ry * 0.72, cx + rx * 0.56, botY, cx, botY);
    ctx.bezierCurveTo(cx - rx * 0.56, botY, cx - wBot, cy + ry * 0.72, cx - wBot, cy + ry * 0.14);
    ctx.bezierCurveTo(cx - wBot, cy - ry * 0.25, cx - wTop * 0.62, topY, cx, topY);
    ctx.closePath();
  }

  // True 3D tapered plush capsule between projected points p0 (r0) and p1 (r1).
  // Automatically foreshortens cleanly into a plump sphere when pointing straight toward camera!
  // Optional opts:
  //   - openStart: leave p0 root arc unstroked so near shoulders/thighs/bunny ears blend seamlessly into body/head
  //   - openEnd:   leave p1 tip arc unstroked when seamlessly joined to a plump round paw/bootie
  function drawTaperedCapsule(ctx, p0, p1, r0, r1, fillCol, hiCol, rimCol, cuffCol = null, opts = null) {
    if (!p0 || !p1 || !Number.isFinite(p0.sx) || !Number.isFinite(p0.sy) || !Number.isFinite(p1.sx) || !Number.isFinite(p1.sy)) return;
    if (!Number.isFinite(r0) || !Number.isFinite(r1) || r0 <= 0.05 || r1 <= 0.05) return;
    const dx = p1.sx - p0.sx, dy = p1.sy - p0.sy;
    const dist = Math.hypot(dx, dy);
    const midX = (p0.sx + p1.sx) * 0.5, midY = (p0.sy + p1.sy) * 0.5;
    const maxR = Math.max(r0, r1);
    const openStart = Boolean(opts && opts.openStart);
    const openEnd = Boolean(opts && opts.openEnd);
    ctx.save();
    const g = ctx.createRadialGradient(
      midX - maxR * 0.42, midY - maxR * 0.48, maxR * 0.10,
      midX, midY, Math.max(dist * 0.65, maxR) * 1.15
    );
    g.addColorStop(0, "#ffffff");
    g.addColorStop(0.24, hiCol);
    g.addColorStop(0.76, fillCol);
    g.addColorStop(1, rimCol);
    ctx.fillStyle = g;
    ctx.strokeStyle = rimCol;
    ctx.lineWidth = Math.max(1.0, maxR * 0.22);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";

    if (dist <= Math.abs(r1 - r0) + 0.6) {
      const cx = r1 >= r0 ? p1.sx : p0.sx, cy = r1 >= r0 ? p1.sy : p0.sy;
      ctx.beginPath(); ctx.arc(cx, cy, maxR, 0, Math.PI * 2); ctx.fill();
      if (!(openStart && r0 >= r1) && !(openEnd && r1 > r0)) {
        ctx.stroke();
      }
    } else {
      const ang = Math.atan2(dy, dx);
      const off = Math.acos(clamp((r0 - r1) / dist, -0.96, 0.96));
      const a0Start = ang + off;
      const a0End = ang + Math.PI * 2 - off;
      const a1Start = ang - off;
      const a1End = ang + off;

      ctx.beginPath();
      ctx.arc(p0.sx, p0.sy, r0, a0Start, a0End, false);
      ctx.arc(p1.sx, p1.sy, r1, a1Start, a1End, false);
      ctx.closePath();
      ctx.fill();

      if (!openStart && !openEnd) {
        ctx.stroke();
      } else {
        // Stroke ONLY outer shaft sides + closed cap(s) so roots/wrists NEVER stamp harsh dark cut-rings!
        const p0Ax = p0.sx + Math.cos(a0Start) * r0, p0Ay = p0.sy + Math.sin(a0Start) * r0;
        const p0Bx = p0.sx + Math.cos(a0End) * r0,   p0By = p0.sy + Math.sin(a0End) * r0;
        const p1Ax = p1.sx + Math.cos(a1End) * r1,   p1Ay = p1.sy + Math.sin(a1End) * r1;
        const p1Bx = p1.sx + Math.cos(a1Start) * r1, p1By = p1.sy + Math.sin(a1Start) * r1;
        if (!openStart) {
          ctx.beginPath();
          ctx.arc(p0.sx, p0.sy, r0, a0Start, a0End, false);
          ctx.stroke();
        }
        if (!openEnd) {
          ctx.beginPath();
          ctx.arc(p1.sx, p1.sy, r1, a1Start, a1End, false);
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.moveTo(p0Ax, p0Ay); ctx.lineTo(p1Ax, p1Ay);
        ctx.moveTo(p0Bx, p0By); ctx.lineTo(p1Bx, p1By);
        ctx.stroke();
      }

      if (cuffCol && dist > 1.8) {
        const cuffFade = clamp((dist - 1.8) / 3.4, 0, 1);
        const ux = dx / dist, uy = dy / dist;
        const cx = lerp(p0.sx, p1.sx, 0.28), cy = lerp(p0.sy, p1.sy, 0.28);
        const cr = lerp(r0, r1, 0.28) * 1.04;
        ctx.save();
        ctx.globalAlpha *= cuffFade;
        ctx.strokeStyle = cuffCol;
        ctx.lineWidth = Math.max(1.3, cr * 0.34);
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(cx - uy * cr * 0.78, cy + ux * cr * 0.78);
        ctx.lineTo(cx + uy * cr * 0.78, cy - ux * cr * 0.78);
        ctx.stroke();
        ctx.restore();
      }
    }
    ctx.restore();
  }

  function drawRoundTip(ctx, p, rx, ry, rot, fillCol, hiCol, rimCol, soleCol = null, opts = null) {
    if (!p || !Number.isFinite(p.sx) || !Number.isFinite(p.sy) || !Number.isFinite(rx) || !Number.isFinite(ry) || rx <= 0.05 || ry <= 0.05) return;
    ctx.save();
    ctx.translate(p.sx, p.sy);
    if (rot) ctx.rotate(rot);
    const g = ctx.createRadialGradient(-rx * 0.32, -ry * 0.36, rx * 0.10, 0, 0, Math.max(rx, ry) * 1.15);
    g.addColorStop(0, "#ffffff");
    g.addColorStop(0.28, hiCol);
    g.addColorStop(0.76, fillCol);
    g.addColorStop(1, rimCol);
    ctx.fillStyle = g;
    ctx.strokeStyle = rimCol;
    ctx.lineWidth = Math.max(1.0, Math.min(rx, ry) * 0.20);
    ctx.lineCap = "round";
    ctx.beginPath(); ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2); ctx.fill();
    if (opts && typeof opts.openArcFrom === "number" && Number.isFinite(opts.openArcFrom)) {
      // Leave exact wrist/ankle tangent gap unstroked so plump paw/bootie flows seamlessly out of forearm/shin!
      const openA = opts.openArcFrom - (rot || 0);
      const half = (typeof opts.openHalf === "number" && Number.isFinite(opts.openHalf)) ? clamp(opts.openHalf, 0.45, 1.45) : 0.72;
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, openA + half, openA + Math.PI * 2 - half);
      ctx.stroke();
    } else {
      ctx.stroke();
    }
    if (soleCol) {
      ctx.fillStyle = soleCol;
      ctx.beginPath(); ctx.ellipse(0, ry * 0.42, rx * 0.66, ry * 0.24, 0, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }

  /**
   * Zero-overhead Plug-In Extension Registry for Future Cosmetics & Sponsor Props.
   *
   * Example (Sponsor Shirt):
   *   IdleCrewsRegistry.registerOutfit("sponsor_jersey", {
   *     colors: (pal) => ({ torsoBody: "#0f172a", torsoHi: "#334155", torsoRim: "#020617" }),
   *     drawTorso: (ctx, p) => { ... draw logo at p.tSph(0, 0.05) ... },
   *   });
   *   IdleCrewsRegistry.addStyleHook((style, crew) => ({ ...style, outfit: "sponsor_jersey" }));
   *
   * Example (Planted 3D Sponsor Flag on Stage):
   *   IdleCrewsRegistry.registerStageProp("sponsor_flag", (stage, list) => {
   *     const base = stage.project(1.8, 0.02, 1.4);
   *     list.push({ depth: base.depth, draw: () => { ... } });
   *   });
   */
  const hasOwn = Object.prototype.hasOwnProperty;
  const Registry = {
    outfits: Object.create(null),
    backItems: Object.create(null),
    headItems: Object.create(null),
    handProps: Object.create(null),
    holoScreens: Object.create(null),
    stageProps: Object.create(null),
    styleHooks: [],

    registerOutfit(id, spec) {
      if (typeof id === "string" && id && spec && (typeof spec === "function" || typeof spec === "object")) {
        this.outfits[id] = typeof spec === "function" ? { drawTorso: spec } : spec;
      }
    },
    registerBackItem(id, builderFn) {
      if (typeof id === "string" && id && typeof builderFn === "function") this.backItems[id] = builderFn;
    },
    registerHeadItem(id, builderFn) {
      if (typeof id === "string" && id && typeof builderFn === "function") this.headItems[id] = builderFn;
    },
    registerHandProp(id, builderFn) {
      if (typeof id === "string" && id && typeof builderFn === "function") this.handProps[id] = builderFn;
    },
    registerHoloScreen(id, drawFn) {
      if (typeof id === "string" && id && typeof drawFn === "function") this.holoScreens[id] = drawFn;
    },
    registerStageProp(id, builderFn) {
      if (typeof id === "string" && id && typeof builderFn === "function") this.stageProps[id] = builderFn;
    },
    addStyleHook(fn) {
      if (typeof fn === "function") this.styleHooks.push(fn);
    },
    removeStyleHook(fn) {
      const idx = this.styleHooks.indexOf(fn);
      if (idx >= 0) this.styleHooks.splice(idx, 1);
    },
    unregister(kind, id) {
      if (kind === "styleHooks") {
        this.removeStyleHook(id);
        return;
      }
      const bucket = this[kind];
      if (bucket && typeof id === "string" && hasOwn.call(bucket, id)) {
        delete bucket[id];
      }
    },
    get(kind, id) {
      const bucket = this[kind];
      return (bucket && typeof id === "string" && hasOwn.call(bucket, id)) ? bucket[id] : null;
    },
  };

  global.IdleCrewsPrimitives = {
    PALETTES,
    PROJ_COLORS,
    ACT_INFO,
    UI_FONT,
    AVATAR_THEMES,
    TOPIC_RULES,
    REDACTED_BUCKET_RE,
    safeModIdx,
    getActInfo,
    clamp,
    lerp,
    lerpAngle,
    easeOut,
    hashStr,
    trimLabel,
    mixHex,
    mochiHeadPath,
    drawTaperedCapsule,
    drawRoundTip,
  };
  global.IdleCrewsRegistry = Registry;
  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
})(window);
