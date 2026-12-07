/**
 * IdleCrews Ground Work Aura, Rising Sparks & 3D Floating Hologram Work Screens Module
 *
 * Extensible via `IdleCrewsRegistry.registerHoloScreen(activityOrId, drawFn)` for custom
 * holographic screens or sponsor widgets without modifying core 3D orientation/backplate math.
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  const R = global.IdleCrewsRegistry;
  const { getActInfo, clamp, lerp, easeOut, mixHex } = P;

  const HoloFxModule = {
    _buildOrbitHalo(c, v, list) {
      if (c.zone !== "working" || v.auraAlpha < 0.05) return;
      const auraEase = easeOut(clamp(v.auraAlpha, 0, 1));
      if (this.transparentBg && auraEase < 0.16) return;
      const visSc = this.transparentBg ? auraEase : 1.0;
      const ctx = this.ctx;
      const info = getActInfo(c.activity);
      const act = c.activity || "coding";
      const hT = easeOut(v.hoverT || 0);
      const depthLift = 2.0 * hT;
      const bodySc = (c.is_subagent ? 0.72 : 0.94) * easeOut(v.spawnT) * (1 + 0.58 * hT);
      const sc = (c.is_subagent ? 0.72 : 1.0) * (1 + 0.62 * hT) * visSc;
      const isF = c.id === this.focusedId || c.parent_id === this.focusedId;
      const baseInt = this.autoDim ? (isF ? 1.0 : 0.52) : 0.94;
      const intensity = lerp(baseInt, 1.0, hT) * v.auraAlpha;
      const yBase = v.yFloor;
      const t = this.simTime;
      const pulse = 0.5 + 0.5 * Math.sin(t * 3.4 + v.seed);

      // ---- 1. CLEAN LAYERED GROUND WORK AURA (under feet — ZERO clutter blocking face or holo screen!) ----
      const pFloor = this.project(v.x, yBase + 0.02, v.z);
      const innerR = (0.43 + 0.025 * pulse) * sc * pFloor.scale;
      const outerR = (0.60 + 0.015 * pulse) * sc * pFloor.scale;
      const sinP = Math.sin(this.camPitch);
      list.push({
        depth: pFloor.depth + 0.22,
        draw: () => {
          ctx.save();
          if (!this.transparentBg) {
            // Soft radial studio ground glow (web preview)
            ctx.globalAlpha = intensity * (0.34 + 0.14 * pulse);
            const gg = ctx.createRadialGradient(pFloor.sx, pFloor.sy, innerR * 0.15, pFloor.sx, pFloor.sy, outerR * 1.15);
            gg.addColorStop(0, `rgba(${info.rgb},0.55)`);
            gg.addColorStop(0.65, `rgba(${info.rgb},0.18)`);
            gg.addColorStop(1, `rgba(${info.rgb},0)`);
            ctx.fillStyle = gg;
            ctx.beginPath();
            ctx.ellipse(pFloor.sx, pFloor.sy, outerR * 1.15, outerR * 1.15 * sinP, 0, 0, Math.PI * 2);
            ctx.fill();
          }
          // Crisp Chroma-Key-safe inner luminous ground ring
          ctx.globalAlpha = this.transparentBg ? 1.0 : intensity * (0.78 + 0.20 * pulse);
          ctx.strokeStyle = this.transparentBg
            ? mixHex(info.color, this.isDark ? "#0f172a" : "#ffffff", (isF || hT > 0.2) ? 0.12 : 0.34)
            : info.color;
          ctx.lineWidth = (1.35 + 0.55 * hT) * (c.is_subagent ? 0.85 : 1.0);
          ctx.beginPath();
          ctx.ellipse(pFloor.sx, pFloor.sy, innerR, innerR * sinP, 0, 0, Math.PI * 2);
          ctx.stroke();

          // 3 sleek rotating outer energy sweep arcs on the ground
          const arcPhase = (v.ringPhase || 0) * 1.15;
          ctx.strokeStyle = this.transparentBg
            ? mixHex(info.color, this.isDark ? "#1e293b" : "#cbd5e1", (isF || hT > 0.2) ? 0.22 : 0.48)
            : info.color;
          ctx.globalAlpha = this.transparentBg ? 1.0 : intensity * 0.72;
          ctx.lineWidth = (1.75 + 0.55 * hT) * (c.is_subagent ? 0.8 : 1.0);
          ctx.lineCap = "round";
          for (let k = 0; k < 3; k++) {
            const a0 = arcPhase + (k * Math.PI * 2) / 3;
            ctx.beginPath();
            ctx.ellipse(pFloor.sx, pFloor.sy, outerR, outerR * sinP, 0, a0, a0 + 0.95);
            ctx.stroke();
          }
          ctx.restore();
        },
      });

      // Soft ambient upward aura light-cone in non-transparent web mode
      if ((isF || hT > 0.05) && !c.is_subagent && !this.transparentBg) {
        const pTop = this.project(v.x, yBase + 0.64 * (1 + 0.42 * hT), v.z);
        const rx = 0.46 * (1 + 0.44 * hT) * pFloor.scale, ry = rx * sinP;
        const coneAlpha = v.auraAlpha * (isF ? 0.82 : hT * 0.82);
        list.push({
          depth: pFloor.depth + 0.18,
          draw: () => {
            ctx.save(); ctx.globalAlpha = coneAlpha;
            const cg = ctx.createLinearGradient(0, pFloor.sy, 0, pTop.sy);
            cg.addColorStop(0, `rgba(${info.rgb},${0.20 + 0.10 * hT})`);
            cg.addColorStop(0.55, `rgba(${info.rgb},0.07)`);
            cg.addColorStop(1, `rgba(${info.rgb},0)`);
            ctx.fillStyle = cg;
            ctx.beginPath();
            ctx.ellipse(pFloor.sx, pFloor.sy, rx, ry, 0, Math.PI, Math.PI * 2);
            ctx.lineTo(pTop.sx + rx, pTop.sy);
            ctx.lineTo(pTop.sx - rx, pTop.sy);
            ctx.closePath();
            ctx.fill();
            ctx.restore();
          },
        });
      }

      // ---- 2. RISING LUMINOUS AURA MOTES (3-4 delicate sparks drifting upward around outer silhouette) ----
      const moteCount = (isF || hT > 0.15) ? 4 : 3;
      const moteR = 0.56 * sc;
      for (let m = 0; m < moteCount; m++) {
        const ph = (t * 0.46 + v.seed * 0.37 + m / moteCount) % 1.0;
        const sizeEnv = Math.sin(ph * Math.PI);
        if (sizeEnv < 0.16) continue;
        const ang = (v.ringPhase || 0) * 0.45 + m * ((Math.PI * 2) / moteCount) + Math.sin(ph * 4.5 + m) * 0.25;
        const my = yBase + (0.08 + ph * 0.86) * bodySc;
        const pm = this.project(v.x + Math.cos(ang) * moteR, my, v.z + Math.sin(ang) * moteR);
        const mr = Math.max(1.2, (c.is_subagent ? 2.0 : 2.6) * sizeEnv * (1 + 0.35 * hT) * visSc);
        list.push({
          depth: pm.depth - 0.04 - depthLift,
          draw: () => {
            ctx.save();
            ctx.globalAlpha = this.transparentBg ? 1.0 : intensity * sizeEnv * 0.92;
            ctx.fillStyle = m % 2 === 0 ? (this.isDark ? info.color : (info.lightColor || info.color)) : (this.isDark ? "#f8fafc" : "#0f172a");
            // Tiny crisp 4-point energy diamond
            ctx.beginPath();
            ctx.moveTo(pm.sx, pm.sy - mr * 1.35);
            ctx.lineTo(pm.sx + mr * 0.95, pm.sy);
            ctx.lineTo(pm.sx, pm.sy + mr * 1.35);
            ctx.lineTo(pm.sx - mr * 0.95, pm.sy);
            ctx.closePath();
            ctx.fill();
            ctx.restore();
          },
        });
      }

      // ---- 3. FRONT HYBRID 3D HOLOGRAM WORKSTATION (right in front of paws -> active workstation feel + 100% face clear!) ----
      // Skip duplicate personal front holo when actively standing right in front of a Rim Station (LOCAL AI / WEB monolith).
      if (this._getRimStationTarget && this._getRimStationTarget(c)) return;

      const cf = Math.cos(v.facing), sf = Math.sin(v.facing);
      const holoBob = Math.sin(t * 2.8 + v.seed) * 0.018;
      const toW = (lx, ly, lz) => this.project(
        v.x + (lx * cf + lz * sf) * bodySc,
        yBase + (ly + holoBob) * bodySc,
        v.z + (-lx * sf + lz * cf) * bodySc
      );
      const toWFixedY = (lx, ly, lz) => this.project(
        v.x + (lx * cf + lz * sf) * bodySc,
        yBase + ly * bodySc,
        v.z + (-lx * sf + lz * cf) * bodySc
      );

      const customHolo = R && (R.get("holoScreens", act) || (c.holo_screen ? R.get("holoScreens", c.holo_screen) : null));
      const is3DOrb = !customHolo && (act === "thinking" || act === "communicating");
      const is3DCube = !customHolo && act === "local_ai";
      const is3DPrism = !customHolo && act === "generating";

      if (is3DOrb || is3DCube || is3DPrism) {
        // Hybrid 3D Hologram Object hovering right at the chibi's paws (hzObj = 0.50, y = 0.43)
        // Below chin at all pitches (0.28..1.25) -> 100% unobstructed face + crisp separation above island label!
        const hzObj = 0.50;
        const yObj = 0.43;
        const objSc = (c.is_subagent ? 0.82 : 1.08) * (1 + 0.14 * hT) * visSc;
        const pCenter = toW(0, yObj, hzObj);
        const pEmit = toWFixedY(0, 0.03, hzObj);
        const objDepth = pCenter.depth - 0.018 - depthLift;

        // Helper: project a point in the holo-object's own local 3D coordinate frame
        const objPt = (ox, oy, oz) => toW(ox * objSc, yObj + oy * objSc, hzObj + oz * objSc);

        list.push({
          depth: objDepth,
          draw: () => {
            ctx.save();
            ctx.globalAlpha = this.transparentBg ? 1.0 : Math.min(1.0, intensity * 1.05);
            const pxR = Math.max(6.0, 0.185 * bodySc * objSc * pCenter.scale);

            // Subtle floor holo-emitter ring + upward beam into the floating 3D object
            const emitR = Math.max(4.0, 0.16 * bodySc * objSc * pEmit.scale);
            const blendTarget = this.isDark ? "#0f172a" : "#e2e8f0";
            ctx.strokeStyle = this.transparentBg
              ? mixHex(info.color, blendTarget, 0.32)
              : `rgba(${info.rgb},0.55)`;
            ctx.lineWidth = 1.05;
            ctx.beginPath();
            ctx.ellipse(pEmit.sx, pEmit.sy, emitR, emitR * sinP, 0, 0, Math.PI * 2);
            ctx.stroke();

            ctx.strokeStyle = this.transparentBg
              ? mixHex(info.color, blendTarget, 0.42)
              : `rgba(${info.rgb},0.34)`;
            ctx.lineWidth = 0.9;
            ctx.beginPath();
            ctx.moveTo(pEmit.sx - emitR * 0.55, pEmit.sy); ctx.lineTo(pCenter.sx - pxR * 0.55, pCenter.sy + pxR * 0.45);
            ctx.moveTo(pEmit.sx + emitR * 0.55, pEmit.sy); ctx.lineTo(pCenter.sx + pxR * 0.55, pCenter.sy + pxR * 0.45);
            ctx.stroke();

            if (is3DOrb) {
              // 1) THINKING / COMMUNICATING: 3D Rotating Hologram Neural Atom / Idea Orb!
              const rot = t * 1.55 + v.seed;
              const ringSpecs = [
                { rx: 0.21, tiltX: 0.52, tiltZ: 0.42, phase: rot, col: info.color },
                { rx: 0.21, tiltX: -0.56, tiltZ: -0.46, phase: -rot * 0.82 + 1.1, col: "#38bdf8" },
              ];
              const ringPts = ringSpecs.map((rs) => {
                const pts = [];
                const segs = 20;
                const cxT = Math.cos(rs.tiltX), sxT = Math.sin(rs.tiltX);
                const czT = Math.cos(rs.tiltZ), szT = Math.sin(rs.tiltZ);
                for (let i = 0; i <= segs; i++) {
                  const a = (i / segs) * Math.PI * 2 + rs.phase;
                  const x0 = Math.cos(a) * rs.rx, z0 = Math.sin(a) * rs.rx;
                  // Tilt around X then Z in true 3D!
                  const y1 = -z0 * sxT, z1 = z0 * cxT;
                  const x2 = x0 * czT - y1 * szT, y2 = x0 * szT + y1 * czT;
                  pts.push(objPt(x2, y2, z1));
                }
                return { rs, pts };
              });

              // Draw BACK halves of orbital rings behind the core orb
              for (const { rs, pts } of ringPts) {
                ctx.strokeStyle = this.transparentBg ? mixHex(rs.col, "#1e293b", 0.45) : `rgba(${info.rgb},0.48)`;
                ctx.lineWidth = Math.max(1.0, pxR * 0.11);
                for (let i = 0; i < pts.length - 1; i++) {
                  if ((pts[i].depth + pts[i + 1].depth) * 0.5 >= pCenter.depth) {
                    ctx.beginPath(); ctx.moveTo(pts[i].sx, pts[i].sy); ctx.lineTo(pts[i + 1].sx, pts[i + 1].sy); ctx.stroke();
                  }
                }
              }

              // Luminous neural orb core (crisp solid radial sphere -> zero chroma-key fringe!)
              const coreR = pxR * (0.64 + 0.06 * pulse);
              const og = ctx.createRadialGradient(pCenter.sx - coreR * 0.32, pCenter.sy - coreR * 0.32, coreR * 0.1, pCenter.sx, pCenter.sy, coreR);
              og.addColorStop(0, "#ffffff");
              og.addColorStop(0.35, mixHex(info.color, "#ffffff", 0.38));
              og.addColorStop(0.82, info.color);
              og.addColorStop(1, this.isDark ? "#3b0764" : "#6d28d9");
              ctx.fillStyle = og;
              ctx.strokeStyle = "#f5d0fe";
              ctx.lineWidth = 1.05;
              ctx.beginPath(); ctx.arc(pCenter.sx, pCenter.sy, coreR, 0, Math.PI * 2); ctx.fill(); ctx.stroke();

              // Draw FRONT halves of orbital rings + 3 glowing synapse spark nodes!
              for (const { rs, pts } of ringPts) {
                ctx.strokeStyle = rs.col;
                ctx.lineWidth = Math.max(1.2, pxR * 0.13);
                for (let i = 0; i < pts.length - 1; i++) {
                  if ((pts[i].depth + pts[i + 1].depth) * 0.5 < pCenter.depth) {
                    ctx.beginPath(); ctx.moveTo(pts[i].sx, pts[i].sy); ctx.lineTo(pts[i + 1].sx, pts[i + 1].sy); ctx.stroke();
                  }
                }
              }
              for (let k = 0; k < 3; k++) {
                const pickRing = ringPts[k % 2].pts;
                const idxN = Math.floor(((t * 6.0 + k * 7 + v.seed * 3) % (pickRing.length - 1)));
                const np = pickRing[idxN];
                const nr = Math.max(1.6, pxR * 0.18);
                ctx.fillStyle = k === 0 ? "#ffffff" : "#fde047";
                ctx.strokeStyle = info.color; ctx.lineWidth = 0.85;
                ctx.beginPath(); ctx.arc(np.sx, np.sy, nr, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
              }
            } else if (is3DCube) {
              // 2) LOCAL AI: 3D Rotating Wireframe Tensor Cube + Pulsing Green GPU Energy Core!
              const ry = t * 1.45 + v.seed, rx = 0.42 + Math.sin(t * 1.1) * 0.14;
              const cy = Math.cos(ry), sy = Math.sin(ry), cx = Math.cos(rx), sx = Math.sin(rx);
              const s = 0.155;
              const verts = [];
              for (const vx of [-s, s]) {
                for (const vy of [-s, s]) {
                  for (const vz of [-s, s]) {
                    const x1 = vx * cy + vz * sy;
                    const z1 = -vx * sy + vz * cy;
                    const y2 = vy * cx - z1 * sx;
                    const z2 = vy * sx + z1 * cx;
                    verts.push(objPt(x1, y2, z2));
                  }
                }
              }
              const edges = [
                [0, 1], [0, 2], [0, 4], [7, 6], [7, 5], [7, 3],
                [1, 3], [1, 5], [2, 3], [2, 6], [4, 5], [4, 6],
              ];
              // Back edges first
              ctx.lineCap = "round";
              for (const [a, b] of edges) {
                if ((verts[a].depth + verts[b].depth) * 0.5 >= pCenter.depth) {
                  ctx.strokeStyle = this.transparentBg ? "#15803d" : "rgba(74,222,128,0.52)";
                  ctx.lineWidth = Math.max(1.0, pxR * 0.11);
                  ctx.beginPath(); ctx.moveTo(verts[a].sx, verts[a].sy); ctx.lineTo(verts[b].sx, verts[b].sy); ctx.stroke();
                }
              }
              // Pulsing inner GPU core diamond (high contrast on Light Theme!)
              const cr = pxR * (0.48 + 0.09 * pulse);
              ctx.fillStyle = this.isDark ? "#4ade80" : "#15803d";
              ctx.strokeStyle = this.isDark ? "#ecfccb" : "#064e3b"; ctx.lineWidth = 1.05;
              ctx.beginPath();
              ctx.moveTo(pCenter.sx, pCenter.sy - cr);
              ctx.lineTo(pCenter.sx + cr * 0.85, pCenter.sy);
              ctx.lineTo(pCenter.sx, pCenter.sy + cr);
              ctx.lineTo(pCenter.sx - cr * 0.85, pCenter.sy);
              ctx.closePath(); ctx.fill(); ctx.stroke();
              // Front crisp glowing edges + vertex nodes
              for (const [a, b] of edges) {
                if ((verts[a].depth + verts[b].depth) * 0.5 < pCenter.depth) {
                  ctx.strokeStyle = this.isDark ? "#4ade80" : "#15803d";
                  ctx.lineWidth = Math.max(1.3, pxR * 0.14);
                  ctx.beginPath(); ctx.moveTo(verts[a].sx, verts[a].sy); ctx.lineTo(verts[b].sx, verts[b].sy); ctx.stroke();
                }
              }
              for (const vp of verts) {
                if (vp.depth < pCenter.depth + 0.05) {
                  ctx.fillStyle = this.isDark ? "#bbf7d0" : "#047857";
                  ctx.beginPath(); ctx.arc(vp.sx, vp.sy, Math.max(1.2, pxR * 0.11), 0, Math.PI * 2); ctx.fill();
                }
              }
            } else {
              // 3) GENERATING: 3D Rotating Faceted Creative Prism Crystal + Orbiting Pastel Color Sparks!
              const ry = t * 1.65 + v.seed;
              const cy = Math.cos(ry), sy = Math.sin(ry);
              const rEq = 0.165, hTip = 0.21;
              const pTop = objPt(0, hTip, 0);
              const pBot = objPt(0, -hTip * 0.92, 0);
              const eq = [];
              for (let k = 0; k < 4; k++) {
                const a = ry + (k * Math.PI) * 0.5;
                eq.push(objPt(Math.cos(a) * rEq, 0, Math.sin(a) * rEq));
              }
              // Backface-sorted triangular crystal facets (top 4 + bottom 4)
              const faceColsTop = ["#f472b6", "#c084fc", "#38bdf8", "#fb7185"];
              const faceColsBot = ["#be185d", "#7e22ce", "#0369a1", "#e11d48"];
              const facets = [];
              for (let k = 0; k < 4; k++) {
                const pA = eq[k], pB = eq[(k + 1) % 4];
                facets.push({ pts: [pTop, pA, pB], fill: faceColsTop[k], d: (pTop.depth + pA.depth + pB.depth) / 3 });
                facets.push({ pts: [pBot, pB, pA], fill: faceColsBot[k], d: (pBot.depth + pA.depth + pB.depth) / 3 });
              }
              facets.sort((a, b) => b.d - a.d);
              ctx.lineJoin = "round";
              // Draw front-most 4 facets (painter's order over crystal volume -> crisp solid faceted gem!)
              for (let i = 3; i < facets.length; i++) {
                const fc = facets[i];
                ctx.fillStyle = fc.fill;
                ctx.strokeStyle = "#fdf2f8";
                ctx.lineWidth = 1.05;
                ctx.beginPath();
                ctx.moveTo(fc.pts[0].sx, fc.pts[0].sy);
                ctx.lineTo(fc.pts[1].sx, fc.pts[1].sy);
                ctx.lineTo(fc.pts[2].sx, fc.pts[2].sy);
                ctx.closePath(); ctx.fill(); ctx.stroke();
              }
              // 3 orbiting vibrant pastel creative sparks around the crystal
              const spCols = ["#fde047", "#38bdf8", "#f472b6"];
              for (let k = 0; k < 3; k++) {
                const a = -ry * 1.15 + (k * Math.PI * 2) / 3;
                const sp = objPt(Math.cos(a) * 0.24, Math.sin(a * 2.0) * 0.08, Math.sin(a) * 0.24);
                const sr = Math.max(1.8, pxR * 0.22);
                ctx.fillStyle = spCols[k];
                ctx.beginPath();
                ctx.moveTo(sp.sx, sp.sy - sr * 1.3); ctx.lineTo(sp.sx + sr * 0.85, sp.sy);
                ctx.lineTo(sp.sx, sp.sy + sr * 1.3); ctx.lineTo(sp.sx - sr * 0.85, sp.sy);
                ctx.closePath(); ctx.fill();
              }
            }

            ctx.restore();
          },
        });
        return;
      }

      // ---- 3B. FRONT ERGONOMIC HOLOGRAM MONITOR (coding / terminal / planning / visual_qa / reading / waiting) ----
      // Positioned directly in front of the chibi's paws (hxC = 0, zBot = 0.49 -> zTop = 0.545, y = 0.23..0.59):
      // Tilts gently OUTWARD at top (~9° real desktop monitor angle facing THE CHIBI, never an outward presentation easel!)
      // while remaining translucent two-sided holo glass so glowing work content shines cleanly at both 0° and 180°!
      const hxC = 0.0;
      const zBot = 0.49;
      const zTop = 0.545;
      const halfW = (c.is_subagent ? 0.26 : 0.34) * (1 + 0.14 * hT) * visSc;
      const yMidH = 0.41;
      const halfH = 0.18 * visSc;
      const yBotH = yMidH - halfH, yTopH = yMidH + halfH;
      const pTL = toW(hxC - halfW, yTopH, zTop);
      const pTR = toW(hxC + halfW, yTopH, zTop);
      const pBR = toW(hxC + halfW, yBotH, zBot);
      const pBL = toW(hxC - halfW, yBotH, zBot);
      const pEmitL = toWFixedY(-halfW * 0.52, 0.03, zBot);
      const pEmitR = toWFixedY(halfW * 0.52, 0.03, zBot);
      const holoDepth = (pTL.depth + pTR.depth + pBR.depth + pBL.depth) * 0.25 - 0.015 - depthLift;

      // Bilinear 3D quad projection helper + exact signed 2D face orientation & perpendicular screen width!
      const ux = pTR.sx - pTL.sx, uy = pTR.sy - pTL.sy;
      const vx = pBL.sx - pTL.sx, vy = pBL.sy - pTL.sy;
      const cross = ux * vy - uy * vx; // < 0 = chibi's viewing side (180°), > 0 = reverse translucent holo side (0°)
      const isReverseHolo = cross > 0;
      const qPt = (u, vv) => {
        // Keep top-left UI dots & code lines cleanly oriented when viewed from over-the-shoulder (cross < 0)
        // and subtly see-through when viewed from the front (cross > 0)!
        const uu = isReverseHolo ? u : (1 - u);
        const tx = lerp(pTL.sx, pTR.sx, uu), ty = lerp(pTL.sy, pTR.sy, uu);
        const bx = lerp(pBL.sx, pBR.sx, uu), by = lerp(pBL.sy, pBR.sy, uu);
        return { x: lerp(tx, bx, vv), y: lerp(ty, by, vv) };
      };
      const hPx = Math.max(1, Math.hypot(vx, vy));
      const effW = Math.abs(cross) / hPx;

      list.push({
        depth: holoDepth,
        draw: () => {
          ctx.save();
          ctx.globalAlpha = this.transparentBg ? 1.0 : Math.min(1.0, intensity * 1.05);

          // Crisp twin holographic projector rays rising from ground aura emitter up to bottom corners of monitor
          const blendBg = this.isDark ? "#0f172a" : "#e2e8f0";
          const hiContrast = this.isDark ? "#ffffff" : "#0f172a";
          ctx.strokeStyle = this.transparentBg
            ? mixHex(info.color, blendBg, 0.35)
            : `rgba(${info.rgb},0.44)`;
          ctx.lineWidth = 0.95;
          ctx.beginPath();
          ctx.moveTo(pEmitL.sx, pEmitL.sy); ctx.lineTo(pBL.sx, pBL.sy);
          ctx.moveTo(pEmitR.sx, pEmitR.sy); ctx.lineTo(pBR.sx, pBR.sy);
          ctx.stroke();

          // Two-sided translucent holographic glass (Chroma-Key crisp `#0c192c` when transparentBg, cool tinted glass in Light Mode!)
          ctx.fillStyle = this.isDark
            ? (this.transparentBg ? "#0c192c" : (isReverseHolo ? "rgba(12,25,44,0.78)" : "rgba(12,25,44,0.90)"))
            : (this.transparentBg ? "#e2eef8" : (isReverseHolo ? "rgba(224,238,252,0.86)" : "rgba(224,238,252,0.95)"));
          ctx.strokeStyle = info.color;
          ctx.lineWidth = Math.max(1.15, 1.35 + 0.55 * hT);
          ctx.lineJoin = "round";
          ctx.beginPath();
          ctx.moveTo(pTL.sx, pTL.sy);
          ctx.lineTo(pTR.sx, pTR.sy);
          ctx.lineTo(pBR.sx, pBR.sy);
          ctx.lineTo(pBL.sx, pBL.sy);
          ctx.closePath();
          ctx.fill();
          ctx.stroke();

          // Edge-on (effW < 5px): crisp slim holographic bezel only — zero overflowing interior strokes!
          if (effW >= 5.0) {
            // Subtle top titlebar divider inside the hologram
            const hbL = qPt(0.06, 0.22), hbR = qPt(0.94, 0.22);
            ctx.strokeStyle = this.transparentBg ? mixHex(info.color, blendBg, 0.52) : `rgba(${info.rgb},0.38)`;
            ctx.lineWidth = 0.8;
            ctx.beginPath(); ctx.moveTo(hbL.x, hbL.y); ctx.lineTo(hbR.x, hbR.y); ctx.stroke();

            // 3 tiny status dots on top-left of holo titlebar
            const dotCols = ["#f87171", "#fbbf24", "#34d399"];
            const dotR = Math.max(0.9, Math.min(1.85, effW * 0.042));
            for (let d = 0; d < 3; d++) {
              const dp = qPt(0.14 + d * 0.11, 0.12);
              ctx.fillStyle = dotCols[d];
              ctx.beginPath(); ctx.arc(dp.x, dp.y, dotR, 0, Math.PI * 2); ctx.fill();
            }

            const lw = Math.max(1.35, Math.min(2.8, effW * 0.068));
            ctx.lineCap = "round";

            if (customHolo) {
              try { customHolo(ctx, { stage: this, crew: c, vis: v, info, qPt, effW, lw, t, pulse, P }); } catch (_) {}
            } else if (act === "coding" || act === "commanding") {
              // Animated live syntax-highlighted code lines + blinking caret!
              const lineCols = this.isDark
                ? [info.color, "#34d399", "#fbbf24", "#c084fc"]
                : [info.lightColor || "#0284c7", "#059669", "#b45309", "#7c3aed"];
              const typingRow = Math.floor(t * 2.4 + v.seed) % 4;
              const typingLen = 0.25 + 0.55 * ((t * 2.4 + v.seed) % 1);
              for (let r = 0; r < 4; r++) {
                const vyRow = 0.35 + r * 0.165;
                const indent = (r === 1 || r === 2) ? 0.20 : 0.10;
                const endU = r === typingRow ? Math.min(0.88, indent + typingLen * 0.72) : (0.52 + ((r * 19 + Math.floor(v.seed * 7)) % 32) * 0.01);
                const a = qPt(indent, vyRow), b = qPt(endU, vyRow);
                ctx.strokeStyle = lineCols[r % lineCols.length];
                ctx.lineWidth = lw;
                ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
                if (r === typingRow && Math.floor(t * 6) % 2 === 0) {
                  ctx.fillStyle = hiContrast;
                  ctx.beginPath(); ctx.arc(b.x, b.y, lw * 0.65, 0, Math.PI * 2); ctx.fill();
                }
              }
            } else if (act === "terminal") {
              // Animated amber CLI prompt `>_` + scrolling output bars!
              const rows = 4;
              const scrollIdx = Math.floor(t * 3.0 + v.seed);
              for (let r = 0; r < rows; r++) {
                const vyRow = 0.35 + r * 0.165;
                const a = qPt(0.11, vyRow), b = qPt(0.48 + ((scrollIdx + r * 3) % 4) * 0.10, vyRow);
                ctx.strokeStyle = this.isDark
                  ? (r === 0 ? "#fbbf24" : (r === rows - 1 ? "#34d399" : "#fcd34d"))
                  : (r === 0 ? "#b45309" : (r === rows - 1 ? "#047857" : "#d97706"));
                ctx.lineWidth = lw;
                ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
              }
            } else if (act === "generating") {
              // Live animated magenta/cyan art brushstroke wave + sparkle!
              ctx.strokeStyle = "#f472b6"; ctx.lineWidth = lw * 1.15;
              ctx.beginPath();
              for (let k = 0; k <= 8; k++) {
                const u = 0.12 + (k / 8) * 0.76;
                const vv = 0.58 + Math.sin(u * 9.0 + t * 4.2) * 0.18;
                const pt = qPt(u, vv);
                if (k === 0) ctx.moveTo(pt.x, pt.y); else ctx.lineTo(pt.x, pt.y);
              }
              ctx.stroke();
              const sp = qPt(0.50 + Math.cos(t * 2.8) * 0.22, 0.42 + Math.sin(t * 3.6) * 0.08);
              ctx.fillStyle = this.isDark ? "#fde047" : "#d97706";
              ctx.beginPath(); ctx.arc(sp.x, sp.y, lw * 0.9, 0, Math.PI * 2); ctx.fill();
            } else if (act === "visual_qa") {
              // Animated pink pixel-inspector crosshair reticle!
              const cxU = 0.50 + Math.sin(t * 2.1 + v.seed) * 0.18;
              const cyV = 0.58 + Math.cos(t * 1.7 + v.seed) * 0.14;
              const pL = qPt(cxU - 0.18, cyV), pR = qPt(cxU + 0.18, cyV);
              const pU = qPt(cxU, cyV - 0.16), pD = qPt(cxU, cyV + 0.16);
              ctx.strokeStyle = "#f472b6"; ctx.lineWidth = lw * 0.95;
              ctx.beginPath();
              ctx.moveTo(pL.x, pL.y); ctx.lineTo(pR.x, pR.y);
              ctx.moveTo(pU.x, pU.y); ctx.lineTo(pD.x, pD.y);
              ctx.stroke();
              const pc = qPt(cxU, cyV);
              ctx.strokeStyle = hiContrast; ctx.lineWidth = 1.0;
              ctx.beginPath(); ctx.arc(pc.x, pc.y, Math.max(2.0, effW * 0.12), 0, Math.PI * 2); ctx.stroke();
            } else if (act === "planning") {
              // Animated emerald checklist bars with ticking green dots!
              const doneCnt = 1 + (Math.floor(t * 1.4 + v.seed) % 3);
              for (let r = 0; r < 3; r++) {
                const vyRow = 0.39 + r * 0.21;
                const dp = qPt(0.16, vyRow);
                ctx.fillStyle = r < doneCnt ? (this.isDark ? "#34d399" : "#059669") : "#64748b";
                ctx.beginPath(); ctx.arc(dp.x, dp.y, lw * 0.72, 0, Math.PI * 2); ctx.fill();
                const a = qPt(0.28, vyRow), b = qPt(0.84, vyRow);
                ctx.strokeStyle = r < doneCnt ? (this.isDark ? "#a7f3d0" : "#047857") : "#64748b"; ctx.lineWidth = lw * 0.9;
                ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
              }
            } else if (act === "thinking" || act === "communicating") {
              // Glowing 3-node neural mind-map graph!
              const n0 = qPt(0.24, 0.44), n1 = qPt(0.76, 0.44), n2 = qPt(0.50, 0.78);
              ctx.strokeStyle = info.color; ctx.lineWidth = lw * 0.75;
              ctx.beginPath();
              ctx.moveTo(n0.x, n0.y); ctx.lineTo(n1.x, n1.y);
              ctx.lineTo(n2.x, n2.y); ctx.closePath(); ctx.stroke();
              const activeN = Math.floor(t * 3.0 + v.seed) % 3;
              [n0, n1, n2].forEach((np, ni) => {
                ctx.fillStyle = ni === activeN ? hiContrast : info.color;
                ctx.beginPath(); ctx.arc(np.x, np.y, lw * 0.95, 0, Math.PI * 2); ctx.fill();
              });
            } else if (act === "local_ai") {
              // Animated lime-green 4-bar GPU tensor wave equalizer!
              for (let k = 0; k < 4; k++) {
                const u = 0.20 + k * 0.20;
                const hFrac = 0.16 + 0.40 * (0.5 + 0.5 * Math.sin(t * 5.4 + k * 1.2 + v.seed));
                const a = qPt(u, 0.84), b = qPt(u, 0.84 - hFrac);
                ctx.strokeStyle = k % 2 === 0 ? (this.isDark ? "#4ade80" : "#15803d") : (this.isDark ? "#22d3ee" : "#0284c7");
                ctx.lineWidth = lw * 1.35;
                ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
              }
            } else if (act === "waiting") {
              // Golden pulsing alert / prompt bars!
              const a = qPt(0.22, 0.52), b = qPt(0.78, 0.52);
              const c1 = qPt(0.32, 0.72), c2 = qPt(0.68, 0.72);
              ctx.strokeStyle = pulse > 0.45 ? (this.isDark ? "#fde047" : "#b45309") : (this.isDark ? "#f59e0b" : "#d97706");
              ctx.lineWidth = lw * 1.15;
              ctx.beginPath();
              ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
              ctx.moveTo(c1.x, c1.y); ctx.lineTo(c2.x, c2.y);
              ctx.stroke();
            } else {
              // Reading / Web: crisp document/browser lines + live sweeping laser scan bar!
              for (let r = 0; r < 3; r++) {
                const vyRow = 0.38 + r * 0.19;
                const a = qPt(0.12, vyRow), b = qPt(r === 2 ? 0.62 : 0.84, vyRow);
                ctx.strokeStyle = this.transparentBg ? mixHex(info.color, this.isDark ? "#cbd5e1" : "#0f172a", 0.35) : (this.isDark ? info.color : (info.lightColor || info.color));
                ctx.lineWidth = lw * 0.88;
                ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
              }
              const scanV = 0.30 + ((t * 0.75 + v.seed) % 1) * 0.58;
              const sL = qPt(0.08, scanV), sR = qPt(0.92, scanV);
              ctx.strokeStyle = hiContrast; ctx.lineWidth = 1.05;
              ctx.beginPath(); ctx.moveTo(sL.x, sL.y); ctx.lineTo(sR.x, sR.y); ctx.stroke();
            }
          }

          ctx.restore();
        },
      });
    },
  };

  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
  global.IdleCrewsStageModules.holoFx = HoloFxModule;
})(window);
