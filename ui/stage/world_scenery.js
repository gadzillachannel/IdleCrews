/**
 * IdleCrews Stage Environment, Furniture & Planted 3D Props Module
 *
 * Renders the circular stage floor, project mini-islands, alpine holo panorama,
 * Center HUB table, plush lounge sofas, Archive Ghost, Local AI & Web rim stations,
 * plus any custom planted 3D props registered via `IdleCrewsRegistry.registerStageProp(...)`
 * (e.g., future sponsor flags, banners, trophies, or desk decorations).
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  const R = global.IdleCrewsRegistry;
  const {
    PALETTES, PROJ_COLORS, UI_FONT,
    safeModIdx, clamp, lerp, easeOut, hashStr,
  } = P;

  const WorldSceneryModule = {
    _drawBevelPad(topPts, botPts, meta, isF, lx, lz) {
      const ctx = this.ctx;
      ctx.save();
      const segs = topPts.length - 1;
      const sides = [];
      for (let i = 0; i < segs; i++) sides.push({ i, d: (topPts[i].depth + topPts[i + 1].depth) * 0.5 });
      sides.sort((a, b) => b.d - a.d);
      for (const s of sides) {
        const i = s.i;
        ctx.fillStyle = this.isDark ? `rgba(${meta.rgb},${isF ? 0.34 : 0.22})` : `rgba(${meta.rgb},${isF ? 0.42 : 0.28})`;
        ctx.beginPath();
        ctx.moveTo(topPts[i].sx, topPts[i].sy); ctx.lineTo(topPts[i + 1].sx, topPts[i + 1].sy);
        ctx.lineTo(botPts[i + 1].sx, botPts[i + 1].sy); ctx.lineTo(botPts[i].sx, botPts[i].sy);
        ctx.closePath(); ctx.fill();
      }
      ctx.beginPath();
      topPts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
      ctx.closePath();
      ctx.fillStyle = this.isDark ? `rgba(${meta.rgb},${isF ? 0.14 : 0.08})` : `rgba(${meta.rgb},${isF ? 0.16 : 0.09})`;
      ctx.strokeStyle = `rgba(${meta.rgb},${isF ? 0.72 : 0.38})`;
      ctx.lineWidth = isF ? 1.5 : 1.05;
      ctx.fill(); ctx.stroke();

      const lp = this.project(lx, 0.05, lz);
      const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.65);
      ctx.font = `700 ${(7.8 * fs).toFixed(1)}px ${UI_FONT}`;
      const tw = Math.min(Math.max(44, this.width - 16), ctx.measureText(meta.label).width + 10 * fs);
      const th = (/[\u0E00-\u0E7F]/.test(meta.label) ? 14.5 : 12.8) * fs;
      const clampedLx = clamp(lp.sx, tw * 0.5 + 8, Math.max(tw * 0.5 + 8, this.width - tw * 0.5 - 8));
      ctx.fillStyle = this.isDark ? "rgba(15,23,42,0.88)" : "rgba(255,255,255,0.95)";
      ctx.strokeStyle = `rgba(${meta.rgb},${isF ? 0.85 : 0.48})`;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.roundRect(clampedLx - tw / 2, lp.sy - th * 0.5, tw, th, 4 * fs); ctx.fill(); ctx.stroke();
      ctx.fillStyle = this.isDark ? meta.color : (meta.lightColor || meta.color); ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(meta.label, clampedLx, lp.sy + 0.5, Math.max(20, tw - 8 * fs));
      ctx.restore();
    },

    _drawProjectIslands() {
      const groups = new Map();
      for (const c of this.crews) {
        if (c.is_subagent || !c.project) continue;
        // Hide empty project desks for crews peacefully resting on their Lounge Cushion -> ultra-clean stage!
        if (this._isLounging(c)) continue;
        if (!groups.has(c.project)) groups.set(c.project, []);
        groups.get(c.project).push(c);
      }

      const padH = 0.085;
      for (const [projKey, members] of groups.entries()) {
        const keyStr = String(projKey || "");
        const pc = PROJ_COLORS[hashStr(keyStr) % PROJ_COLORS.length];
        const label = members.length > 1 ? `${keyStr.toUpperCase()} (${members.length})` : keyStr.toUpperCase();
        const meta = { label, color: pc.color, lightColor: pc.lightColor, rgb: pc.rgb };
        const isF = members.some((m) => m.id === this.focusedId);

        if (members.length === 1) {
          const a = members[0]._angle;
          const cx = Math.cos(a) * this.workRingR, cz = Math.sin(a) * this.workRingR;
          let minAngGap = Math.PI * 0.5;
          for (const oc of this.crews) {
            if (oc.is_subagent || oc.id === members[0].id || typeof oc._angle !== "number" || this._isLounging(oc)) continue;
            minAngGap = Math.min(minAngGap, Math.abs(Math.atan2(Math.sin(oc._angle - a), Math.cos(oc._angle - a))));
          }
          const chordSpacing = 2 * this.workRingR * Math.sin(Math.min(Math.PI * 0.5, minAngGap * 0.5));
          const r = clamp(chordSpacing * 0.44, 0.44, 0.78);
          const segs = 22;
          const topPts = [], botPts = [];
          for (let i = 0; i <= segs; i++) {
            const t = (i / segs) * Math.PI * 2;
            topPts.push(this.project(cx + Math.cos(t) * r, padH, cz + Math.sin(t) * r));
            botPts.push(this.project(cx + Math.cos(t) * r, 0.005, cz + Math.sin(t) * r));
          }
          const lx = Math.cos(a) * (this.workRingR - r - 0.15), lz = Math.sin(a) * (this.workRingR - r - 0.15);
          this._drawBevelPad(topPts, botPts, meta, isF, lx, lz);
        } else {
          const vx = members.reduce((s, m) => s + Math.cos(m._angle), 0);
          const vz = members.reduce((s, m) => s + Math.sin(m._angle), 0);
          const midA = Math.atan2(vz, vx);
          const rels = members.map((m) => Math.atan2(Math.sin(m._angle - midA), Math.cos(m._angle - midA)));
          const a0 = midA + Math.min(...rels);
          const a1 = midA + Math.max(...rels);
          const padW = 0.68;
          const rIn = this.workRingR - padW, rOut = this.workRingR + padW;
          const arcSegs = 12, capSegs = 8;
          const ringPts3 = [];
          for (let i = 0; i <= arcSegs; i++) {
            const a = lerp(a0, a1, i / arcSegs);
            ringPts3.push([Math.cos(a) * rOut, Math.sin(a) * rOut]);
          }
          const c1x = Math.cos(a1) * this.workRingR, c1z = Math.sin(a1) * this.workRingR;
          for (let i = 1; i < capSegs; i++) {
            const ang = a1 + (i / capSegs) * Math.PI;
            ringPts3.push([c1x + Math.cos(ang) * padW, c1z + Math.sin(ang) * padW]);
          }
          for (let i = arcSegs; i >= 0; i--) {
            const a = lerp(a0, a1, i / arcSegs);
            ringPts3.push([Math.cos(a) * rIn, Math.sin(a) * rIn]);
          }
          const c0x = Math.cos(a0) * this.workRingR, c0z = Math.sin(a0) * this.workRingR;
          for (let i = 1; i < capSegs; i++) {
            const ang = a0 + Math.PI + (i / capSegs) * Math.PI;
            ringPts3.push([c0x + Math.cos(ang) * padW, c0z + Math.sin(ang) * padW]);
          }
          ringPts3.push(ringPts3[0]);
          const topPts = ringPts3.map(([x, z]) => this.project(x, padH, z));
          const botPts = ringPts3.map(([x, z]) => this.project(x, 0.005, z));
          const lx = Math.cos(midA) * (rIn - 0.12), lz = Math.sin(midA) * (rIn - 0.12);
          this._drawBevelPad(topPts, botPts, meta, isF, lx, lz);
        }
      }
    },

    _drawOpenFloor() {
      const ctx = this.ctx;
      const R = this.floorR, segs = 44, top = [], bot = [];
      let minX = 99999, maxX = -99999, minY = 99999, maxY = -99999;
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        const pt = this.project(Math.cos(a) * R, 0, Math.sin(a) * R);
        const pb = this.project(Math.cos(a) * R, -0.25, Math.sin(a) * R);
        top.push(pt);
        bot.push(pb);
        if (pt.sx < minX) minX = pt.sx;
        if (pt.sx > maxX) maxX = pt.sx;
        if (pt.sy < minY) minY = pt.sy;
        if (pb.sy > maxY) maxY = pb.sy;
      }
      if (maxX > minX && maxY > minY) {
        this.diskBounds = { left: minX, right: maxX, top: minY, bottom: maxY };
      }
      ctx.save();
      if (!this.transparentBg) {
        const sh = this.project(0, -0.82, 0);
        const sg = ctx.createRadialGradient(sh.sx, sh.sy, 8, sh.sx, sh.sy, R * sh.scale * 1.04);
        sg.addColorStop(0, this.isDark ? "rgba(0,0,0,0.44)" : "rgba(15,23,42,0.14)");
        sg.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = sg;
        ctx.beginPath(); ctx.ellipse(sh.sx, sh.sy, R * sh.scale * 1.04, R * sh.scale * Math.sin(this.camPitch) * 0.92, 0, 0, Math.PI * 2); ctx.fill();
      }

      const qs = []; for (let i = 0; i < segs; i++) qs.push({ i, d: (top[i].depth + top[i + 1].depth) * 0.5 });
      qs.sort((a, b) => b.d - a.d);
      for (const q of qs) {
        const i = q.i, shd = 0.5 + 0.5 * Math.cos((i / segs) * Math.PI * 2 - this.camYaw + 0.6);
        const sideAlpha = this.transparentBg ? 1 : (this.isDark ? 0.94 : 0.88);
        ctx.fillStyle = this.isDark
          ? `rgba(${Math.round(18 + shd * 20)},${Math.round(28 + shd * 22)},${Math.round(48 + shd * 28)},${sideAlpha})`
          : `rgba(${Math.round(148 + shd * 44)},${Math.round(162 + shd * 40)},${Math.round(182 + shd * 34)},${sideAlpha})`;
        ctx.beginPath(); ctx.moveTo(top[i].sx, top[i].sy); ctx.lineTo(top[i + 1].sx, top[i + 1].sy); ctx.lineTo(bot[i + 1].sx, bot[i + 1].sy); ctx.lineTo(bot[i].sx, bot[i].sy); ctx.closePath(); ctx.fill();
      }
      ctx.beginPath(); top.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy))); ctx.closePath();
      ctx.fillStyle = this.transparentBg
        ? (this.isDark ? "#0f1829" : "#f1f5f9")
        : (this.isDark ? "rgba(15, 24, 41, 0.94)" : "rgba(241, 245, 249, 0.96)");
      ctx.strokeStyle = this.transparentBg
        ? (this.isDark ? "#334155" : "#94a3b8")
        : (this.isDark ? "rgba(148,163,184,0.30)" : "rgba(100,116,139,0.30)");
      ctx.lineWidth = 1.3; ctx.fill(); ctx.stroke();

      const innerR = this.tableR + 0.64;
      ctx.beginPath();
      for (let i = 0; i <= 40; i++) {
        const a = (i / 40) * Math.PI * 2;
        const p = this.project(Math.cos(a) * innerR, 0.005, Math.sin(a) * innerR);
        if (i === 0) ctx.moveTo(p.sx, p.sy); else ctx.lineTo(p.sx, p.sy);
      }
      ctx.closePath();
      ctx.fillStyle = this.isDark ? "rgba(52,211,153,0.05)" : "rgba(16,185,129,0.06)";
      ctx.strokeStyle = this.isDark ? "rgba(52,211,153,0.25)" : "rgba(16,185,129,0.28)";
      ctx.lineWidth = 1.0; ctx.setLineDash([4, 4]); ctx.fill(); ctx.stroke(); ctx.setLineDash([]);

      // ---- Split-Atmosphere Floor: Back Tech Work Deck Arcs + Front Cozy Stepping-Stone Walkway ----
      // Subtle cyber-tech guide arcs strictly across the back work semicircle (z < 0) so Tech Deck vs Cozy Lounge reads instantly!
      const techStroke = this.transparentBg
        ? (this.isDark ? "#1e3a5f" : "#cbd5e1")
        : (this.isDark ? "rgba(56,189,248,0.16)" : "rgba(14,165,233,0.18)");
      const techTick = this.transparentBg
        ? (this.isDark ? "#254b75" : "#94a3b8")
        : (this.isDark ? "rgba(56,189,248,0.26)" : "rgba(14,165,233,0.26)");
      for (const ar of [2.12, 3.22]) {
        ctx.beginPath();
        const aSegs = 28;
        for (let i = 0; i <= aSegs; i++) {
          const a = lerp(-Math.PI * 0.90, -Math.PI * 0.10, i / aSegs);
          const p = this.project(Math.cos(a) * ar, 0.006, Math.sin(a) * ar);
          if (i === 0) ctx.moveTo(p.sx, p.sy); else ctx.lineTo(p.sx, p.sy);
        }
        ctx.strokeStyle = techStroke;
        ctx.lineWidth = 1.05;
        ctx.setLineDash(ar > 2.5 ? [5, 6] : []);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      // 5 radial tech deck ticks framing the work arc
      ctx.strokeStyle = techTick;
      ctx.lineWidth = 1.0;
      for (let k = 0; k < 5; k++) {
        const a = lerp(-Math.PI * 0.84, -Math.PI * 0.16, k / 4);
        const p0 = this.project(Math.cos(a) * 1.98, 0.006, Math.sin(a) * 1.98);
        const p1 = this.project(Math.cos(a) * 2.26, 0.006, Math.sin(a) * 2.26);
        ctx.beginPath(); ctx.moveTo(p0.sx, p0.sy); ctx.lineTo(p1.sx, p1.sy); ctx.stroke();
      }

      // Warm stepping-stone walkway connecting Center HUB down to the Front Communal Lounge Patio
      const zRev = easeOut(clamp(this.loungeZoneReveal || 0, 0, 1));
      if (zRev > 0.04 && this.loungeTablePos) {
        const rugCenterZ = this._loungeRugCenterZ || (this.loungeTablePos.z - 0.42);
        const rZ = (this._loungeRugHalfZ || 1.06) * zRev;
        const rugBackZ = rugCenterZ - rZ * 0.96;
        const pathStartZ = this.tableR + 0.14;
        if (rugBackZ > pathStartZ + 0.12) {
          const sinP = Math.sin(this.camPitch);
          ctx.save();
          ctx.globalAlpha = this.transparentBg ? 1.0 : zRev * 0.94;
          // Twin gently curving garden stepping stones flanking center -> clearly visible even when Slot 0 armchair is occupied!
          const stones = [
            { x: -0.34, z: lerp(pathStartZ, rugBackZ, 0.34), r: 0.155 },
            { x:  0.34, z: lerp(pathStartZ, rugBackZ, 0.34), r: 0.155 },
            { x: -0.18, z: lerp(pathStartZ, rugBackZ, 0.78), r: 0.165 },
            { x:  0.18, z: lerp(pathStartZ, rugBackZ, 0.78), r: 0.165 },
          ];
          for (const stn of stones) {
            const ps = this.project(stn.x, 0.009, stn.z);
            const srW = Math.max(4.6, stn.r * ps.scale * zRev);
            const srH = Math.max(2.6, srW * 0.68 * sinP);
            ctx.fillStyle = this.isDark ? "#453429" : "#ede3d2";
            ctx.strokeStyle = this.isDark ? "#d97706" : "#b45309";
            ctx.lineWidth = 1.05;
            ctx.beginPath();
            ctx.ellipse(ps.sx, ps.sy, srW, srH, 0, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          }
          ctx.restore();
        }
      }
      ctx.restore();

      this._drawProjectIslands();
    },

    _drawHoloRimScenery() {
      // Cozy 3D Holographic Nature Rim Panorama (Starry Alpine Ridge + Stylized Holo Pines + Crescent Moon + Fireflies)
      // - Renders strictly on the back semicircle relative to camYaw so it NEVER blocks front view while orbiting 360°.
      // - Uses crisp opaque holo fills + height-tapered edges (ZERO murky alpha-bleed over Windows #010203 chroma-key!).
      const ctx = this.ctx;
      const R = this.floorR * 0.985;
      const backA = -Math.PI * 0.5 - this.camYaw;
      const halfSpan = Math.PI * 0.49;
      const segs = 46;
      const localBoost = clamp(this.localAiStation ? this.localAiStation.active : 0, 0, 1);

      // Subtle holographic projector rim trace along the back edge of the disk
      ctx.save();
      ctx.beginPath();
      for (let i = 0; i <= segs; i++) {
        const a = backA - halfSpan + (i / segs) * (halfSpan * 2);
        const p = this.project(Math.cos(a) * R, 0.015, Math.sin(a) * R);
        if (i === 0) ctx.moveTo(p.sx, p.sy); else ctx.lineTo(p.sx, p.sy);
      }
      ctx.strokeStyle = localBoost > 0.2 ? "rgba(74,222,128,0.45)" : "rgba(56,189,248,0.38)";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      // Iconic world-space alpine peaks & valleys (tent-shaped crisp peaks + Fuji snow-cap feel, rotating in true 3D!)
      const tent = (a, center, halfW, height) => {
        const d = Math.abs(Math.atan2(Math.sin(a - center), Math.cos(a - center)));
        if (d >= halfW) return 0;
        const u = 1 - d / halfW;
        return height * Math.pow(u, 1.15);
      };
      const farPeaks = [
        [-2.75, 0.42, 0.72], [-2.12, 0.52, 0.96], [-1.52, 0.36, 0.62],
        [-0.95, 0.48, 0.88], [-0.30, 0.44, 0.78], [0.42, 0.50, 0.92],
        [1.18, 0.38, 0.66],  [1.88, 0.52, 0.86],  [2.52, 0.40, 0.64],
      ];
      const nearPeaks = [
        [-2.48, 0.34, 0.40], [-1.78, 0.40, 0.48], [-1.22, 0.32, 0.36],
        [-0.58, 0.38, 0.46], [0.08, 0.36, 0.42],  [0.78, 0.42, 0.50],
        [1.52, 0.34, 0.38],  [2.24, 0.40, 0.44],
      ];
      const farH = (a) => {
        let h = 0.08;
        for (const [c, w, ph] of farPeaks) h = Math.max(h, tent(a, c, w, ph));
        return h;
      };
      const nearH = (a) => {
        let h = 0.04;
        for (const [c, w, ph] of nearPeaks) h = Math.max(h, tent(a, c, w, ph));
        return h;
      };

      const drawRidgeLayer = (radius, heightFn, fillTop, fillBot, strokeCol, scanAlpha, withScanlines) => {
        const basePts = [], topPts = [];
        let minY = 99999, maxY = -99999;
        for (let i = 0; i <= segs; i++) {
          const u = i / segs;
          const a = backA - halfSpan + u * (halfSpan * 2);
          const taper = (i === 0 || i === segs) ? 0 : Math.pow(Math.sin(u * Math.PI), 1.25);
          const h = heightFn(a) * taper;
          const pb = this.project(Math.cos(a) * radius, 0.01, Math.sin(a) * radius);
          const pt = this.project(Math.cos(a) * radius, 0.01 + h, Math.sin(a) * radius);
          basePts.push(pb);
          topPts.push(pt);
          if (pt.sy < minY) minY = pt.sy;
          if (pb.sy > maxY) maxY = pb.sy;
        }

        ctx.save();
        ctx.beginPath();
        for (let i = 0; i <= segs; i++) {
          if (i === 0) ctx.moveTo(topPts[i].sx, topPts[i].sy);
          else ctx.lineTo(topPts[i].sx, topPts[i].sy);
        }
        for (let i = segs; i >= 0; i--) {
          ctx.lineTo(basePts[i].sx, basePts[i].sy);
        }
        ctx.closePath();

        // Crisp opaque holo-slate gradient fill (100% Chroma-Key safe — zero murky halo over #010203!)
        const grad = ctx.createLinearGradient(0, minY, 0, maxY);
        grad.addColorStop(0, fillTop);
        grad.addColorStop(1, fillBot);
        ctx.fillStyle = grad;
        ctx.fill();

        if (withScanlines) {
          ctx.save();
          ctx.clip();
          ctx.strokeStyle = scanAlpha;
          ctx.lineWidth = 0.85;
          const scanShift = (this.simTime * 5) % 6;
          for (let y = Math.floor(minY) - 6 + scanShift; y <= maxY; y += 6) {
            ctx.beginPath();
            ctx.moveTo(0, y);
            ctx.lineTo(this.width, y);
            ctx.stroke();
          }
          ctx.restore();
        }

        // Luminous hologram mountain ridge contour
        ctx.beginPath();
        for (let i = 0; i <= segs; i++) {
          if (i === 0) ctx.moveTo(topPts[i].sx, topPts[i].sy);
          else ctx.lineTo(topPts[i].sx, topPts[i].sy);
        }
        ctx.strokeStyle = strokeCol;
        ctx.lineWidth = 1.25;
        ctx.lineJoin = "round";
        ctx.stroke();
        ctx.restore();
      };

      // 1. Far Alpine Holo Mountain Ridge
      drawRidgeLayer(
        R,
        farH,
        this.isDark ? (localBoost > 0.25 ? "#123438" : "#142c47") : "#cbd5e1",
        this.isDark ? "#0d1b2f" : "#94a3b8",
        localBoost > 0.25 ? "#4ade80" : "#38bdf8",
        localBoost > 0.25 ? "rgba(74,222,128,0.16)" : "rgba(56,189,248,0.15)",
        true
      );

      // 2. Near Rolling Zen Foothills Ridge
      drawRidgeLayer(
        R * 0.972,
        nearH,
        this.isDark ? "#0f2d38" : "#94a3b8",
        this.isDark ? "#0c1829" : "#64748b",
        "#2dd4bf",
        "rgba(45,212,191,0.12)",
        false
      );

      // 3. Miniature Cozy Holo-Pine Clusters tucked naturally along the back rim valleys
      const treeSpecs = [
        { a: -2.52, s: 1.05 }, { a: -2.40, s: 0.78 }, { a: -1.78, s: 0.95 }, { a: -1.66, s: 0.72 },
        { a: -1.16, s: 0.92 }, { a: -0.62, s: 1.08 }, { a: -0.50, s: 0.80 }, { a: -0.08, s: 0.85 },
        { a:  0.66, s: 0.96 }, { a:  0.80, s: 0.74 }, { a:  1.48, s: 0.90 }, { a:  2.22, s: 1.02 },
      ];
      const treeR = R * 0.952;
      for (const tr of treeSpecs) {
        const rel = Math.atan2(Math.sin(tr.a - backA), Math.cos(tr.a - backA));
        if (Math.abs(rel) > halfSpan * 0.86) continue;
        const u = (rel + halfSpan) / (halfSpan * 2);
        const taper = Math.pow(Math.sin(u * Math.PI), 0.85);
        if (taper < 0.28) continue;
        const th = 0.46 * tr.s * taper;
        const pb = this.project(Math.cos(tr.a) * treeR, 0.01, Math.sin(tr.a) * treeR);
        const pt = this.project(Math.cos(tr.a) * treeR, 0.01 + th, Math.sin(tr.a) * treeR);
        const hPx = Math.max(6, pb.sy - pt.sy);
        const wPx = hPx * 0.42;
        ctx.save();
        // Tiny trunk
        ctx.strokeStyle = "#14b8a6";
        ctx.lineWidth = Math.max(1.1, wPx * 0.16);
        ctx.beginPath(); ctx.moveTo(pb.sx, pb.sy); ctx.lineTo(pb.sx, pb.sy - hPx * 0.22); ctx.stroke();
        // Lower & upper stylized geometric pine tiers (crisp opaque holo-pine fill + mint wireframe)
        ctx.fillStyle = this.isDark ? "#0d2b31" : "#0f766e";
        ctx.strokeStyle = this.isDark ? (localBoost > 0.25 ? "#4ade80" : "#34d399") : (localBoost > 0.25 ? "#059669" : "#14b8a6");
        ctx.lineWidth = 1.05;
        ctx.beginPath();
        ctx.moveTo(pb.sx, pb.sy - hPx * 0.78);
        ctx.lineTo(pb.sx - wPx, pb.sy - hPx * 0.18);
        ctx.lineTo(pb.sx + wPx, pb.sy - hPx * 0.18);
        ctx.closePath(); ctx.fill(); ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(pb.sx, pt.sy);
        ctx.lineTo(pb.sx - wPx * 0.72, pb.sy - hPx * 0.52);
        ctx.lineTo(pb.sx + wPx * 0.72, pb.sy - hPx * 0.52);
        ctx.closePath(); ctx.fill(); ctx.stroke();
        ctx.restore();
      }

      // 4. Clean Sculpted Holographic Crescent Moon & Crisp Twinkling Horizon Stars over the back peak
      const moonA = -1.25;
      const moonRel = Math.atan2(Math.sin(moonA - backA), Math.cos(moonA - backA));
      if (Math.abs(moonRel) < halfSpan * 0.80) {
        const mu = (moonRel + halfSpan) / (halfSpan * 2);
        const mt = Math.pow(Math.sin(mu * Math.PI), 0.75);
        const pm = this.project(Math.cos(moonA) * R, 1.04 * mt + 0.12, Math.sin(moonA) * R);
        const mr = Math.max(5.0, 0.16 * pm.scale * mt);
        ctx.save();
        ctx.translate(pm.sx, pm.sy);
        ctx.rotate(-0.35);
        ctx.fillStyle = this.isDark ? "#fde68a" : "#f59e0b";
        ctx.strokeStyle = this.isDark ? "#f59e0b" : "#b45309";
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        ctx.moveTo(0, -mr);
        ctx.bezierCurveTo(-mr * 1.15, -mr * 0.65, -mr * 1.15, mr * 0.65, 0, mr);
        ctx.bezierCurveTo(-mr * 0.52, mr * 0.55, -mr * 0.52, -mr * 0.55, 0, -mr);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }

      const stars = [
        { a: -2.4, y: 0.92, p: 0.2 }, { a: -1.7, y: 1.06, p: 1.4 }, { a: -1.1, y: 0.88, p: 2.8 },
        { a: -0.6, y: 1.02, p: 4.1 }, { a:  0.1, y: 0.90, p: 0.9 }, { a:  1.4, y: 0.98, p: 3.3 },
        { a:  2.3, y: 0.94, p: 5.0 },
      ];
      for (const st of stars) {
        const sRel = Math.atan2(Math.sin(st.a - backA), Math.cos(st.a - backA));
        if (Math.abs(sRel) > halfSpan * 0.85) continue;
        const su = (sRel + halfSpan) / (halfSpan * 2);
        const staper = Math.sin(su * Math.PI);
        const tw = 0.45 + 0.55 * Math.sin(this.simTime * 2.6 + st.p);
        if (staper * tw < 0.25) continue;
        const ps = this.project(Math.cos(st.a) * R, st.y * staper, Math.sin(st.a) * R);
        const sr = Math.max(1.4, 2.8 * tw * staper);
        ctx.save();
        ctx.fillStyle = this.isDark ? (tw > 0.78 ? "#e0f2fe" : "#7dd3fc") : (tw > 0.78 ? "#0284c7" : "#0369a1");
        ctx.beginPath();
        ctx.moveTo(ps.sx, ps.sy - sr); ctx.lineTo(ps.sx + sr * 0.38, ps.sy - sr * 0.38);
        ctx.lineTo(ps.sx + sr, ps.sy); ctx.lineTo(ps.sx + sr * 0.38, ps.sy + sr * 0.38);
        ctx.lineTo(ps.sx, ps.sy + sr); ctx.lineTo(ps.sx - sr * 0.38, ps.sy + sr * 0.38);
        ctx.lineTo(ps.sx - sr, ps.sy); ctx.lineTo(ps.sx - sr * 0.38, ps.sy - sr * 0.38);
        ctx.closePath(); ctx.fill();
        ctx.restore();
      }

      // 5. Gentle Crisp Fireflies / Ambient Light Motes drifting softly inside the stage volume
      for (let i = 0; i < 7; i++) {
        const ang = i * 0.91 + this.simTime * (0.14 + (i % 3) * 0.04) * (i % 2 === 0 ? 1 : -1);
        const rad = this.floorR * (0.42 + 0.38 * (0.5 + 0.5 * Math.sin(this.simTime * 0.35 + i * 1.7)));
        const fy = 0.22 + 0.52 * (0.5 + 0.5 * Math.sin(this.simTime * 0.95 + i * 2.3));
        const pf = this.project(Math.cos(ang) * rad, fy, Math.sin(ang) * rad);
        const pulse = 0.45 + 0.55 * Math.sin(this.simTime * 3.1 + i * 1.9);
        const fr = 1.2 + 1.1 * pulse;
        ctx.save();
        ctx.fillStyle = this.isDark
          ? (i % 3 === 0 ? "#fde68a" : (i % 3 === 1 ? "#5eead4" : "#7dd3fc"))
          : (i % 3 === 0 ? "#d97706" : (i % 3 === 1 ? "#0d9488" : "#0284c7"));
        ctx.beginPath();
        ctx.arc(pf.sx, pf.sy, fr, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      ctx.restore();
    },

    _buildCenterCore(list) {
      const ctx = this.ctx, tR = this.tableR, tH = 0.44, segs = 16, pedR = tR * 0.42;
      const cTop = this.project(0, tH, 0);
      const pTop = [], pBot = [], topPts = [], botPts = [];
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        const ca = Math.cos(a), sa = Math.sin(a);
        pTop.push(this.project(ca * pedR, tH - 0.05, sa * pedR));
        pBot.push(this.project(ca * pedR, 0.01, sa * pedR));
        topPts.push(this.project(ca * tR, tH, sa * tR));
        botPts.push(this.project(ca * tR, tH - 0.06, sa * tR));
      }

      // 1. Pedestal cylinder strictly BEHIND tabletop at ALL camera pitches (0.28..1.25),
      //    while staying cleanly IN FRONT of back crews (depth >= cTop + 0.40) and BEHIND front crews (depth <= cTop - 0.40)!
      const pedQuads = [];
      for (let i = 0; i < segs; i++) {
        pedQuads.push({ i, d: (pTop[i].depth + pTop[i + 1].depth) * 0.5 });
      }
      pedQuads.sort((a, b) => b.d - a.d);
      list.push({
        depth: cTop.depth + 0.14,
        draw: () => {
          ctx.save();
          // Subtle foot ring on floor
          ctx.beginPath();
          pBot.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
          ctx.closePath();
          ctx.fillStyle = this.isDark ? "rgba(10,16,30,0.92)" : "rgba(100,116,139,0.55)";
          ctx.fill();
          for (const q of pedQuads) {
            const i = q.i;
            const shd = 0.5 + 0.5 * Math.cos(((i + 0.5) / segs) * Math.PI * 2 - this.camYaw + 0.7);
            ctx.fillStyle = this.isDark
              ? `rgba(${Math.round(13 + shd * 16)},${Math.round(21 + shd * 18)},${Math.round(38 + shd * 24)},0.96)`
              : `rgba(${Math.round(118 + shd * 46)},${Math.round(132 + shd * 44)},${Math.round(152 + shd * 40)},0.92)`;
            ctx.beginPath();
            ctx.moveTo(pTop[i].sx, pTop[i].sy);
            ctx.lineTo(pTop[i + 1].sx, pTop[i + 1].sy);
            ctx.lineTo(pBot[i + 1].sx, pBot[i + 1].sy);
            ctx.lineTo(pBot[i].sx, pBot[i].sy);
            ctx.closePath();
            ctx.fill();
          }
          ctx.restore();
        },
      });

      // 2. Crisp 3D Tabletop (rim skirt back-to-front -> seamless solid top face -> glowing cyan/emerald HUB emblem)
      const readyCaps = this.crews.filter((c) => !c.is_subagent && c.zone === "ready" && !this._isLounging(c));
      const rimQuads = [];
      for (let i = 0; i < segs; i++) {
        rimQuads.push({ i, d: (topPts[i].depth + topPts[i + 1].depth) * 0.5 });
      }
      rimQuads.sort((a, b) => b.d - a.d);
      const cp = this.project(0, tH + 0.015, 0);
      list.push({
        depth: cTop.depth + 0.04,
        draw: () => {
          ctx.save();
          // Outer tabletop rim skirt (back-to-front)
          for (const q of rimQuads) {
            const i = q.i;
            const shd = 0.5 + 0.5 * Math.cos(((i + 0.5) / segs) * Math.PI * 2 - this.camYaw + 0.6);
            ctx.fillStyle = this.isDark
              ? `rgba(${Math.round(22 + shd * 18)},${Math.round(33 + shd * 20)},${Math.round(54 + shd * 24)},0.98)`
              : `rgba(${Math.round(138 + shd * 42)},${Math.round(152 + shd * 38)},${Math.round(172 + shd * 34)},0.95)`;
            ctx.beginPath();
            ctx.moveTo(topPts[i].sx, topPts[i].sy);
            ctx.lineTo(topPts[i + 1].sx, topPts[i + 1].sy);
            ctx.lineTo(botPts[i + 1].sx, botPts[i + 1].sy);
            ctx.lineTo(botPts[i].sx, botPts[i].sy);
            ctx.closePath();
            ctx.fill();
          }
          // Seamless solid top polygon (zero radial triangle cracks, 100% covers pedestal at every angle!)
          ctx.beginPath();
          topPts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
          ctx.closePath();
          ctx.fillStyle = this.isDark ? "#1e2c44" : "#f8fafc";
          ctx.strokeStyle = readyCaps.length ? "#34d399" : "#38bdf8";
          ctx.lineWidth = 1.45;
          ctx.fill();
          ctx.stroke();

          // Center HUB / DONE N emblem strictly on top of tabletop
          const r = tR * 0.42 * cp.scale;
          ctx.fillStyle = readyCaps.length ? "rgba(52,211,153,0.16)" : "rgba(56,189,248,0.12)";
          ctx.strokeStyle = readyCaps.length ? "#34d399" : "#38bdf8";
          ctx.lineWidth = 1.3;
          ctx.beginPath();
          ctx.ellipse(cp.sx, cp.sy, r, r * Math.sin(this.camPitch), 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          const hubFs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.50);
          ctx.fillStyle = readyCaps.length ? (this.isDark ? "#6ee7b7" : "#047857") : (this.isDark ? "#94a3b8" : "#475569");
          ctx.font = `700 ${(8.2 * hubFs).toFixed(1)}px ${UI_FONT}`;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(readyCaps.length ? this._tr("stage.done_count", "DONE {n}", { n: readyCaps.length }) : this._tr("stage.hub", "HUB"), cp.sx, cp.sy);
          ctx.restore();
        },
      });

      // 3. Result cubes resting strictly ON TOP of the tabletop (never sink behind back half of table!)
      for (const rc of readyCaps) {
        const h = this._getHome(rc);
        const rp = this.project(Math.cos(h.hubA) * tR * 0.54, tH + 0.08, Math.sin(h.hubA) * tR * 0.54);
        const rci = safeModIdx(rc.color_index, PALETTES.length);
        list.push({
          depth: Math.min(cTop.depth - 0.02, rp.depth - 0.06),
          draw: () => {
            const sz = Math.max(6, 0.19 * rp.scale), b = Math.sin(this.simTime * 5 + rci) * 1.4;
            ctx.save();
            ctx.fillStyle = "#fde047"; ctx.strokeStyle = "#a16207"; ctx.lineWidth = 1.2;
            ctx.beginPath(); ctx.roundRect(rp.sx - sz * 0.6, rp.sy - sz * 0.45 + b, sz * 1.2, sz * 0.85, 3);
            ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      }
    },

    _buildLoungeCushions(list) {
      // Summon-on-Demand Dedicated Communal Lounge Zone:
      // Shared woven Lounge Rug + localized "☕ LOUNGE / โซนพัก" badge + Shared Oak Coffee Table (teapot + mugs)
      // + Cozy Warm Floor Lamp + individual plush armchairs arranged together in a cozy semicircle (360° depth-sorted!).
      const ctx = this.ctx;
      const SOFA_THEMES = [
        { top: "#e7d8c5", front: "#d5bfa4", side: "#bfa484", rim: "#6b4f35", button: "#a68562" },   // Warm Oatmeal Linen
        { top: "#e8927c", front: "#cf7058", side: "#b5563f", rim: "#5c2519", button: "#8c3b28" },   // Cozy Terracotta
        { top: "#6eb89f", front: "#4f9b82", side: "#3a7d67", rim: "#1a4235", button: "#2d6352" },   // Sage Velvet
        { top: "#7ba4cf", front: "#5a82ad", side: "#43668c", rim: "#1e3550", button: "#335275" },   // Cozy Denim Velvet
        { top: "#e6b85c", front: "#cc9a3b", side: "#ad7d24", rim: "#573c0c", button: "#8c6218" },   // Warm Mustard Plush
        { top: "#b896d9", front: "#9973bf", side: "#7c57a3", rim: "#3b2357", button: "#614185" },   // Soft Lavender Plush
      ];

      // Gather active lounging captains so the shared rug & mugs stay perfectly in sync
      const activeLoungers = [];
      let restingMugs = 0;
      for (const c of this.crews) {
        if (c.is_subagent) continue;
        const v = this.visuals.get(c.id);
        const rev = v ? easeOut(v.loungeReveal || 0) : 0;
        if (rev <= 0.02) continue;
        const lh = this._getLoungeSpot(c);
        activeLoungers.push({ c, v, rev, lh });
        const isSipping = Boolean(v.sitT > 0.5 && !v.moving && v.idleState === "sip");
        if (!isSipping) restingMugs++;
      }

      const zoneRev = easeOut(this.loungeZoneReveal || 0);
      if (zoneRev > 0.02 && this.loungeTablePos && this.loungeCenter) {
        const tbl = this.loungeTablePos;
        const rugCenterZ = this._loungeRugCenterZ || (tbl.z - 0.42);
        const rW = (this._loungeRugHalfW || 1.48) * zoneRev;
        const rZ = (this._loungeRugHalfZ || 1.06) * zoneRev;
        // Anchor cozy floor lamp & potted plant cleanly to outer shoulders of the woven rug (zero overlap even with 5 loungers!)
        const wideLounge = rW > 2.15;
        const lamp = {
          x: Math.min(this.floorR * 0.72, rW * (wideLounge ? 0.95 : 0.86)),
          z: rugCenterZ - rZ * (wideLounge ? 0.52 : 0.62),
        };

        // 1. Communal Woven Lounge Rug (true 3D projected squircle-oval -> embraces all outer chairs cleanly at 360°!)
        const rugSegs = 40;
        const rugOuter = [], rugInner = [], rugStitch = [];
        for (let i = 0; i <= rugSegs; i++) {
          const a = (i / rugSegs) * Math.PI * 2;
          const ca = Math.cos(a), sa = Math.sin(a);
          const ux = Math.sign(ca) * Math.pow(Math.abs(ca), 0.82);
          const uz = Math.sign(sa) * Math.pow(Math.abs(sa), 0.86);
          rugOuter.push(this.project(ux * rW, 0.012, rugCenterZ + uz * rZ));
          rugInner.push(this.project(ux * rW * 0.85, 0.014, rugCenterZ + uz * rZ * 0.83));
          rugStitch.push(this.project(ux * rW * 0.92, 0.015, rugCenterZ + uz * rZ * 0.90));
        }
        const pRugMid = this.project(0, 0.012, rugCenterZ);
        const pBadge = this.project(0, 0.025, Math.min(this.floorR - 0.24, rugCenterZ + rZ * 0.96));
        list.push({
          depth: pRugMid.depth + 2.35,
          draw: () => {
            ctx.save();
            ctx.globalAlpha = zoneRev;
            // Warm cozy woven rug base (100% crisp opaque colors -> zero chroma-key fringe!)
            ctx.beginPath();
            rugOuter.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
            ctx.closePath();
            ctx.fillStyle = this.isDark ? "#23202a" : "#e9e2d5";
            ctx.strokeStyle = this.isDark ? "#d97706" : "#b45309";
            ctx.lineWidth = 1.45;
            ctx.fill();
            ctx.stroke();

            // Inner warm lounge hearth weave
            ctx.beginPath();
            rugInner.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
            ctx.closePath();
            ctx.fillStyle = this.isDark ? "#2d2633" : "#f5efe6";
            ctx.fill();

            // Cozy woven stitch trim
            ctx.beginPath();
            rugStitch.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
            ctx.closePath();
            ctx.strokeStyle = this.isDark ? "rgba(251,191,36,0.48)" : "rgba(180,83,9,0.38)";
            ctx.lineWidth = 1.05;
            ctx.setLineDash([4, 3]);
            ctx.stroke();
            ctx.setLineDash([]);

            // Subtle localized "☕ LOUNGE / โซนพัก" floor pill anchored neatly at front rim of rug
            const lFs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.48);
            const lbl = `☕ ${this._tr("stage.lounge_zone", "LOUNGE")}`;
            ctx.font = `700 ${(8.2 * lFs).toFixed(1)}px ${UI_FONT}`;
            const tw = ctx.measureText(lbl).width + 12 * lFs;
            const lhPill = (/[\u0E00-\u0E7F]/.test(lbl) ? 15.5 : 13.5) * lFs;
            ctx.fillStyle = this.isDark ? "#1e1b24" : "#fffbeb";
            ctx.strokeStyle = this.isDark ? "#f59e0b" : "#d97706";
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.roundRect(pBadge.sx - tw * 0.5, pBadge.sy - lhPill * 0.5, tw, lhPill, lhPill * 0.5);
            ctx.fill();
            ctx.stroke();
            ctx.fillStyle = this.isDark ? "#fde68a" : "#92400e";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(lbl, pBadge.sx, pBadge.sy + 0.5);
            ctx.restore();
          },
        });

        // 2. Shared Round Oak Coffee Table at center-front of the Communal Lounge Patio (360° true 3D!)
        const tR = 0.34 * zoneRev;
        const tH = 0.31 * zoneRev;
        const pedR = tR * 0.36;
        const tSegs = 16;
        const tTop = [], tBot = [], tpTop = [], tpBot = [];
        for (let i = 0; i <= tSegs; i++) {
          const a = (i / tSegs) * Math.PI * 2;
          const ca = Math.cos(a), sa = Math.sin(a);
          tTop.push(this.project(tbl.x + ca * tR, tH, tbl.z + sa * tR));
          tBot.push(this.project(tbl.x + ca * tR, Math.max(0.01, tH - 0.045 * zoneRev), tbl.z + sa * tR));
          tpTop.push(this.project(tbl.x + ca * pedR, Math.max(0.01, tH - 0.04 * zoneRev), tbl.z + sa * pedR));
          tpBot.push(this.project(tbl.x + ca * pedR * 1.35, 0.015, tbl.z + sa * pedR * 1.35));
        }
        const pTblCenter = this.project(tbl.x, tH * 0.6, tbl.z);
        const pTblTop = this.project(tbl.x, tH + 0.01, tbl.z);
        const tPedQ = [], tRimQ = [];
        for (let i = 0; i < tSegs; i++) {
          tPedQ.push({ i, d: (tpTop[i].depth + tpTop[i + 1].depth) * 0.5 });
          tRimQ.push({ i, d: (tTop[i].depth + tTop[i + 1].depth) * 0.5 });
        }
        tPedQ.sort((a, b) => b.d - a.d);
        tRimQ.sort((a, b) => b.d - a.d);
        const mugCount = Math.min(4, Math.max(restingMugs > 0 ? 1 : 0, restingMugs));
        const mugColors = ["#fef3c7", "#fecdd3", "#bae6fd", "#bbf7d0"];
        list.push({
          depth: pTblCenter.depth + 0.02,
          draw: () => {
            ctx.save();
            ctx.globalAlpha = zoneRev;
            // Pedestal foot + stem
            ctx.beginPath();
            tpBot.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
            ctx.closePath();
            ctx.fillStyle = "#5c2d0c"; ctx.strokeStyle = "#3b1704"; ctx.lineWidth = 1.0;
            ctx.fill(); ctx.stroke();
            for (const q of tPedQ) {
              const i = q.i;
              const shd = 0.5 + 0.5 * Math.cos(((i + 0.5) / tSegs) * Math.PI * 2 - this.camYaw + 0.7);
              ctx.fillStyle = `rgb(${Math.round(108 + shd * 48)},${Math.round(52 + shd * 26)},${Math.round(14 + shd * 12)})`;
              ctx.beginPath();
              ctx.moveTo(tpTop[i].sx, tpTop[i].sy); ctx.lineTo(tpTop[i + 1].sx, tpTop[i + 1].sy);
              ctx.lineTo(tpBot[i + 1].sx, tpBot[i + 1].sy); ctx.lineTo(tpBot[i].sx, tpBot[i].sy);
              ctx.closePath(); ctx.fill();
            }
            // Tabletop bevel skirt
            for (const q of tRimQ) {
              const i = q.i;
              const shd = 0.5 + 0.5 * Math.cos(((i + 0.5) / tSegs) * Math.PI * 2 - this.camYaw + 0.6);
              ctx.fillStyle = `rgb(${Math.round(126 + shd * 42)},${Math.round(62 + shd * 24)},${Math.round(16 + shd * 12)})`;
              ctx.beginPath();
              ctx.moveTo(tTop[i].sx, tTop[i].sy); ctx.lineTo(tTop[i + 1].sx, tTop[i + 1].sy);
              ctx.lineTo(tBot[i + 1].sx, tBot[i + 1].sy); ctx.lineTo(tBot[i].sx, tBot[i].sy);
              ctx.closePath(); ctx.fill();
            }
            // Warm oak tabletop top face + wood highlight ring
            ctx.beginPath();
            tTop.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
            ctx.closePath();
            ctx.fillStyle = "#d97706";
            ctx.strokeStyle = "#451a03";
            ctx.lineWidth = 1.25;
            ctx.fill();
            ctx.stroke();

            // Cute ceramic teapot at center of shared coffee table + up to 4 steaming mugs!
            const scPx = pTblTop.scale * zoneRev;
            const potR = Math.max(3.6, 0.088 * scPx);
            const potX = pTblTop.sx, potY = pTblTop.sy - potR * 0.62;
            // Teapot handle & spout
            ctx.strokeStyle = "#475569"; ctx.lineWidth = Math.max(1.2, potR * 0.26); ctx.lineCap = "round";
            ctx.beginPath(); ctx.arc(potX + potR * 0.85, potY, potR * 0.44, -Math.PI * 0.48, Math.PI * 0.48); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(potX - potR * 0.72, potY + potR * 0.10); ctx.lineTo(potX - potR * 1.25, potY - potR * 0.32); ctx.stroke();
            // Teapot body & cozy sage lid
            ctx.fillStyle = "#f8fafc"; ctx.strokeStyle = "#475569"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(potX, potY, potR, potR * 0.82, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#34d399";
            ctx.beginPath(); ctx.ellipse(potX, potY - potR * 0.64, potR * 0.56, potR * 0.24, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#065f46";
            ctx.beginPath(); ctx.arc(potX, potY - potR * 0.88, Math.max(1.2, potR * 0.18), 0, Math.PI * 2); ctx.fill();
            // Gentle rising steam wisp from teapot spout (Chroma-Key safe!)
            {
              const spPh = (this.simTime * 0.56) % 1;
              if (!this.transparentBg || spPh < 0.72) {
                const stX = potX - potR * 1.24 + Math.sin(spPh * 5.8) * 1.3;
                const stY = potY - potR * 0.45 - spPh * potR * 1.5;
                ctx.strokeStyle = this.transparentBg
                  ? (this.isDark ? "#cbd5e1" : "#64748b")
                  : `rgba(255,255,255,${(0.56 * (1 - spPh)).toFixed(2)})`;
                ctx.lineWidth = 0.95;
                ctx.beginPath(); ctx.moveTo(stX, stY + 2.0); ctx.lineTo(stX + 0.5, stY - 1.4); ctx.stroke();
              }
            }

            // Cozy miniature cookie saucer beside the teapot (angle 2.35 rad -> clear of all mugs!)
            {
              const cp = this.project(tbl.x + Math.cos(2.35) * tR * 0.54, tH + 0.015, tbl.z + Math.sin(2.35) * tR * 0.54);
              const pr = Math.max(3.6, 0.082 * cp.scale * zoneRev);
              ctx.fillStyle = "#fffbeb"; ctx.strokeStyle = "#b45309"; ctx.lineWidth = 0.85;
              ctx.beginPath(); ctx.ellipse(cp.sx, cp.sy, pr, pr * 0.62, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
              // Two bite-sized golden cookies with chocolate chips
              for (const [ox, oy] of [[-0.28, -0.05], [0.24, 0.10]]) {
                const kx = cp.sx + ox * pr, ky = cp.sy + oy * pr;
                const kr = Math.max(1.4, pr * 0.34);
                ctx.fillStyle = "#f59e0b"; ctx.strokeStyle = "#92400e"; ctx.lineWidth = 0.7;
                ctx.beginPath(); ctx.ellipse(kx, ky, kr, kr * 0.76, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
                ctx.fillStyle = "#451a03";
                ctx.beginPath(); ctx.arc(kx - kr * 0.25, ky - kr * 0.1, Math.max(0.55, kr * 0.18), 0, Math.PI * 2); ctx.fill();
                ctx.beginPath(); ctx.arc(kx + kr * 0.25, ky + kr * 0.12, Math.max(0.55, kr * 0.18), 0, Math.PI * 2); ctx.fill();
              }
            }

            // Shared mugs arranged cleanly around the teapot
            for (let mi = 0; mi < mugCount; mi++) {
              const ma = -0.7 + (mi / Math.max(1, mugCount)) * Math.PI * 2;
              const mp = this.project(tbl.x + Math.cos(ma) * tR * 0.56, tH + 0.015, tbl.z + Math.sin(ma) * tR * 0.56);
              const mw = Math.max(3.4, 0.068 * mp.scale * zoneRev), mh = mw * 1.02;
              const mx = mp.sx, my = mp.sy - mh * 0.46;
              ctx.strokeStyle = "#78350f"; ctx.lineWidth = Math.max(0.9, mw * 0.22);
              ctx.beginPath(); ctx.arc(mx + mw * 0.46, my, mw * 0.26, -Math.PI * 0.45, Math.PI * 0.45); ctx.stroke();
              ctx.fillStyle = mugColors[mi % mugColors.length];
              ctx.strokeStyle = "#78350f"; ctx.lineWidth = 0.95;
              ctx.beginPath(); ctx.roundRect(mx - mw * 0.45, my - mh * 0.5, mw * 0.90, mh, 1.8); ctx.fill(); ctx.stroke();
              ctx.fillStyle = "#78350f";
              ctx.beginPath(); ctx.ellipse(mx, my - mh * 0.34, mw * 0.32, mw * 0.11, 0, 0, Math.PI * 2); ctx.fill();
              // Soft rising steam wisp (Chroma-Key crisp!)
              const ph = (this.simTime * 0.68 + mi * 0.31) % 1;
              if (!this.transparentBg || ph < 0.72) {
                const sy = my - mh * 0.62 - ph * mw * 1.3;
                const sx = mx + Math.sin(ph * 6.0 + mi) * 1.3;
                ctx.strokeStyle = this.transparentBg
                  ? (this.isDark ? "#cbd5e1" : "#64748b")
                  : `rgba(255,255,255,${(0.55 * (1 - ph)).toFixed(2)})`;
                ctx.lineWidth = 0.95;
                ctx.beginPath(); ctx.moveTo(sx, sy + 2.2); ctx.lineTo(sx + 0.6, sy - 1.4); ctx.stroke();
              }
            }
            ctx.restore();
          },
        });

        // 3. Cozy Warm Floor Lamp tucked beside the right edge of the Communal Lounge Patio
        const pLampBase = this.project(lamp.x, 0.018, lamp.z);
        const pLampTop = this.project(lamp.x, 0.84 * zoneRev, lamp.z);
        const pLampMid = this.project(lamp.x, 0.44 * zoneRev, lamp.z);
        const crowdWarmth = 1.0 + 0.14 * Math.min(2, Math.max(0, activeLoungers.length - 1));
        list.push({
          depth: pLampBase.depth + 1.8,
          draw: () => {
            const glowR = Math.max(10, 0.46 * crowdWarmth * pLampBase.scale * zoneRev);
            ctx.save();
            if (!this.transparentBg) {
              ctx.globalAlpha = zoneRev * Math.min(0.62, 0.44 * crowdWarmth);
              const g = ctx.createRadialGradient(pLampBase.sx, pLampBase.sy, 1, pLampBase.sx, pLampBase.sy, glowR);
              g.addColorStop(0, "rgba(253,224,71,0.58)");
              g.addColorStop(1, "rgba(253,224,71,0)");
              ctx.fillStyle = g;
              ctx.beginPath(); ctx.ellipse(pLampBase.sx, pLampBase.sy, glowR, glowR * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
            } else {
              // Chroma-Key crisp warm lantern pool ring (ZERO murky semi-transparent halo!)
              ctx.strokeStyle = this.isDark ? "#b45309" : "#f59e0b";
              ctx.lineWidth = 1.1;
              ctx.beginPath(); ctx.ellipse(pLampBase.sx, pLampBase.sy, glowR * 0.56, glowR * 0.56 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke();
            }
            ctx.restore();
          },
        });
        list.push({
          depth: pLampMid.depth,
          draw: () => {
            const scPx = pLampTop.scale * zoneRev;
            const baseR = Math.max(3.5, 0.11 * scPx);
            const stemW = Math.max(1.8, 0.036 * scPx);
            const shTopW = Math.max(4.5, 0.115 * scPx);
            const shBotW = Math.max(7.2, 0.195 * scPx);
            const shH = Math.max(7.5, 0.20 * scPx);
            const glowPulse = 0.88 + 0.12 * Math.sin(this.simTime * 2.1);
            ctx.save();
            ctx.globalAlpha = zoneRev;
            // Base disc
            ctx.fillStyle = "#78350f"; ctx.strokeStyle = "#451a03"; ctx.lineWidth = 1.0;
            ctx.beginPath(); ctx.ellipse(pLampBase.sx, pLampBase.sy, baseR, baseR * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Brass/oak stand pole
            ctx.lineCap = "round";
            ctx.strokeStyle = "#451a03"; ctx.lineWidth = stemW + 1.6;
            ctx.beginPath(); ctx.moveTo(pLampBase.sx, pLampBase.sy); ctx.lineTo(pLampTop.sx, pLampTop.sy); ctx.stroke();
            ctx.strokeStyle = "#d97706"; ctx.lineWidth = stemW;
            ctx.beginPath(); ctx.moveTo(pLampBase.sx, pLampBase.sy); ctx.lineTo(pLampTop.sx, pLampTop.sy); ctx.stroke();
            // Warm glowing trapezoid linen lampshade
            const sy0 = pLampTop.sy - shH * 0.48, sy1 = pLampTop.sy + shH * 0.52;
            ctx.fillStyle = `rgb(${Math.round(253 * glowPulse)},${Math.round(224 * glowPulse)},${Math.round(130 * glowPulse)})`;
            ctx.strokeStyle = "#b45309"; ctx.lineWidth = 1.15; ctx.lineJoin = "round";
            ctx.beginPath();
            ctx.moveTo(pLampTop.sx - shTopW, sy0);
            ctx.lineTo(pLampTop.sx + shTopW, sy0);
            ctx.lineTo(pLampTop.sx + shBotW, sy1);
            ctx.lineTo(pLampTop.sx - shBotW, sy1);
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
            // Warm bulb rim peeking under shade
            ctx.fillStyle = "#fef9c3";
            ctx.beginPath(); ctx.ellipse(pLampTop.sx, sy1, shBotW * 0.45, Math.max(1.5, shBotW * 0.18), 0, 0, Math.PI * 2); ctx.fill();
            ctx.restore();
          },
        });

        // 3B. Cozy Potted Lounge Plant mirroring the Floor Lamp on the LEFT shoulder of the woven rug!
        const plant = { x: -lamp.x, z: lamp.z };
        const pPlBase = this.project(plant.x, 0.018, plant.z);
        const pPlRim = this.project(plant.x, 0.24 * zoneRev, plant.z);
        const pPlMid = this.project(plant.x, 0.20 * zoneRev, plant.z);
        list.push({
          depth: pPlBase.depth + 1.85,
          draw: () => {
            const sr = Math.max(5.5, 0.19 * pPlBase.scale * zoneRev);
            ctx.save();
            ctx.globalAlpha = this.transparentBg ? 1.0 : zoneRev;
            ctx.fillStyle = this.isDark ? "rgba(2,6,23,0.42)" : "rgba(15,23,42,0.16)";
            ctx.beginPath(); ctx.ellipse(pPlBase.sx, pPlBase.sy + 1, sr, sr * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
            ctx.restore();
          },
        });
        list.push({
          depth: pPlMid.depth,
          draw: () => {
            const scPx = pPlRim.scale * zoneRev;
            const potTopW = Math.max(5.5, 0.145 * scPx);
            const potBotW = Math.max(4.0, 0.102 * scPx);
            const sinP = Math.sin(this.camPitch);
            const sway = Math.sin(this.simTime * 1.75) * 1.6;
            ctx.save();
            ctx.globalAlpha = zoneRev;
            // Tapered terracotta ceramic pot
            ctx.fillStyle = "#c2410c"; ctx.strokeStyle = "#7c2d12"; ctx.lineWidth = 1.1; ctx.lineJoin = "round";
            ctx.beginPath();
            ctx.moveTo(pPlRim.sx - potTopW, pPlRim.sy);
            ctx.lineTo(pPlRim.sx + potTopW, pPlRim.sy);
            ctx.lineTo(pPlBase.sx + potBotW, pPlBase.sy);
            ctx.lineTo(pPlBase.sx - potBotW, pPlBase.sy);
            ctx.closePath();
            ctx.fill(); ctx.stroke();
            // Pot lip rim & dark soil
            ctx.fillStyle = "#ea580c";
            ctx.beginPath(); ctx.roundRect(pPlRim.sx - potTopW * 1.10, pPlRim.sy - Math.max(2.2, potTopW * 0.28), potTopW * 2.20, Math.max(3.2, potTopW * 0.38), 2.0); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#3f2310";
            ctx.beginPath(); ctx.ellipse(pPlRim.sx, pPlRim.sy - Math.max(1.0, potTopW * 0.10), potTopW * 0.85, Math.max(1.8, potTopW * 0.42 * sinP), 0, 0, Math.PI * 2); ctx.fill();
            // 5 lush layered botanical leaf blades with gentle sway (100% Chroma-Key crisp!)
            const leaves = [
              { ang: -1.15, len: 1.55, wid: 0.48, col: "#15803d", rim: "#064e3b" },
              { ang:  1.10, len: 1.48, wid: 0.46, col: "#15803d", rim: "#064e3b" },
              { ang: -0.52, len: 1.85, wid: 0.52, col: "#22c55e", rim: "#14532d" },
              { ang:  0.55, len: 1.78, wid: 0.50, col: "#22c55e", rim: "#14532d" },
              { ang:  0.02, len: 2.05, wid: 0.54, col: "#4ade80", rim: "#15803d" },
            ];
            for (let li = 0; li < leaves.length; li++) {
              const lf = leaves[li];
              const tipX = pPlRim.sx + Math.sin(lf.ang) * potTopW * lf.len + sway * (0.4 + li * 0.14);
              const tipY = pPlRim.sy - Math.cos(lf.ang * 0.72) * potTopW * lf.len * 1.12;
              const mx = (pPlRim.sx + tipX) * 0.5, my = (pPlRim.sy + tipY) * 0.5;
              const dx = tipX - pPlRim.sx, dy = tipY - pPlRim.sy;
              const dLen = Math.max(1, Math.hypot(dx, dy));
              const nx = (-dy / dLen) * potTopW * lf.wid, ny = (dx / dLen) * potTopW * lf.wid;
              ctx.fillStyle = lf.col; ctx.strokeStyle = lf.rim; ctx.lineWidth = 0.95;
              ctx.beginPath();
              ctx.moveTo(pPlRim.sx, pPlRim.sy - 1);
              ctx.quadraticCurveTo(mx + nx, my + ny, tipX, tipY);
              ctx.quadraticCurveTo(mx - nx, my - ny, pPlRim.sx, pPlRim.sy - 1);
              ctx.closePath();
              ctx.fill(); ctx.stroke();
            }
            ctx.restore();
          },
        });
      }

      // 4. Individual Compact Plush Armchairs arranged side-by-side on the Communal Lounge Patio!
      for (const item of activeLoungers) {
        const { c, rev, lh } = item;
        const ci = safeModIdx(c.color_index, PALETTES.length);
        const st = SOFA_THEMES[safeModIdx(hashStr(c.id) + ci, SOFA_THEMES.length)];
        const cf = Math.cos(lh.facing), sf = Math.sin(lh.facing);
        const toC = (lx, ly, lz) => this.project(
          lh.x + (lx * cf + lz * sf) * rev,
          ly * rev,
          lh.z + (-lx * sf + lz * cf) * rev
        );
        // Reference all sofa sub-parts to common seated-belly height (y=0.48) so seat, backrest, armrests,
        // bolsters, and seated crew sort 100% consistently across ALL camera pitches (0.28..1.25) & 360° yaws!
        const chairRef = toC(0, 0.48, 0);
        const chairDepthAt = (pt, ly) => chairRef.depth + (pt.depth - toC(0, ly, 0).depth);

        // Helper: push a true 3D axis-aligned plush rounded block in chair local coords (auto backface-sorted!)
        const pushBox = (x0, x1, y0, y1, z0, z1, cols, depthBias = 0) => {
          const p000 = toC(x0, y0, z0), p100 = toC(x1, y0, z0), p101 = toC(x1, y0, z1), p001 = toC(x0, y0, z1);
          const p010 = toC(x0, y1, z0), p110 = toC(x1, y1, z0), p111 = toC(x1, y1, z1), p011 = toC(x0, y1, z1);
          const faces = [
            { pts: [p010, p110, p111, p011], fill: cols.top,   d: (p010.depth + p110.depth + p111.depth + p011.depth) * 0.25 },
            { pts: [p001, p101, p111, p011], fill: cols.front, d: (p001.depth + p101.depth + p111.depth + p011.depth) * 0.25 },
            { pts: [p100, p000, p010, p110], fill: cols.side,  d: (p100.depth + p000.depth + p010.depth + p110.depth) * 0.25 },
            { pts: [p000, p001, p011, p010], fill: cols.side,  d: (p000.depth + p001.depth + p011.depth + p010.depth) * 0.25 },
            { pts: [p101, p100, p110, p111], fill: cols.side,  d: (p101.depth + p100.depth + p110.depth + p111.depth) * 0.25 },
          ];
          faces.sort((a, b) => b.d - a.d);
          const midY = (y0 + y1) * 0.5;
          const midP = toC((x0 + x1) * 0.5, midY, (z0 + z1) * 0.5);
          const cDepth = chairDepthAt(midP, midY) + depthBias;
          list.push({
            depth: cDepth,
            draw: () => {
              ctx.save();
              ctx.globalAlpha = rev;
              ctx.lineJoin = "round";
              ctx.lineCap = "round";
              for (let i = 1; i < faces.length; i++) {
                const f = faces[i];
                ctx.fillStyle = f.fill;
                ctx.strokeStyle = cols.rim;
                ctx.lineWidth = 1.2;
                ctx.beginPath();
                ctx.moveTo(f.pts[0].sx, f.pts[0].sy);
                ctx.lineTo(f.pts[1].sx, f.pts[1].sy);
                ctx.lineTo(f.pts[2].sx, f.pts[2].sy);
                ctx.lineTo(f.pts[3].sx, f.pts[3].sy);
                ctx.closePath();
                ctx.fill();
                ctx.stroke();
              }
              ctx.restore();
            },
          });
        };

        // Subtle contact shadow grounding each armchair cleanly onto the shared woven rug
        const pSh = toC(0, 0.016, -0.02);
        list.push({
          depth: pSh.depth + 2.05,
          draw: () => {
            const rx = Math.max(9, 0.44 * pSh.scale * rev);
            const ry = Math.max(4.5, rx * Math.sin(this.camPitch) * 0.90);
            ctx.save();
            ctx.globalAlpha = rev;
            ctx.fillStyle = this.isDark ? "rgba(2,6,23,0.44)" : "rgba(15,23,42,0.16)";
            ctx.beginPath(); ctx.ellipse(pSh.sx, pSh.sy + 1.5, rx, ry, 0, 0, Math.PI * 2); ctx.fill();
            ctx.restore();
          },
        });

        // 4 Warm Oak Tapered Wooden Legs (strictly deeper than seat cushion so front legs NEVER poke through!)
        const seatCenterDepth = chairDepthAt(toC(0, 0.18, -0.03), 0.18) + 0.06;
        for (const [lx, lz] of [[-0.32, -0.29], [0.32, -0.29], [-0.32, 0.21], [0.32, 0.21]]) {
          const pBot = toC(lx * 1.06, 0.015, lz * 1.06);
          const pTop = toC(lx, 0.14, lz);
          const legMidD = (chairDepthAt(pBot, 0.015) + chairDepthAt(pTop, 0.14)) * 0.5;
          list.push({
            depth: Math.max(legMidD + 0.10, seatCenterDepth + 0.06),
            draw: () => {
              const lw = Math.max(2.0, 0.052 * pTop.scale * rev);
              ctx.save(); ctx.globalAlpha = rev; ctx.lineCap = "round";
              ctx.strokeStyle = "#451a03"; ctx.lineWidth = lw + 1.6;
              ctx.beginPath(); ctx.moveTo(pTop.sx, pTop.sy); ctx.lineTo(pBot.sx, pBot.sy); ctx.stroke();
              ctx.strokeStyle = "#b45309"; ctx.lineWidth = lw;
              ctx.beginPath(); ctx.moveTo(pTop.sx, pTop.sy); ctx.lineTo(pBot.sx, pBot.sy); ctx.stroke();
              ctx.restore();
            },
          });
        }

        // Compact Plush Seat Cushion (y=0.11..0.25, x=-0.35..+0.35; sits strictly beneath crew torso/legs & armrests!)
        pushBox(-0.35, 0.35, 0.11, 0.25, -0.32, 0.25, st, 0.06);

        // Shoulder-Height Tufted Backrest (y=0.24..0.56, z=-0.39..-0.23) — 100% head/face clear at all angles!
        pushBox(-0.37, 0.37, 0.24, 0.56, -0.39, -0.23, st, 0.0);
        const bL = toC(-0.32, 0.56, -0.31), bR = toC(0.32, 0.56, -0.31);
        const btn1 = toC(-0.12, 0.42, -0.225), btn2 = toC(0.12, 0.42, -0.225);
        const bFront = toC(0, 0.42, -0.225), bBack = toC(0, 0.42, -0.39);
        const bFrontVis = clamp((bBack.depth - bFront.depth) / Math.max(0.05, 0.165 * rev), 0, 1);
        list.push({
          depth: chairDepthAt(toC(0, 0.56, -0.31), 0.56) - 0.004,
          draw: () => {
            const r = Math.max(2.8, 0.064 * ((bL.scale + bR.scale) * 0.5) * rev);
            ctx.save(); ctx.globalAlpha = rev; ctx.lineCap = "round";
            ctx.strokeStyle = st.rim; ctx.lineWidth = r * 2 + 1.8;
            ctx.beginPath(); ctx.moveTo(bL.sx, bL.sy); ctx.lineTo(bR.sx, bR.sy); ctx.stroke();
            ctx.strokeStyle = st.top; ctx.lineWidth = r * 2;
            ctx.beginPath(); ctx.moveTo(bL.sx, bL.sy); ctx.lineTo(bR.sx, bR.sy); ctx.stroke();
            if (bFrontVis > 0.12) {
              const br = Math.max(1.5, 0.030 * bFront.scale * rev);
              const brX = br * clamp(bFrontVis, 0.15, 1.0);
              ctx.fillStyle = st.button;
              ctx.beginPath(); ctx.ellipse(btn1.sx, btn1.sy, brX, br, 0, 0, Math.PI * 2); ctx.fill();
              ctx.beginPath(); ctx.ellipse(btn2.sx, btn2.sy, brX, br, 0, 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          },
        });

        // Two Chubby Plush Rolled Armrests (compact outer width ±0.42 -> crisp clearance beside adjacent chairs!)
        for (const side of [-1, 1]) {
          const ax0 = side < 0 ? -0.42 : 0.30;
          const ax1 = side < 0 ? -0.30 : 0.42;
          pushBox(ax0, ax1, 0.16, 0.40, -0.34, 0.23, st, 0.0);
          const rBack = toC(side * 0.36, 0.40, -0.29), rFront = toC(side * 0.36, 0.40, 0.20);
          list.push({
            depth: chairDepthAt(toC(side * 0.36, 0.40, -0.045), 0.40) - 0.008,
            draw: () => {
              const r = Math.max(2.5, 0.064 * ((rBack.scale + rFront.scale) * 0.5) * rev);
              ctx.save(); ctx.globalAlpha = rev; ctx.lineCap = "round";
              ctx.strokeStyle = st.rim; ctx.lineWidth = r * 2 + 1.8;
              ctx.beginPath(); ctx.moveTo(rBack.sx, rBack.sy); ctx.lineTo(rFront.sx, rFront.sy); ctx.stroke();
              ctx.strokeStyle = st.top; ctx.lineWidth = r * 2;
              ctx.beginPath(); ctx.moveTo(rBack.sx, rBack.sy); ctx.lineTo(rFront.sx, rFront.sy); ctx.stroke();
              ctx.restore();
            },
          });
        }
      }
      // 5. Shared Cozy Lounge Social Emblem between two seated buddies who are toasting or chatting together!
      if (activeLoungers.length >= 2) {
        const paired = new Set();
        for (const item of activeLoungers) {
          const { c, v } = item;
          if (paired.has(c.id) || v.moving || (v.sitT || 0) < 0.75) continue;
          if ((v.idleState !== "toast" && v.idleState !== "look_friend") || !v.idleLookId) continue;
          const partner = activeLoungers.find((o) => o.c.id === v.idleLookId && !o.v.moving && (o.v.sitT || 0) >= 0.75);
          if (!partner) continue;
          const isToast = v.idleState === "toast" && partner.v.idleState === "toast";
          const isMutualChat = v.idleState === "look_friend" && partner.v.idleState === "look_friend" && partner.v.idleLookId === c.id;
          if (!isToast && !isMutualChat) continue;
          paired.add(c.id);
          paired.add(partner.c.id);

          const mx = (v.x + partner.v.x) * 0.5;
          const mz = (v.z + partner.v.z) * 0.5 + 0.18;
          const my = isToast ? 0.72 : 0.96;
          const pm = this.project(mx, my, mz);
          list.push({
            depth: pm.depth - 0.04,
            draw: () => {
              ctx.save();
              const bob = Math.sin(this.simTime * (isToast ? 6.2 : 3.6)) * 1.8;
              const cx = pm.sx, cy = pm.sy + bob;
              if (isToast) {
                // Festive golden star-clink burst right between two toasting mugs!
                const r = Math.max(5.5, 0.135 * pm.scale);
                const pulse = 0.84 + 0.16 * Math.sin(this.simTime * 8.0);
                ctx.fillStyle = "#fef08a";
                ctx.strokeStyle = "#d97706";
                ctx.lineWidth = 1.1;
                ctx.beginPath();
                for (let k = 0; k < 8; k++) {
                  const a = (k * Math.PI) / 4 + this.simTime * 0.9;
                  const rad = (k % 2 === 0 ? r : r * 0.42) * pulse;
                  const px = cx + Math.cos(a) * rad, py = cy + Math.sin(a) * rad;
                  if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
                }
                ctx.closePath();
                ctx.fill();
                ctx.stroke();
              } else {
                // Tiny cozy shared chat pill between two friendly lounging buddies
                const pw = Math.max(18, 0.34 * pm.scale), ph = Math.max(10, pw * 0.54);
                ctx.fillStyle = this.isDark ? (this.transparentBg ? "#1e1b24" : "rgba(30,27,36,0.94)") : "#fffbeb";
                ctx.strokeStyle = this.isDark ? "#fbbf24" : "#d97706";
                ctx.lineWidth = 1.05;
                ctx.beginPath();
                ctx.roundRect(cx - pw * 0.5, cy - ph * 0.5, pw, ph, ph * 0.5);
                ctx.fill();
                ctx.stroke();
                // 3 warm animated chat dots inside
                for (let d = 0; d < 3; d++) {
                  const dp = Math.sin(this.simTime * 5.0 - d * 1.05);
                  const dr = Math.max(1.1, ph * 0.16);
                  ctx.fillStyle = dp > 0.3 ? "#fbbf24" : (this.isDark ? "#fde68a" : "#b45309");
                  ctx.beginPath();
                  ctx.arc(cx + (d - 1) * (pw * 0.24), cy - Math.max(0, dp) * 1.4, dr, 0, Math.PI * 2);
                  ctx.fill();
                }
              }
              ctx.restore();
            },
          });
        }
      }
    },

    _buildArchiveTotem(list) {
      const rev = easeOut(this.archiveGhost.reveal || 0);
      if (rev <= 0.02) return;
      const ctx = this.ctx, ax = this.archivePos.x, az = this.archivePos.z;
      const pBase = this.project(ax, 0.02, az);
      const pTop = this.project(ax, 0.34 * rev, az);
      const pCrystal = this.project(ax, 0.62 * rev + Math.sin(this.simTime * 2.4) * 0.04, az);
      const active = this.archiveGhost.active;

      list.push({
        depth: pBase.depth + 0.3,
        draw: () => {
          const rr = 0.44 * pBase.scale * (0.72 + 0.28 * rev);
          ctx.save(); ctx.globalAlpha = rev;
          if (!this.transparentBg) {
            const g = ctx.createRadialGradient(pBase.sx, pBase.sy, rr * 0.1, pBase.sx, pBase.sy, rr * 1.2);
            g.addColorStop(0, `rgba(56,189,248,${0.18 + active * 0.25})`); g.addColorStop(1, "rgba(56,189,248,0)");
            ctx.fillStyle = g; ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 1.2, rr * 1.2 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
          }
          ctx.strokeStyle = `rgba(56,189,248,${0.42 + active * 0.48})`; ctx.lineWidth = 1.2; ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 0.9, rr * 0.9 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
          const pw = 0.23 * pBase.scale * (0.75 + 0.25 * rev);
          ctx.fillStyle = this.isDark ? "rgba(30,41,59,0.95)" : "rgba(148,163,184,0.92)";
          ctx.strokeStyle = "rgba(56,189,248,0.55)"; ctx.lineWidth = 1.1;
          ctx.beginPath(); ctx.roundRect(pBase.sx - pw, pTop.sy, pw * 2, Math.max(6, pBase.sy - pTop.sy), 4); ctx.fill(); ctx.stroke();
          ctx.fillStyle = this.isDark ? "rgba(51,65,85,0.95)" : "rgba(226,232,240,0.96)";
          ctx.beginPath(); ctx.ellipse(pTop.sx, pTop.sy, pw, pw * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.55);
          ctx.font = `700 ${(7.6 * fs).toFixed(1)}px ${UI_FONT}`;
          const lbl = this._tr("stage.archive", "ARCHIVE");
          const lblW = ctx.measureText(lbl).width;
          const axClamped = clamp(pBase.sx, lblW * 0.5 + 8, this.width - lblW * 0.5 - 8);
          ctx.fillStyle = this.isDark ? "#7dd3fc" : "#0369a1"; ctx.textAlign = "center"; ctx.textBaseline = "top";
          ctx.fillText(lbl, axClamped, pBase.sy + rr * Math.sin(this.camPitch) + 2);
          ctx.restore();
        },
      });

      if (active < 0.85) {
        list.push({
          depth: pCrystal.depth - 0.05,
          draw: () => {
            const s = Math.max(6, 0.17 * pCrystal.scale * rev);
            ctx.save(); ctx.globalAlpha = (1 - active) * rev;
            ctx.fillStyle = "rgba(56,189,248,0.28)"; ctx.strokeStyle = "#7dd3fc"; ctx.lineWidth = 1.3;
            ctx.beginPath(); ctx.moveTo(pCrystal.sx, pCrystal.sy - s * 1.25); ctx.lineTo(pCrystal.sx + s * 0.72, pCrystal.sy); ctx.lineTo(pCrystal.sx, pCrystal.sy + s * 1.15); ctx.lineTo(pCrystal.sx - s * 0.72, pCrystal.sy); ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      }

      if (active > 0.04) {
        const ga = easeOut(active), bob = Math.sin(this.simTime * 4) * 0.04;
        const pHead = this.project(ax, 0.38 + 0.76 * ga + bob, az);
        const pTorso = this.project(ax, 0.38 + 0.42 * ga + bob, az);
        const pBaseBeam = this.project(ax, 0.34, az);
        list.push({
          depth: pHead.depth - 0.08,
          draw: () => {
            const hr = Math.max(5.5, 0.19 * pHead.scale * ga);
            ctx.save(); ctx.globalAlpha = this.transparentBg ? 1.0 : ga * 0.88;
            if (!this.transparentBg) {
              const bg = ctx.createLinearGradient(0, pBaseBeam.sy, 0, pHead.sy);
              bg.addColorStop(0, "rgba(56,189,248,0.36)"); bg.addColorStop(1, "rgba(56,189,248,0.03)");
              ctx.fillStyle = bg;
              ctx.beginPath(); ctx.moveTo(pBaseBeam.sx - hr * 0.8, pBaseBeam.sy); ctx.lineTo(pBaseBeam.sx + hr * 0.8, pBaseBeam.sy); ctx.lineTo(pHead.sx + hr * 1.5, pHead.sy); ctx.lineTo(pHead.sx - hr * 1.5, pHead.sy); ctx.closePath(); ctx.fill();
            }
            // Plump glowing translucent chibi ghost body + soft wispy tail (cohesive with main beans!)
            const wave = Math.sin(this.simTime * 7.5) * hr * 0.24;
            const armW = Math.max(2.8, hr * 0.30);
            ctx.lineCap = "round"; ctx.lineJoin = "round";
            ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = armW + 2.2;
            ctx.beginPath();
            ctx.moveTo(pTorso.sx - hr * 0.48, pTorso.sy - hr * 0.06); ctx.quadraticCurveTo(pTorso.sx - hr * 0.88, pTorso.sy - hr * 0.04, pTorso.sx - hr * 1.00, pTorso.sy - hr * 0.30 + wave);
            ctx.moveTo(pTorso.sx + hr * 0.48, pTorso.sy - hr * 0.06); ctx.quadraticCurveTo(pTorso.sx + hr * 0.88, pTorso.sy + hr * 0.04, pTorso.sx + hr * 0.96, pTorso.sy + hr * 0.12 - wave * 0.5);
            ctx.stroke();
            ctx.strokeStyle = "rgba(186,230,253,0.75)"; ctx.lineWidth = armW;
            ctx.stroke();
            const gBody = ctx.createRadialGradient(pTorso.sx - hr * 0.22, pTorso.sy - hr * 0.22, hr * 0.08, pTorso.sx, pTorso.sy, hr * 0.92);
            gBody.addColorStop(0, "rgba(224,242,254,0.85)"); gBody.addColorStop(0.55, "rgba(56,189,248,0.52)"); gBody.addColorStop(1, "rgba(14,116,144,0.32)");
            ctx.fillStyle = gBody; ctx.strokeStyle = "#bae6fd"; ctx.lineWidth = 1.2;
            ctx.beginPath();
            ctx.ellipse(pTorso.sx, pTorso.sy + hr * 0.04, hr * 0.68, hr * 0.64, 0, 0, Math.PI * 2);
            ctx.fill(); ctx.stroke();
            const gHead = ctx.createRadialGradient(pHead.sx - hr * 0.28, pHead.sy - hr * 0.30, hr * 0.10, pHead.sx, pHead.sy, hr * 1.05);
            gHead.addColorStop(0, "rgba(240,249,255,0.92)"); gHead.addColorStop(0.50, "rgba(125,211,252,0.62)"); gHead.addColorStop(1, "rgba(2,132,199,0.42)");
            ctx.fillStyle = gHead; ctx.strokeStyle = "#bae6fd"; ctx.lineWidth = 1.35;
            ctx.beginPath(); ctx.ellipse(pHead.sx, pHead.sy, hr * 1.04, hr * 0.94, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.fillStyle = this.isDark ? "#e0f2fe" : "#0c4a6e";
            ctx.beginPath(); ctx.arc(pHead.sx - hr * 0.30, pHead.sy - hr * 0.04, hr * 0.14, 0, Math.PI * 2); ctx.arc(pHead.sx + hr * 0.30, pHead.sy - hr * 0.04, hr * 0.14, 0, Math.PI * 2); ctx.fill();
            ctx.strokeStyle = this.isDark ? "#e0f2fe" : "#0c4a6e"; ctx.lineWidth = Math.max(1.0, hr * 0.09);
            ctx.beginPath(); ctx.arc(pHead.sx, pHead.sy + hr * 0.18, hr * 0.22, 0.15 * Math.PI, 0.85 * Math.PI); ctx.stroke();
            const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.65);
            ctx.font = `600 ${(8.2 * fs).toFixed(1)}px ${UI_FONT}`;
            const txt = `👻 ${this.archiveGhost.label}`;
            const bw = ctx.measureText(txt).width + 10 * fs;
            const bh = (/[\u0E00-\u0E7F]/.test(txt) ? 16.5 : 14.5) * fs;
            const bx = clamp(pHead.sx, bw * 0.5 + 8, this.width - bw * 0.5 - 8);
            const by = clamp(pHead.sy - hr * 2.38, 8, this.height - bh - 8);
            ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.88)") : "#ffffff";
            ctx.strokeStyle = this.isDark ? "#38bdf8" : "#0284c7"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.roundRect(bx - bw / 2, by, bw, bh, 5 * fs); ctx.fill(); ctx.stroke();
            ctx.fillStyle = this.isDark ? "#bae6fd" : "#0369a1"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText(txt, bx, by + bh * 0.5 + 0.5);
            ctx.restore();
          },
        });
      }
    },

    _buildLocalAiStation(list) {
      const rev = easeOut(this.localAiStation.reveal || 0);
      if (rev <= 0.02) return;
      const ctx = this.ctx, lx = this.localAiPos.x, lz = this.localAiPos.z;
      const pBase = this.project(lx, 0.02, lz);
      const pTop = this.project(lx, 0.32 * rev, lz);
      const pCore = this.project(lx, 0.62 * rev + Math.sin(this.simTime * 2.6) * 0.04, lz);
      const active = this.localAiStation.active;

      list.push({
        depth: pBase.depth + 0.3,
        draw: () => {
          const rr = 0.48 * pBase.scale * (0.72 + 0.28 * rev);
          ctx.save(); ctx.globalAlpha = rev;
          if (!this.transparentBg) {
            const g = ctx.createRadialGradient(pBase.sx, pBase.sy, rr * 0.1, pBase.sx, pBase.sy, rr * (1.2 + 0.35 * active));
            g.addColorStop(0, `rgba(74,222,128,${(0.18 + active * 0.34).toFixed(2)})`);
            g.addColorStop(1, "rgba(74,222,128,0)");
            ctx.fillStyle = g;
            ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 1.45, rr * 1.45 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
          }
          ctx.strokeStyle = `rgba(74,222,128,${(0.42 + active * 0.52).toFixed(2)})`;
          ctx.lineWidth = 1.2 + 0.6 * active; ctx.setLineDash([4, 3]);
          ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 0.94, rr * 0.94 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke();
          if (active > 0.15) {
            const pulse = 0.5 + 0.5 * Math.sin(this.simTime * 5.2);
            ctx.strokeStyle = `rgba(74,222,128,${(0.32 * active * (0.5 + 0.5 * pulse)).toFixed(2)})`;
            ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * (1.28 + 0.14 * pulse), rr * (1.28 + 0.14 * pulse) * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke();
          }
          ctx.setLineDash([]);
          const pw = 0.25 * pBase.scale * (0.75 + 0.25 * rev);
          ctx.fillStyle = this.isDark ? "rgba(20,34,36,0.96)" : "rgba(148,163,184,0.92)";
          ctx.strokeStyle = `rgba(74,222,128,${(0.55 + 0.40 * active).toFixed(2)})`; ctx.lineWidth = 1.2;
          ctx.beginPath(); ctx.roundRect(pBase.sx - pw, pTop.sy, pw * 2, Math.max(6, pBase.sy - pTop.sy), 4); ctx.fill(); ctx.stroke();
          ctx.fillStyle = this.isDark ? "rgba(30,52,48,0.95)" : "rgba(226,232,240,0.96)";
          ctx.beginPath(); ctx.ellipse(pTop.sx, pTop.sy, pw, pw * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.55);
          ctx.font = `700 ${(7.6 * fs).toFixed(1)}px ${UI_FONT}`;
          const lbl = this._tr("stage.local_ai", "LOCAL AI");
          const lblW = ctx.measureText(lbl).width;
          const lxClamped = clamp(pBase.sx, lblW * 0.5 + 8, this.width - lblW * 0.5 - 8);
          ctx.fillStyle = this.isDark ? "#4ade80" : "#15803d"; ctx.textAlign = "center"; ctx.textBaseline = "top";
          ctx.fillText(lbl, lxClamped, pBase.sy + rr * Math.sin(this.camPitch) + 2);
          ctx.restore();
        },
      });

      // Standby floating emerald AI Core Cube (fades smoothly into the Local AI Sprite when active!)
      if (active < 0.85) {
        list.push({
          depth: pCore.depth - 0.05,
          draw: () => {
            const s = Math.max(6, 0.17 * pCore.scale * rev);
            ctx.save(); ctx.globalAlpha = (1 - active) * rev;
            ctx.fillStyle = "rgba(74,222,128,0.24)"; ctx.strokeStyle = "#4ade80"; ctx.lineWidth = 1.3;
            ctx.beginPath(); ctx.roundRect(pCore.sx - s * 0.78, pCore.sy - s * 0.78, s * 1.56, s * 1.56, 3.5); ctx.fill(); ctx.stroke();
            ctx.fillStyle = this.isDark ? "#86efac" : "#065f46"; ctx.font = `700 ${Math.max(6.5, s * 0.72).toFixed(1)}px ${UI_FONT}`;
            ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText("AI", pCore.sx, pCore.sy + 0.5);
            ctx.restore();
          },
        });
      }

      // Active Local AI Sprite: cute chibi AI assistant wearing front-facing VR Cyber Goggles rising out of the station!
      if (active > 0.04) {
        const ga = easeOut(active), bob = Math.sin(this.simTime * 4.5) * 0.035;
        const pHead = this.project(lx, 0.36 + 0.74 * ga + bob, lz);
        const pTorso = this.project(lx, 0.36 + 0.49 * ga + bob, lz);
        const pBaseBeam = this.project(lx, 0.32, lz);
        list.push({
          depth: pHead.depth - 0.09,
          draw: () => {
            const hr = Math.max(6.0, 0.21 * pHead.scale * ga);
            ctx.save(); ctx.globalAlpha = this.transparentBg ? 1.0 : ga * 0.96;
            // Upward neon-lime holo energy cone (disabled in Win32 chroma-key mode to prevent dark halo!)
            if (!this.transparentBg) {
              const bg = ctx.createLinearGradient(0, pBaseBeam.sy, 0, pHead.sy);
              bg.addColorStop(0, "rgba(74,222,128,0.40)"); bg.addColorStop(1, "rgba(74,222,128,0.03)");
              ctx.fillStyle = bg;
              ctx.beginPath();
              ctx.moveTo(pBaseBeam.sx - hr * 0.85, pBaseBeam.sy); ctx.lineTo(pBaseBeam.sx + hr * 0.85, pBaseBeam.sy);
              ctx.lineTo(pHead.sx + hr * 1.55, pHead.sy); ctx.lineTo(pHead.sx - hr * 1.55, pHead.sy);
              ctx.closePath(); ctx.fill();
            }
            // Matching outlined stubby marshmallow arms (cohesive with main chibi crew style!)
            const sw = Math.sin(this.simTime * 8.5) * hr * 0.20;
            const armW = Math.max(3.2, hr * 0.34);
            const armOl = Math.max(1.1, armW * 0.28);
            const drawArms = (ox = 0, oy = 0) => {
              ctx.beginPath();
              ctx.moveTo(pTorso.sx - hr * 0.54 + ox, pTorso.sy - hr * 0.06 + oy);
              ctx.quadraticCurveTo(pTorso.sx - hr * 0.92 + ox, pTorso.sy - hr * 0.02 + sw * 0.5 + oy, pTorso.sx - hr * 0.98 + ox, pTorso.sy - hr * 0.28 + sw + oy);
              ctx.moveTo(pTorso.sx + hr * 0.54 + ox, pTorso.sy - hr * 0.06 + oy);
              ctx.quadraticCurveTo(pTorso.sx + hr * 0.92 + ox, pTorso.sy - hr * 0.02 - sw * 0.5 + oy, pTorso.sx + hr * 0.98 + ox, pTorso.sy - hr * 0.28 - sw + oy);
              ctx.stroke();
            };
            ctx.lineCap = "round"; ctx.lineJoin = "round";
            ctx.strokeStyle = "#064e3b"; ctx.lineWidth = armW + armOl * 2; drawArms();
            ctx.strokeStyle = "#34d399"; ctx.lineWidth = armW; drawArms();
            ctx.strokeStyle = "rgba(209,250,229,0.55)"; ctx.lineWidth = Math.max(0.9, armW * 0.28); drawArms(-armW * 0.14, -armW * 0.14);
            // Plump mint-green sprite body tucked snugly under head
            const tb = ctx.createRadialGradient(pTorso.sx - hr * 0.25, pTorso.sy - hr * 0.25, hr * 0.1, pTorso.sx, pTorso.sy, hr * 0.9);
            tb.addColorStop(0, "#ecfdf5"); tb.addColorStop(0.5, "#34d399"); tb.addColorStop(1, "#065f46");
            ctx.fillStyle = tb; ctx.strokeStyle = "#064e3b"; ctx.lineWidth = 1.2;
            ctx.beginPath(); ctx.ellipse(pTorso.sx, pTorso.sy, hr * 0.72, hr * 0.68, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Cute mini glowing antenna on top of head
            const antSway = Math.sin(this.simTime * 5.0) * hr * 0.10;
            ctx.strokeStyle = "#064e3b"; ctx.lineWidth = Math.max(1.4, hr * 0.13);
            ctx.beginPath(); ctx.moveTo(pHead.sx, pHead.sy - hr * 0.92); ctx.lineTo(pHead.sx + antSway, pHead.sy - hr * 1.24); ctx.stroke();
            ctx.fillStyle = "#86efac"; ctx.strokeStyle = "#065f46"; ctx.lineWidth = 1.0;
            ctx.beginPath(); ctx.arc(pHead.sx + antSway, pHead.sy - hr * 1.28, Math.max(2.0, hr * 0.14), 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Round sprite head
            const hg = ctx.createRadialGradient(pHead.sx - hr * 0.30, pHead.sy - hr * 0.32, hr * 0.12, pHead.sx, pHead.sy, hr * 1.05);
            hg.addColorStop(0, "#ffffff"); hg.addColorStop(0.32, "#d1fae5"); hg.addColorStop(0.76, "#34d399"); hg.addColorStop(1, "#065f46");
            ctx.fillStyle = hg; ctx.strokeStyle = "#065f46"; ctx.lineWidth = 1.2;
            ctx.beginPath(); ctx.ellipse(pHead.sx, pHead.sy, hr * 1.05, hr * 0.95, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Front-facing dark VR Cyber Goggles with neon-lime rim + anime diagonal shine (//) — safe at ALL scales!
            const vx = pHead.sx - hr * 0.78, vy = pHead.sy - hr * 0.16, vw = hr * 1.56, vh = hr * 0.44;
            const vPad = Math.min(1.8, vh * 0.22);
            ctx.fillStyle = "#0f172a"; ctx.strokeStyle = "#4ade80"; ctx.lineWidth = Math.max(1.2, hr * 0.11);
            ctx.beginPath(); ctx.roundRect(vx, vy, vw, vh, Math.min(4.5, vh * 0.45)); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "rgba(74,222,128,0.34)";
            ctx.beginPath(); ctx.roundRect(vx + vPad, vy + vPad, Math.max(1, vw - vPad * 2), Math.max(1, vh - vPad * 2), Math.min(3, vh * 0.3)); ctx.fill();
            ctx.strokeStyle = "rgba(236,253,245,0.78)"; ctx.lineWidth = Math.max(1.0, hr * 0.09);
            ctx.beginPath();
            ctx.moveTo(vx + vw * 0.24, vy + vh * 0.74); ctx.lineTo(vx + vw * 0.36, vy + vh * 0.26);
            ctx.moveTo(vx + vw * 0.40, vy + vh * 0.64); ctx.lineTo(vx + vw * 0.48, vy + vh * 0.34);
            ctx.stroke();
            // Cute tiny happy smile below VR visor
            ctx.strokeStyle = "#064e3b"; ctx.lineWidth = Math.max(1.0, hr * 0.08);
            ctx.beginPath(); ctx.arc(pHead.sx, pHead.sy + hr * 0.34, hr * 0.16, 0.15 * Math.PI, 0.85 * Math.PI); ctx.stroke();
            // Live model/tool badge above Local AI Sprite (clamped safely for 9:16 + cohesive Light/Dark fill!)
            const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.65);
            ctx.font = `700 ${(8.2 * fs).toFixed(1)}px ${UI_FONT}`;
            const txt = `⚡ ${this.localAiStation.label || this._tr("stage.local_ai", "LOCAL AI")}`;
            const bw = ctx.measureText(txt).width + 12 * fs;
            const bh = (/[\u0E00-\u0E7F]/.test(txt) ? 17.5 : 15.5) * fs;
            const bx = clamp(pHead.sx, bw * 0.5 + 8, this.width - bw * 0.5 - 8);
            const by = clamp(pHead.sy - hr * 2.42, 8, this.height - bh - 8);
            ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.92)") : "#ffffff";
            ctx.strokeStyle = this.isDark ? "#4ade80" : "#15803d"; ctx.lineWidth = 1.1;
            ctx.beginPath(); ctx.roundRect(bx - bw / 2, by, bw, bh, 6 * fs); ctx.fill(); ctx.stroke();
            ctx.fillStyle = this.isDark ? "#86efac" : "#15803d"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText(txt, bx, by + bh * 0.5 + 0.5);
            ctx.restore();
          },
        });
      }
    },

    _buildWebStation(list) {
      const rev = easeOut(this.webStation.reveal || 0);
      if (rev <= 0.02) return;
      const ctx = this.ctx, wx = this.webPos.x, wz = this.webPos.z;
      const pBase = this.project(wx, 0.02, wz);
      const pTop = this.project(wx, 0.24 * rev, wz);
      const pGlobe = this.project(wx, 0.54 * rev + Math.sin(this.simTime * 2.4) * 0.03, wz);
      const active = this.webStation.active;

      list.push({
        depth: pBase.depth + 0.3,
        draw: () => {
          const rr = 0.44 * pBase.scale * (0.72 + 0.28 * rev);
          ctx.save(); ctx.globalAlpha = rev;
          if (!this.transparentBg) {
            const g = ctx.createRadialGradient(pBase.sx, pBase.sy, rr * 0.1, pBase.sx, pBase.sy, rr * (1.15 + 0.35 * active));
            g.addColorStop(0, `rgba(6,182,212,${(0.16 + active * 0.32).toFixed(2)})`);
            g.addColorStop(1, "rgba(6,182,212,0)");
            ctx.fillStyle = g;
            ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 1.4, rr * 1.4 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
          }
          ctx.strokeStyle = `rgba(6,182,212,${(0.40 + active * 0.54).toFixed(2)})`;
          ctx.lineWidth = 1.15 + 0.5 * active; ctx.setLineDash([3, 3]);
          ctx.beginPath(); ctx.ellipse(pBase.sx, pBase.sy, rr * 0.9, rr * 0.9 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
          const pw = 0.22 * pBase.scale * (0.75 + 0.25 * rev);
          ctx.fillStyle = this.isDark ? "rgba(18,34,48,0.95)" : "rgba(148,163,184,0.92)";
          ctx.strokeStyle = `rgba(34,211,238,${(0.50 + 0.45 * active).toFixed(2)})`; ctx.lineWidth = 1.1;
          ctx.beginPath(); ctx.roundRect(pBase.sx - pw, pTop.sy, pw * 2, Math.max(5, pBase.sy - pTop.sy), 4); ctx.fill(); ctx.stroke();
          ctx.fillStyle = this.isDark ? "rgba(30,52,68,0.95)" : "rgba(226,232,240,0.96)";
          ctx.beginPath(); ctx.ellipse(pTop.sx, pTop.sy, pw, pw * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.55);
          ctx.font = `700 ${(7.6 * fs).toFixed(1)}px ${UI_FONT}`;
          const lbl = this._tr("stage.web", "WEB");
          const lblW = ctx.measureText(lbl).width;
          const wxClamped = clamp(pBase.sx, lblW * 0.5 + 8, this.width - lblW * 0.5 - 8);
          ctx.fillStyle = this.isDark ? "#22d3ee" : "#0e7490"; ctx.textAlign = "center"; ctx.textBaseline = "top";
          ctx.fillText(lbl, wxClamped, pBase.sy + rr * Math.sin(this.camPitch) + 2);
          ctx.restore();
        },
      });

      // Sleek hovering cyan wireframe Holographic Globe + pulsing Wi-Fi radar arcs when active!
      const pTag = this.project(wx * 1.12, 0.96, wz * 1.12);
      list.push({
        depth: pGlobe.depth - 0.06,
        draw: () => {
          const gr = Math.max(6.5, (0.19 + 0.05 * active) * pGlobe.scale * (0.75 + 0.25 * rev));
          ctx.save(); ctx.globalAlpha = rev;
          // Soft translucent globe fill + wireframe equator & spinning meridian
          ctx.fillStyle = `rgba(6,182,212,${(0.14 + 0.22 * active).toFixed(2)})`;
          ctx.strokeStyle = active > 0.1 ? "#22d3ee" : "rgba(34,211,238,0.70)";
          ctx.lineWidth = 1.15 + 0.35 * active;
          ctx.beginPath(); ctx.arc(pGlobe.sx, pGlobe.sy, gr, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.beginPath(); ctx.ellipse(pGlobe.sx, pGlobe.sy, gr, gr * 0.34, 0, 0, Math.PI * 2); ctx.stroke();
          const spin = Math.abs(Math.cos(this.simTime * (1.2 + 2.8 * active)));
          ctx.beginPath(); ctx.ellipse(pGlobe.sx, pGlobe.sy, Math.max(1.5, gr * spin), gr, 0, 0, Math.PI * 2); ctx.stroke();

          if (active > 0.08) {
            // Pulsing cyan Wi-Fi / radar waves radiating above the globe (crisp opaque strokes in Chroma-Key overlay!)
            const wp = (this.simTime * 2.0) % 1;
            for (let k = 0; k < 2; k++) {
              const ph = (wp + k * 0.5) % 1;
              if (this.transparentBg && ph > 0.78) continue;
              const ar = gr * (1.1 + 1.15 * ph);
              ctx.strokeStyle = this.transparentBg
                ? (ph < 0.45 ? "#22d3ee" : "#0891b2")
                : `rgba(34,211,238,${(0.85 * active * (1 - ph)).toFixed(2)})`;
              ctx.lineWidth = this.transparentBg ? Math.max(0.9, 1.8 * (1 - ph)) : 1.5;
              ctx.lineCap = "round";
              ctx.beginPath(); ctx.arc(pGlobe.sx, pGlobe.sy - gr * 0.35, ar, Math.PI * 1.20, Math.PI * 1.80); ctx.stroke();
            }
            const fs = clamp(Math.min(this.width || 640, this.height || 480) / 480, 0.96, 1.65);
            ctx.font = `700 ${(8.0 * fs).toFixed(1)}px ${UI_FONT}`;
            const txt = `${this._tr("stage.web", "WEB")} · ${this.webStation.label || this._tr("stage.searching", "Searching")}`;
            const bw = ctx.measureText(txt).width + 10 * fs;
            const bh = (/[\u0E00-\u0E7F]/.test(txt) ? 16.5 : 14.5) * fs;
            const tx = clamp(pTag.sx, bw * 0.5 + 8, this.width - bw * 0.5 - 8);
            const ty = clamp(pTag.sy, 14, this.height - 14);
            ctx.globalAlpha = this.transparentBg ? 1.0 : easeOut(active);
            ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.92)") : "#ffffff";
            ctx.strokeStyle = this.isDark ? "#22d3ee" : "#0891b2"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.roundRect(tx - bw / 2, ty - bh * 0.5, bw, bh, 5.5 * fs); ctx.fill(); ctx.stroke();
            ctx.fillStyle = this.isDark ? "#a5f3fc" : "#0e7490"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText(txt, tx, ty + 0.5);
          }
          ctx.restore();
        },
      });
    },

    _buildRegisteredProps(list) {
      if (!R || !R.stageProps) return;
      const keys = Object.keys(R.stageProps);
      for (let i = 0; i < keys.length; i++) {
        const fn = R.stageProps[keys[i]];
        if (typeof fn === "function") {
          try { fn(this, list, P); } catch (_) {}
        }
      }
    },
  };

  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
  global.IdleCrewsStageModules.worldScenery = WorldSceneryModule;
})(window);
