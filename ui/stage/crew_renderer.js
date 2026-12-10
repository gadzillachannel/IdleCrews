/**
 * IdleCrews Modular 3D Character Renderer
 *
 * Splits character construction into 7 focused, single-purpose slot builders:
 *   1. _resolveCrewColors   (garment palette + custom outfit color overrides)
 *   2. _buildCrewLegs       (2-segment thighs + booties)
 *   3. _buildCrewTorso      (3D mochi torso + wrapped outfits + IdleCrewsRegistry.outfits)
 *   4. _buildCrewBackSlot   (backpacks/thrusters/capes/tails + IdleCrewsRegistry.backItems)
 *   5. _buildCrewArms       (pose-stable 2-segment arms + atomic forearm/paw)
 *   6. _buildCrewHandProp   (context tools + IdleCrewsRegistry.handProps)
 *   7. _buildCrewHeadAccessories & _buildCrewHeadAndFace (+ IdleCrewsRegistry.headItems)
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  const R = global.IdleCrewsRegistry;
  const {
    PALETTES,
    safeModIdx, getActInfo, clamp, lerp, easeOut, mixHex,
    mochiHeadPath, drawTaperedCapsule, drawRoundTip,
  } = P;

  const CrewRendererModule = {
    _resolveCrewColors(style, pal, ci) {
      const { archetype, outfit } = style;
      const isExplorer = archetype === "explorer";
      const isCritter = archetype === "critter";
      const isAstro = archetype === "astro";
      const isWhiteSuit = (outfit === "explorer_suit" || outfit === "astro_core");
      const isKnit = (outfit === "knit_sweater");
      const isOveralls = (outfit === "overalls");
      const knitBody = (ci % 2 === 0) ? "#fef3c7" : "#fce7f3";
      const knitHi   = "#ffffff";
      const knitRim  = (ci % 2 === 0) ? "#b45309" : "#9d174d";

      const colors = {
        torsoBody:    isWhiteSuit ? "#f1f5f9" : (isKnit ? knitBody : pal.body),
        torsoHi:      isWhiteSuit ? "#ffffff" : (isKnit ? knitHi   : pal.hi),
        torsoRim:     isWhiteSuit ? "#64748b" : (isKnit ? knitRim  : pal.rim),
        upperArmBody: isWhiteSuit ? "#f1f5f9" : (isKnit ? knitBody : pal.body),
        upperArmHi:   isWhiteSuit ? "#ffffff" : (isKnit ? knitHi   : pal.hi),
        upperArmRim:  isWhiteSuit ? "#64748b" : (isKnit ? knitRim  : pal.rim),
        pawFill:      isExplorer ? pal.body : (isCritter ? mixHex(pal.hi, "#fff7ed", 0.56) : (isAstro ? "#e2e8f0" : pal.body)),
        pawHi:        isExplorer ? pal.hi   : (isCritter ? "#ffffff" : (isAstro ? "#ffffff" : pal.hi)),
        pawRim:       isExplorer ? pal.rim  : (isCritter ? pal.rim   : (isAstro ? "#475569" : pal.rim)),
        thighBody:    isOveralls ? "#3b82f6" : (isExplorer ? "#f1f5f9" : pal.body),
        thighHi:      isOveralls ? "#93c5fd" : (isExplorer ? "#ffffff" : pal.hi),
        thighRim:     isOveralls ? "#1e3a8a" : (isExplorer ? "#64748b" : pal.rim),
        bootFill:     isExplorer ? pal.rim  : (isCritter ? mixHex(pal.hi, "#fff7ed", 0.50) : pal.body),
        bootHi:       isExplorer ? pal.body : (isCritter ? "#ffffff" : pal.hi),
        bootRim:      isExplorer ? "#0f172a": pal.rim,
        limbCuff:     isExplorer ? pal.accent : (isAstro ? "#38bdf8" : (isKnit ? pal.body : null)),
      };

      const customOutfit = R && R.get("outfits", outfit);
      if (customOutfit && typeof customOutfit.colors === "function") {
        try {
          const ov = customOutfit.colors(pal, style, ci, P);
          if (ov && typeof ov === "object") Object.assign(colors, ov);
        } catch (_) {}
      }
      return colors;
    },

    _buildCrewLegs(rc, list) {
      const ctx = this.ctx;
      const { sc, sitT, t, depthLift, isExplorer, isAstro, toW, bellyDepthAt } = rc;
      const { lLeg, rLeg, lLift, rLift, idleMood } = rc.pose;
      const { thighBody, thighHi, thighRim, bootFill, bootHi, bootRim, limbCuff } = rc.colors;
      // ---- 1. TRUE 2-SEGMENT ARTICULATED 3D LEGS (Matched-Y relative depth -> ZERO hip-over-belly & ZERO 5Hz knee flips!) ----
      const canKick = sitT > 0.3 && idleMood !== "snooze";
      const lKick = canKick ? Math.max(0, Math.sin(t * 2.6)) * 0.055 * sitT : 0;
      const rKick = canKick ? Math.max(0, Math.sin(t * 2.6 + Math.PI)) * 0.055 * sitT : 0;
      const hipY = lerp(0.28, 0.265, sitT);
      const lKneeY = lerp(0.175 + lLift * 0.65, 0.225 + lKick * 0.35, sitT);
      const lFootY = lerp(0.068 + lLift, 0.132 + lKick, sitT);
      const rKneeY = lerp(0.175 + rLift * 0.65, 0.225 + rKick * 0.35, sitT);
      const rFootY = lerp(0.068 + rLift, 0.132 + rKick, sitT);
      // Compact natural seated leg geometry (no +82% hyper-extension; knees & booties drape naturally over sofa cushion edge!)
      const legs = [
        {
          hipY, kneeY: lKneeY, footY: lFootY,
          hip:  toW(-0.118, hipY, lerp(0.0, 0.04, sitT)),
          knee: toW(lerp(-0.128, -0.135, sitT), lKneeY, lerp(lLeg * 0.55 + 0.02, 0.175, sitT)),
          foot: toW(lerp(-0.132, -0.145, sitT), lFootY, lerp(lLeg, 0.275, sitT)),
        },
        {
          hipY, kneeY: rKneeY, footY: rFootY,
          hip:  toW(0.118, hipY, lerp(0.0, 0.04, sitT)),
          knee: toW(lerp(0.128, 0.135, sitT), rKneeY, lerp(rLeg * 0.55 + 0.02, 0.175, sitT)),
          foot: toW(lerp(0.132, 0.145, sitT), rFootY, lerp(rLeg, 0.275, sitT)),
        },
      ];
      // Standing/walking legs tuck cleanly beneath the lower belly hem across ALL pitches (0.28..1.25) & 360° yaws;
      // sitting shins project smoothly in front of the sofa cushion!
      const thighRecess = lerp(0.155, 0.082, sitT) * sc;
      const shinRecess  = lerp(0.152, 0.036, sitT) * sc;
      for (const lg of legs) {
        const pHip = this.project(...lg.hip), pKnee = this.project(...lg.knee), pFoot = this.project(...lg.foot);
        const dHipR  = bellyDepthAt(pHip, lg.hipY);
        const dKneeR = bellyDepthAt(pKnee, lg.kneeY);
        const dFootR = bellyDepthAt(pFoot, lg.footY);
        const rThigh = Math.max(2.0, 0.070 * sc * ((pHip.scale + pKnee.scale) * 0.5));
        const rKnee  = Math.max(1.8, 0.062 * sc * pKnee.scale);
        const rFoot  = Math.max(2.2, 0.076 * sc * pFoot.scale);
        const ankleAng = Math.atan2(pKnee.sy - pFoot.sy, pKnee.sx - pFoot.sx);
        const shinR0 = rKnee * 0.94, shinR1 = rFoot * 0.88;
        const ankleDist = Math.hypot(pKnee.sx - pFoot.sx, pKnee.sy - pFoot.sy);
        const shinForeshort = ankleDist <= Math.abs(shinR1 - shinR0) + 0.6;
        const bootPerpR = Math.hypot(Math.sin(ankleAng) * rFoot * 1.04, Math.cos(ankleAng) * rFoot * 0.82);
        const shinOpenHalf = shinForeshort ? null : Math.asin(clamp(shinR1 / Math.max(0.1, bootPerpR), 0.45, 0.96));
        // Segment 1: Thigh (openStart blends hip cleanly beneath belly hem!)
        list.push({
          depth: (dHipR + dKneeR) * 0.5 + thighRecess - depthLift,
          draw: () => drawTaperedCapsule(ctx, pHip, pKnee, rThigh, rKnee, thighBody, thighHi, thighRim, null, { openStart: true }),
        });
        // Segment 2: Shin + Plump Bootie/Paw (consistent matched-Y order vs thigh & torso; clears sofa cushion lip cleanly!)
        list.push({
          depth: (dKneeR + dFootR) * 0.5 + shinRecess - 0.003 - depthLift,
          draw: () => {
            drawTaperedCapsule(ctx, pKnee, pFoot, shinR0, shinR1, bootFill, bootHi, bootRim, limbCuff, { openEnd: !shinForeshort });
            drawRoundTip(ctx, pFoot, rFoot * 1.04, rFoot * 0.82, 0, bootFill, bootHi, bootRim, isExplorer ? "#e2e8f0" : (isAstro ? "#bae6fd" : null), shinForeshort ? null : { openArcFrom: ankleAng, openHalf: shinOpenHalf });
          },
        });
      }

    },

    _buildCrewTorso(rc, list) {
      const ctx = this.ctx;
      const {
        c, v, style, pal, ci, info, isReady, sc, depthLift,
        isClassic, rel, sr, cr, spE, sqX, sqY, torsoX, torsoZ, projL, t, bellyP, bellyDepthAt,
      } = rc;
      const { outfit } = style;
      const { torsoBody, torsoHi, torsoRim } = rc.colors;
      // ---- 2. PLUMP CHIBI TORSO + TRUE 3D WRAPPING OUTFIT SLOT (ZERO-POP!) ----

      list.push({
        depth: bellyP.depth + 0.004 - depthLift,
        draw: () => {
          const rx = Math.max(5.8, (isClassic ? 0.242 : 0.228) * sc * bellyP.scale * sqX);
          const ry = Math.max(5.6, (isClassic ? 0.232 : 0.222) * sc * bellyP.scale * sqY);
          const torsoSoft = isClassic ? 0.0 : 0.08;
          ctx.save();
          const bg = ctx.createRadialGradient(
            bellyP.sx - rx * 0.34, bellyP.sy - ry * 0.36, rx * 0.12,
            bellyP.sx, bellyP.sy, rx * 1.14
          );
          bg.addColorStop(0, "#ffffff");
          bg.addColorStop(0.24, torsoHi);
          bg.addColorStop(0.76, torsoBody);
          bg.addColorStop(1, torsoRim);
          ctx.fillStyle = bg;
          mochiHeadPath(ctx, bellyP.sx, bellyP.sy, rx, ry, torsoSoft);
          ctx.fill();

          // Clip all torso outfit markings cleanly inside the torso mochi contour (0 pop, 0 overhang!)
          ctx.save();
          mochiHeadPath(ctx, bellyP.sx, bellyP.sy, rx, ry, torsoSoft);
          ctx.clip();

          // Helper: project a point on the curved torso front/back cylinder (az=0 is chest center)
          const tSph = (az, elY) => {
            const a = rel + az;
            return { sx: bellyP.sx + Math.sin(a) * rx * 0.98, sy: bellyP.sy + elY * ry, cz: Math.cos(a) };
          };

          const customOutfit = R && R.get("outfits", outfit);
          if (customOutfit && typeof customOutfit.drawTorso === "function") {
            try {
              customOutfit.drawTorso(ctx, {
                stage: this, crew: c, vis: v, style, pal, info, isReady,
                bellyP, rx, ry, rel, sr, cr, spE, tSph, P,
              });
            } catch (_) {}
          } else if (outfit === "explorer_suit") {
            // Cozy colored crew collar (360° wrap) + smoothly wrapping glowing live chest badge!
            ctx.fillStyle = pal.body; ctx.strokeStyle = pal.rim; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(bellyP.sx, bellyP.sy - ry * 0.72, rx * 0.94, ry * 0.30, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            if (cr > 0.04) {
              const bx = bellyP.sx + sr * rx * 0.88, by = bellyP.sy + ry * (0.06 + spE * 0.14);
              const crR = Math.max(2.4, rx * 0.26);
              const crX = Math.max(0.6, crR * cr);
              ctx.fillStyle = "#0f172a"; ctx.strokeStyle = pal.rim; ctx.lineWidth = 1.0;
              ctx.beginPath(); ctx.ellipse(bx, by, crX, crR * 0.84, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
              ctx.fillStyle = isReady ? "#34d399" : info.color;
              ctx.beginPath(); ctx.ellipse(bx, by, crX * 0.56, crR * 0.48, 0, 0, Math.PI * 2); ctx.fill();
            }
          } else if (outfit === "plush_tummy") {
            // Soft cream belly patch wraps smoothly around side profile up to ~118° before vanishing past clip!
            if (cr > -0.46) {
              const tx = bellyP.sx + sr * rx * 0.76, ty = bellyP.sy + ry * (0.12 + spE * 0.12);
              const tRx = rx * 0.66 * clamp(0.42 + 0.58 * cr, 0.14, 1.0);
              ctx.fillStyle = "#fff7ed";
              ctx.beginPath(); ctx.ellipse(tx, ty, tRx, ry * 0.60, 0, 0, Math.PI * 2); ctx.fill();
            }
          } else if (outfit === "astro_core") {
            // Curved space-suit chest core panel wraps cleanly to torso silhouette!
            if (cr > 0.04) {
              const bx = bellyP.sx + sr * rx * 0.86, by = bellyP.sy + ry * (0.02 + spE * 0.14);
              const pw = Math.max(1.2, rx * 0.96 * cr), ph = ry * 0.56;
              ctx.fillStyle = "#0f172a"; ctx.strokeStyle = pal.accent; ctx.lineWidth = 1.05;
              ctx.beginPath(); ctx.roundRect(bx - pw * 0.5, by - ph * 0.5, pw, ph, Math.min(pw * 0.48, ph * 0.45)); ctx.fill(); ctx.stroke();
              if (pw > 3.2) {
                ctx.fillStyle = isReady ? "#34d399" : info.color;
                ctx.beginPath(); ctx.roundRect(bx - pw * 0.30, by - ph * 0.12, pw * 0.60, ph * 0.24, 2.5); ctx.fill();
              }
            }
          } else if (outfit === "knit_sweater") {
            // Cozy neck scarf wrap (360° safe inside clip!) + subtle knitted hem band
            const scCol = (ci % 2 === 0) ? "#fb7185" : "#38bdf8";
            const scRim = (ci % 2 === 0) ? "#9f1239" : "#0369a1";
            ctx.fillStyle = scCol; ctx.strokeStyle = scRim; ctx.lineWidth = 1.0;
            ctx.beginPath(); ctx.roundRect(bellyP.sx - rx * 1.06, bellyP.sy - ry * 0.84, rx * 2.12, ry * 0.42, 5); ctx.fill(); ctx.stroke();
          } else if (outfit === "overalls") {
            // 360° denim lower overalls + per-strap curved front bib & brass buttons + back straps when viewed from behind!
            ctx.fillStyle = "#2563eb"; ctx.strokeStyle = "#1e3a8a"; ctx.lineWidth = 1.0;
            ctx.beginPath(); ctx.ellipse(bellyP.sx, bellyP.sy + ry * 0.46, rx * 1.12, ry * 0.64, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Back X-straps seamlessly visible on back hemisphere!
            if (cr < -0.04) {
              const bL = tSph(Math.PI - 0.38, -0.78), bR = tSph(Math.PI + 0.38, -0.78);
              const bBL = tSph(Math.PI - 0.24, 0.08), bBR = tSph(Math.PI + 0.24, 0.08);
              ctx.strokeStyle = "#1d4ed8"; ctx.lineWidth = Math.max(1.7, rx * 0.14); ctx.lineCap = "round";
              if (bL.cz > 0.04) { ctx.beginPath(); ctx.moveTo(bL.sx, bL.sy); ctx.lineTo(bBR.sx, bBR.sy); ctx.stroke(); }
              if (bR.cz > 0.04) { ctx.beginPath(); ctx.moveTo(bR.sx, bR.sy); ctx.lineTo(bBL.sx, bBL.sy); ctx.stroke(); }
            }
            // Front bib wraps smoothly across front & side profile!
            if (cr > -0.30) {
              const bx = bellyP.sx + sr * rx * 0.84;
              const bw = Math.max(1.2, rx * 0.88 * clamp(0.32 + 0.68 * cr, 0.08, 1.0));
              ctx.fillStyle = "#3b82f6"; ctx.strokeStyle = "#1e3a8a"; ctx.lineWidth = 1.0;
              ctx.beginPath(); ctx.roundRect(bx - bw * 0.5, bellyP.sy - ry * 0.24, bw, ry * 0.68, Math.min(3, bw * 0.3)); ctx.fill(); ctx.stroke();
            }
            // Independent left/right shoulder straps + tiny brass buttons (each wraps smoothly past side rim!)
            for (const s of [-1, 1]) {
              const spTop = tSph(s * 0.38, -0.82);
              const spBot = tSph(s * 0.34, -0.18);
              if (spBot.cz > 0.04) {
                ctx.strokeStyle = "#1d4ed8";
                ctx.lineWidth = Math.max(1.4, rx * 0.14 * clamp(0.45 + 0.55 * spBot.cz, 0.45, 1));
                ctx.lineCap = "round";
                ctx.beginPath(); ctx.moveTo(spBot.sx, spBot.sy); ctx.lineTo(spTop.sx, spTop.sy); ctx.stroke();
                ctx.fillStyle = "#fde047";
                const bR = Math.max(1.0, rx * 0.085);
                ctx.beginPath(); ctx.ellipse(spBot.sx, spBot.sy + ry * 0.04, Math.max(0.5, bR * spBot.cz), bR, 0, 0, Math.PI * 2); ctx.fill();
              }
            }
          }
          ctx.restore();

          // Crisp outer silhouette stroke on top of clipped markings (100% Chroma-Key clean!)
          ctx.strokeStyle = torsoRim;
          ctx.lineWidth = Math.max(1.1, rx * 0.11);
          mochiHeadPath(ctx, bellyP.sx, bellyP.sy, rx, ry, torsoSoft);
          ctx.stroke();
          ctx.restore();
        },
      });

      // True 3D scarf tail for knit_sweater anchored cleanly to collar
      if (outfit === "knit_sweater") {
        const scCol = (ci % 2 === 0) ? "#fb7185" : "#38bdf8";
        const scRim = (ci % 2 === 0) ? "#9f1239" : "#0369a1";
        const sway3 = Math.sin(t * 4.2) * 0.030;
        const sTop = projL(torsoX + 0.06, 0.53, torsoZ + 0.19);
        const sBot = projL(torsoX + 0.12 + sway3, 0.36, torsoZ + 0.24);
        const sw = Math.max(3.0, 0.062 * sc * sTop.scale);
        list.push({
          depth: (bellyDepthAt(sTop, 0.53) + bellyDepthAt(sBot, 0.36)) * 0.5 - 0.008 - depthLift,
          draw: () => {
            ctx.save();
            ctx.fillStyle = scCol; ctx.strokeStyle = scRim; ctx.lineWidth = 1.0; ctx.lineJoin = "round";
            ctx.beginPath();
            ctx.moveTo(sTop.sx - sw * 0.7, sTop.sy);
            ctx.lineTo(sTop.sx + sw * 0.7, sTop.sy);
            ctx.lineTo(sBot.sx + sw * 0.92, sBot.sy);
            ctx.lineTo(sBot.sx - sw * 0.72, sBot.sy + sw * 0.24);
            ctx.closePath();
            ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      }
      return bellyP;
    },

    _buildCrewBackSlot(rc, list, bellyP) {
      const ctx = this.ctx;
      const {
        v, style, pal, info, isReady, sc, sitT, depthLift,
        sr, cr, torsoX, torsoZ, projL, t, bellyDepthAt,
      } = rc;
      const { backItem } = style;
      // ---- 3. SIGNATURE 3D BACK SLOT (Smoothly stows bulky packs/capes/tails as crew settles into plush sofa!) ----
      const backScale = clamp(1 - sitT / 0.38, 0, 1);
      if (backScale <= 0.02) return;
      const customBack = R && R.get("backItems", backItem);
      if (customBack) {
        try { customBack(rc, list, P); } catch (_) {}
      } else if (backItem === "backpack") {
        const pk = projL(torsoX, 0.45, torsoZ - 0.22);
        list.push({
          depth: bellyDepthAt(pk, 0.45) - depthLift,
          draw: () => {
            const baseW = Math.max(2.4, 0.172 * sc * backScale * pk.scale);
            const pw = baseW * lerp(0.76, 1.0, Math.abs(cr)), ph = baseW * 1.12;
            const backFace = clamp(-cr, 0, 1);
            ctx.save();
            const pg = ctx.createRadialGradient(pk.sx - pw * 0.28, pk.sy - ph * 0.30, pw * 0.1, pk.sx, pk.sy, baseW * 1.2);
            pg.addColorStop(0, "#ffffff"); pg.addColorStop(0.28, pal.hi); pg.addColorStop(0.78, pal.body); pg.addColorStop(1, pal.rim);
            ctx.fillStyle = pg; ctx.strokeStyle = pal.rim; ctx.lineWidth = 1.15;
            ctx.beginPath(); ctx.roundRect(pk.sx - pw * 0.62, pk.sy - ph * 0.56, pw * 1.24, ph * 1.12, pw * 0.38); ctx.fill(); ctx.stroke();
            if (backFace > 0.08) {
              const bx = pk.sx - sr * pw * 0.32;
              ctx.strokeStyle = "rgba(255,255,255,0.55)"; ctx.lineWidth = 1.0;
              ctx.beginPath(); ctx.moveTo(bx - pw * 0.42 * backFace, pk.sy - ph * 0.10); ctx.lineTo(bx + pw * 0.42 * backFace, pk.sy - ph * 0.10); ctx.stroke();
              ctx.fillStyle = "#0f172a";
              ctx.beginPath(); ctx.ellipse(bx, pk.sy + ph * 0.18, Math.max(0.8, baseW * 0.22 * backFace), baseW * 0.22, 0, 0, Math.PI * 2); ctx.fill();
              ctx.fillStyle = isReady ? "#34d399" : info.color;
              ctx.beginPath(); ctx.ellipse(bx, pk.sy + ph * 0.18, Math.max(0.5, baseW * 0.13 * backFace), baseW * 0.13, 0, 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          },
        });
      } else if (backItem === "thruster") {
        const pk = projL(torsoX, 0.45, torsoZ - 0.21);
        list.push({
          depth: bellyDepthAt(pk, 0.45) - depthLift,
          draw: () => {
            const baseW = Math.max(2.4, 0.168 * sc * backScale * pk.scale);
            const pw = baseW * lerp(0.74, 1.0, Math.abs(cr)), ph = baseW * 1.04;
            const backFace = clamp(-cr, 0, 1);
            ctx.save();
            ctx.fillStyle = "#1e293b"; ctx.strokeStyle = pal.accent; ctx.lineWidth = 1.15;
            ctx.beginPath(); ctx.roundRect(pk.sx - pw * 0.65, pk.sy - ph * 0.50, pw * 1.30, ph * 1.00, pw * 0.34); ctx.fill(); ctx.stroke();
            if (backFace > 0.08) {
              const bx = pk.sx - sr * pw * 0.30;
              const bw = baseW * 0.76 * backFace;
              ctx.fillStyle = isReady ? "#34d399" : info.color;
              ctx.beginPath(); ctx.roundRect(bx - bw * 0.5, pk.sy - ph * 0.22, bw, ph * 0.18, 2); ctx.fill();
              for (const s of [-1, 1]) {
                ctx.fillStyle = "#bae6fd";
                ctx.beginPath(); ctx.ellipse(bx + s * baseW * 0.28 * backFace, pk.sy + ph * 0.22, Math.max(0.6, baseW * 0.16 * backFace), baseW * 0.16, 0, 0, Math.PI * 2); ctx.fill();
              }
            }
            ctx.restore();
          },
        });
      } else if (backItem === "cape") {
        const flut = Math.sin(t * (v.moving ? 12 : 3.4)) * (v.moving ? 0.08 : 0.03);
        const cTopL = projL(torsoX - 0.14 * backScale, 0.55, torsoZ - 0.16);
        const cTopR = projL(torsoX + 0.14 * backScale, 0.55, torsoZ - 0.16);
        const cBotR = projL(torsoX + 0.20 * backScale, lerp(0.54, 0.26, backScale), torsoZ - lerp(0.16, 0.28 + flut, backScale));
        const cBotL = projL(torsoX - 0.20 * backScale, lerp(0.54, 0.26, backScale), torsoZ - lerp(0.16, 0.28 - flut, backScale));
        const dTop = (bellyDepthAt(cTopL, 0.55) + bellyDepthAt(cTopR, 0.55)) * 0.5;
        const dBot = (bellyDepthAt(cBotL, lerp(0.54, 0.26, backScale)) + bellyDepthAt(cBotR, lerp(0.54, 0.26, backScale))) * 0.5;
        list.push({
          depth: (dTop + dBot) * 0.5 - depthLift,
          draw: () => {
            ctx.save();
            ctx.fillStyle = pal.body; ctx.strokeStyle = pal.rim; ctx.lineWidth = 1.15; ctx.lineJoin = "round";
            ctx.beginPath();
            ctx.moveTo(cTopL.sx, cTopL.sy);
            ctx.lineTo(cTopR.sx, cTopR.sy);
            ctx.lineTo(cBotR.sx, cBotR.sy);
            ctx.quadraticCurveTo((cBotL.sx + cBotR.sx) * 0.5, Math.max(cBotL.sy, cBotR.sy) + 3 * backScale, cBotL.sx, cBotL.sy);
            ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      } else if (backItem === "tail_cat") {
        const tailWag = Math.sin(t * 5.0) * 0.055 * backScale;
        const t0 = projL(torsoX, 0.33, torsoZ - 0.18);
        const t1 = projL(torsoX + tailWag, lerp(0.33, 0.42, backScale), torsoZ - lerp(0.18, 0.32, backScale));
        const t2 = projL(torsoX + tailWag * 1.8 + 0.04 * backScale, lerp(0.33, 0.53, backScale), torsoZ - lerp(0.18, 0.35, backScale));
        const dSeg0 = (bellyDepthAt(t0, 0.33) + bellyDepthAt(t1, lerp(0.33, 0.42, backScale))) * 0.5;
        const dSeg1 = (bellyDepthAt(t1, lerp(0.33, 0.42, backScale)) + bellyDepthAt(t2, lerp(0.33, 0.53, backScale))) * 0.5;
        list.push({
          depth: (dSeg0 + dSeg1) * 0.5 - depthLift,
          draw: () => {
            const r = Math.max(1.5, 0.046 * sc * backScale * t1.scale);
            // Draw deeper tail segment first so tip and base never invert when rotating 360°!
            if (dSeg1 > dSeg0) {
              drawTaperedCapsule(ctx, t1, t2, r, r * 1.15, "#fff7ed", "#ffffff", pal.rim);
              drawTaperedCapsule(ctx, t0, t1, r * 0.9, r, pal.body, pal.hi, pal.rim, null, { openStart: true, openEnd: true });
            } else {
              drawTaperedCapsule(ctx, t0, t1, r * 0.9, r, pal.body, pal.hi, pal.rim, null, { openStart: true, openEnd: true });
              drawTaperedCapsule(ctx, t1, t2, r, r * 1.15, "#fff7ed", "#ffffff", pal.rim);
            }
          },
        });
      } else if (backItem === "tail_pom") {
        const tailWag = Math.sin(t * 4.6) * 0.028 * backScale;
        const tp = projL(torsoX + tailWag, 0.34, torsoZ - 0.23);
        list.push({
          depth: bellyDepthAt(tp, 0.34) - depthLift,
          draw: () => {
            const r = Math.max(1.8, 0.102 * sc * backScale * tp.scale);
            drawRoundTip(ctx, tp, r, r * 0.95, 0, "#fff7ed", "#ffffff", pal.rim);
          },
        });
      }
    },

    _buildCrewArms(rc, list) {
      const ctx = this.ctx;
      const { sc, depthLift, torsoX, torsoZ, toW, bellyP, hp, bellyDepthAt, headDepthAt } = rc;
      const { lEl, lHa, rEl, rHa, lElD, lHaD, rElD, rHaD } = rc.pose;
      const { upperArmBody, upperArmHi, upperArmRim, pawFill, pawHi, pawRim, limbCuff } = rc.colors;
      // ---- 4. TRUE 2-SEGMENT ARTICULATED 3D ARMS (Matched-Y Torso+Head Depth + Seamless Wrist/Shoulder -> ZERO Pop-Outs!) ----
      const arms = [
        {
          key: "left",
          bElY: lEl[1], bHaY: lHa[1],
          sh: toW(torsoX - 0.205, 0.50, torsoZ),
          el: toW(torsoX + lEl[0] + lElD[0], lEl[1] + lElD[1], torsoZ + lEl[2] + lElD[2]),
          ha: toW(torsoX + lHa[0] + lHaD[0], lHa[1] + lHaD[1], torsoZ + lHa[2] + lHaD[2]),
          bEl: toW(torsoX + lEl[0], lEl[1], torsoZ + lEl[2]),
          bHa: toW(torsoX + lHa[0], lHa[1], torsoZ + lHa[2]),
        },
        {
          key: "right",
          bElY: rEl[1], bHaY: rHa[1],
          sh: toW(torsoX + 0.205, 0.50, torsoZ),
          el: toW(torsoX + rEl[0] + rElD[0], rEl[1] + rElD[1], torsoZ + rEl[2] + rElD[2]),
          ha: toW(torsoX + rHa[0] + rHaD[0], rHa[1] + rHaD[1], torsoZ + rHa[2] + rHaD[2]),
          bEl: toW(torsoX + rEl[0], rEl[1], torsoZ + rEl[2]),
          bHa: toW(torsoX + rHa[0], rHa[1], torsoZ + rHa[2]),
        },
      ];
      rc.armDepths = { left: bellyP.depth, right: bellyP.depth };
      for (const arm of arms) {
        const pSh = this.project(...arm.sh), pEl = this.project(...arm.el), pHa = this.project(...arm.ha);
        const dEl = this.project(...arm.bEl), dHa = this.project(...arm.bHa);
        const dShR = bellyDepthAt(pSh, 0.50);
        const dElR = bellyDepthAt(dEl, arm.bElY);
        const dHaR = bellyDepthAt(dHa, arm.bHaY);

        // Matched-Y torso depth (seated extra recess prevents upper arm popping ahead of plush torso on front view,
        // while keeping relaxed standing shoulders at 0° cleanly tucked behind chest rim even at low pitch p=0.28!)
        const upBias = lerp(0.020, 0.032, rc.sitT || 0);
        const dUp = (dShR + dElR) * 0.5 + upBias;
        const dFoTorso = (dElR + dHaR) * 0.5 + 0.016;

        // Pitch-invariant hand-to-head depth blend when paw rises toward chin/head (thinking/sip/snack/toast/wave/stretch/local_ai):
        // clears chin/cheek on front & near-side views across ALL pitches (0.28..1.25) while staying behind BOTH head AND torso on back views!
        const headBlend = clamp((arm.bHaY - 0.52) / 0.06, 0, 1);
        const dFoHead = headDepthAt(dHa, arm.bHaY);
        const rampSpan = Math.max(0.008, 0.032 * sc * Math.cos(this.camPitch));
        const inFrontOfHead = clamp((hp.depth - dFoHead) / rampSpan, 0, 1);
        const inFrontOfTorso = clamp((bellyP.depth - dHaR) / rampSpan, 0, 1);
        const dFoRaised = lerp(Math.max(dFoTorso, dFoHead), Math.min(dFoTorso, dFoHead), inFrontOfHead * inFrontOfTorso);
        const dFo = lerp(dFoTorso, dFoRaised, headBlend);
        rc.armDepths[arm.key] = dFo;

        const rUp  = Math.max(1.8, 0.060 * sc * ((pSh.scale + pEl.scale) * 0.5));
        const rMid = Math.max(1.7, 0.055 * sc * pEl.scale);
        const rPaw = Math.max(2.1, 0.068 * sc * pHa.scale);
        const wristAng = Math.atan2(pEl.sy - pHa.sy, pEl.sx - pHa.sx);
        const foR0 = rMid * 0.94, foR1 = rPaw * 0.94;
        const wristDist = Math.hypot(pEl.sx - pHa.sx, pEl.sy - pHa.sy);
        const foForeshort = wristDist <= Math.abs(foR1 - foR0) + 0.6;
        const pawPerpR = Math.hypot(Math.sin(wristAng) * rPaw * 0.98, Math.cos(wristAng) * rPaw * 0.96);
        const foOpenHalf = foForeshort ? null : Math.asin(clamp((foR1 * 0.96) / Math.max(0.1, pawPerpR), 0.45, 0.96));
        // Segment 1: Upper Sleeve (plump rounded cap keeps side-view shoulder silhouette crisp while matched-Y depth prevents chest pop!)
        list.push({
          depth: dUp - depthLift,
          draw: () => drawTaperedCapsule(ctx, pSh, pEl, rUp, rMid, upperArmBody, upperArmHi, upperArmRim),
        });
        // Segment 2: Atomic Forearm + Seamless Plump Paw (exact tangent gap + foreshorten-safe -> zero wrist notch or seam!)
        list.push({
          depth: dFo - depthLift,
          draw: () => {
            drawTaperedCapsule(ctx, pEl, pHa, foR0, foR1, pawFill, pawHi, pawRim, limbCuff, { openEnd: !foForeshort });
            drawRoundTip(ctx, pHa, rPaw * 0.98, rPaw * 0.96, 0, pawFill, pawHi, pawRim, null, foForeshort ? null : { openArcFrom: wristAng, openHalf: foOpenHalf });
          },
        });
      }
    },

    _buildCrewHandProp(rc, list) {
      const ctx = this.ctx;
      const {
        c, v, style, isReady, isBrief, sc, depthLift, cr, torsoX, torsoZ, projL, bellyDepthAt, armDepths,
      } = rc;
      const { topic } = style;
      const { lHa, lHaD, rHa, rHaD, inHuddle, waitingOnPeer, idleMood, toastPeak, toastSide } = rc.pose;
      // ---- 6. CONTEXT HAND PROPS (Locked to Paw/Torso Matched-Y Depth -> ZERO Mug-in-Front / Paw-Behind-Head Splits!) ----
      const customHandKey = style.handProp || c.hand_prop;
      const customHand = R && customHandKey ? R.get("handProps", customHandKey) : null;
      if (customHand && !v.carrying) {
        try { customHand(rc, list, P); } catch (_) {}
      } else if (v.carrying) {
        const bp = projL(torsoX, 0.49, torsoZ + 0.27), isMem = v.carrying === "memory";
        const pawAvgD = armDepths ? (armDepths.left + armDepths.right) * 0.5 : bellyDepthAt(bp, 0.49);
        // Average both arms so box grips cleanly behind paws on front views AND stays strictly behind torso on 95°..180° back-3/4 views!
        list.push({
          depth: Math.max(bellyDepthAt(bp, 0.49) + 0.004, pawAvgD + 0.006) - depthLift,
          draw: () => {
            const sz = Math.max(6.5, 0.21 * sc * bp.scale);
            const hw = sz * 0.56, hh = sz * 0.44, topH = sz * 0.24;
            ctx.save();
            ctx.fillStyle = isMem ? "#38bdf8" : "#facc15";
            ctx.strokeStyle = isMem ? "#0369a1" : "#a16207";
            ctx.lineWidth = 1.25; ctx.lineJoin = "round";
            ctx.beginPath(); ctx.roundRect(bp.sx - hw, bp.sy - hh + topH * 0.35, hw * 2, hh * 1.75, 2.5); ctx.fill(); ctx.stroke();
            ctx.fillStyle = isMem ? "#bae6fd" : "#fef08a";
            ctx.beginPath();
            ctx.moveTo(bp.sx - hw, bp.sy - hh + topH * 0.45);
            ctx.lineTo(bp.sx - hw * 0.72, bp.sy - hh - topH * 0.55);
            ctx.lineTo(bp.sx + hw * 0.72, bp.sy - hh - topH * 0.55);
            ctx.lineTo(bp.sx + hw, bp.sy - hh + topH * 0.45);
            ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      } else if (idleMood === "sip" || idleMood === "toast") {
        const useLeft = idleMood === "toast" && toastSide < 0;
        const ha = useLeft ? lHa : rHa;
        const haD = useLeft ? lHaD : rHaD;
        const hSign = useLeft ? -1 : 1;
        const mp = projL(torsoX + (ha[0] + haD[0]) * 0.96, ha[1] + haD[1] + 0.022, torsoZ + ha[2] + haD[2] + 0.045);
        const pawD = armDepths ? (useLeft ? armDepths.left : armDepths.right) : bellyDepthAt(mp, ha[1] + 0.022);
        // Tie mug depth strictly to holding paw so mug and paw NEVER split across the head!
        list.push({
          depth: pawD + (cr >= -0.15 ? -0.005 : 0.005) - depthLift,
          draw: () => {
            const mw = Math.max(5.5, 0.135 * sc * mp.scale), mh = mw * 1.05;
            ctx.save();
            ctx.strokeStyle = "#92400e"; ctx.lineWidth = Math.max(1.1, mw * 0.18);
            if (hSign < 0) {
              ctx.beginPath(); ctx.arc(mp.sx - mw * 0.48, mp.sy, mw * 0.28, Math.PI * 0.55, Math.PI * 1.45); ctx.stroke();
            } else {
              ctx.beginPath(); ctx.arc(mp.sx + mw * 0.48, mp.sy, mw * 0.28, -Math.PI * 0.45, Math.PI * 0.45); ctx.stroke();
            }
            ctx.fillStyle = idleMood === "toast" ? "#fde68a" : "#fef3c7"; ctx.strokeStyle = "#92400e"; ctx.lineWidth = Math.max(1.0, mw * 0.14);
            ctx.beginPath(); ctx.roundRect(mp.sx - mw * 0.50, mp.sy - mh * 0.5, mw, mh, 2.5); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#b45309";
            ctx.beginPath(); ctx.ellipse(mp.sx, mp.sy - mh * 0.36, mw * 0.36, mw * 0.12, 0, 0, Math.PI * 2); ctx.fill();
            for (let k = 0; k < 2; k++) {
              const ph = (this.simTime * 0.85 + v.seed + k * 0.5) % 1;
              if (this.transparentBg && ph > 0.72) continue;
              const sy = mp.sy - mh * 0.65 - ph * mw * 1.35;
              const sx = mp.sx + (k === 0 ? -mw * 0.18 : mw * 0.18) + Math.sin(ph * 6.2) * 1.4;
              ctx.strokeStyle = this.transparentBg
                ? (this.isDark ? "#e2e8f0" : "#64748b")
                : (this.isDark ? `rgba(255,255,255,${(0.55 * (1 - ph)).toFixed(2)})` : `rgba(100,116,139,${(0.60 * (1 - ph)).toFixed(2)})`);
              ctx.lineWidth = this.transparentBg ? Math.max(0.8, 1.3 * (1 - ph)) : 1.0;
              ctx.beginPath(); ctx.moveTo(sx, sy + 2.2); ctx.lineTo(sx + 0.8, sy - 1.5); ctx.stroke();
            }
            // Festive cheers sparkle burst above raised mug during synchronized toast!
            if (idleMood === "toast" && toastPeak) {
              const spR = Math.max(2.0, mw * 0.36);
              const spCols = ["#fde047", "#f472b6", "#38bdf8"];
              for (let k = 0; k < 3; k++) {
                const a = -Math.PI * 0.82 + k * 0.42;
                const dist = mw * (0.95 + 0.25 * Math.sin(this.simTime * 9 + k));
                const sx = mp.sx + Math.cos(a) * dist;
                const sy = mp.sy - mh * 0.45 + Math.sin(a) * dist;
                ctx.fillStyle = spCols[k];
                ctx.beginPath();
                ctx.moveTo(sx, sy - spR); ctx.lineTo(sx + spR * 0.65, sy);
                ctx.lineTo(sx, sy + spR); ctx.lineTo(sx - spR * 0.65, sy);
                ctx.closePath(); ctx.fill();
              }
            }
            ctx.restore();
          },
        });
      } else if (idleMood === "snack") {
        // Adorable strawberry-frosted mini donut locked to right paw depth!
        const dp = projL(torsoX + (rHa[0] + rHaD[0]) * 0.94, rHa[1] + rHaD[1] + 0.025, torsoZ + rHa[2] + rHaD[2] + 0.045);
        const pawD = armDepths ? armDepths.right : bellyDepthAt(dp, rHa[1] + 0.025);
        list.push({
          depth: pawD + (cr >= -0.15 ? -0.005 : 0.005) - depthLift,
          draw: () => {
            const dr = Math.max(4.6, 0.105 * sc * dp.scale);
            ctx.save();
            // Golden baked donut ring
            ctx.fillStyle = "#f59e0b"; ctx.strokeStyle = "#78350f"; ctx.lineWidth = Math.max(1.0, dr * 0.20);
            ctx.beginPath(); ctx.arc(dp.sx, dp.sy, dr, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Pink strawberry glaze arc
            ctx.fillStyle = "#f472b6";
            ctx.beginPath(); ctx.arc(dp.sx, dp.sy - dr * 0.08, dr * 0.82, 0, Math.PI * 2); ctx.fill();
            // Donut hole
            ctx.fillStyle = this.isDark ? "#1e1b24" : "#f5efe6";
            ctx.strokeStyle = "#78350f"; ctx.lineWidth = Math.max(0.75, dr * 0.14);
            ctx.beginPath(); ctx.arc(dp.sx, dp.sy, dr * 0.30, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            // Tiny pastel sprinkles
            const spr = [[-0.45, -0.35, "#fde047"], [0.42, -0.32, "#38bdf8"], [0.05, -0.52, "#ffffff"], [-0.32, 0.36, "#4ade80"]];
            for (const [ox, oy, col] of spr) {
              ctx.fillStyle = col;
              ctx.beginPath(); ctx.arc(dp.sx + ox * dr, dp.sy + oy * dr, Math.max(0.75, dr * 0.15), 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          },
        });
      } else if (!isReady && !v.moving && !inHuddle && !waitingOnPeer && !isBrief && (c.activity === "coding" || c.activity === "terminal")) {
        const kp = projL(torsoX, 0.41, torsoZ + 0.28);
        const isTerm = c.activity === "terminal";
        const pawAvgD = armDepths ? (armDepths.left + armDepths.right) * 0.5 : bellyDepthAt(kp, 0.41);
        // Sit slightly deeper than typing paws so paws visibly rest ON TOP of keys while staying cleanly behind torso on back views!
        list.push({
          depth: Math.max(bellyDepthAt(kp, 0.41) + 0.004, pawAvgD + 0.006) - depthLift,
          draw: () => {
            const kw = Math.max(8, 0.26 * sc * kp.scale), kh = Math.max(3.5, kw * 0.34);
            const accent = isTerm ? (this.isDark ? "#f59e0b" : "#b45309") : (this.isDark ? "#38bdf8" : "#0369a1");
            ctx.save();
            ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.94)") : "#f1f5f9";
            ctx.strokeStyle = accent; ctx.lineWidth = 1.1;
            ctx.beginPath(); ctx.roundRect(kp.sx - kw * 0.5, kp.sy - kh * 0.5, kw, kh, 2.5); ctx.fill(); ctx.stroke();
            const activeKey = Math.floor(this.simTime * 11 + v.seed * 3) % 4;
            for (let k = 0; k < 4; k++) {
              const kx = kp.sx - kw * 0.33 + k * (kw * 0.22);
              ctx.fillStyle = k === activeKey ? (this.isDark ? "#ffffff" : "#0f172a") : accent;
              ctx.globalAlpha = k === activeKey ? 1.0 : 0.65;
              ctx.beginPath(); ctx.arc(kx, kp.sy, Math.max(0.9, kh * 0.20), 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          },
        });
      } else if (!isReady && !v.moving && !inHuddle && !waitingOnPeer && !isBrief && (c.activity === "reading" || c.activity === "visual_qa")) {
        const dp = projL(torsoX, 0.51, torsoZ + 0.28);
        const isBook = (c.activity === "reading" && (topic === "study" || topic === "life"));
        const isQa = c.activity === "visual_qa";
        const pawAvgD = armDepths ? (armDepths.left + armDepths.right) * 0.5 : bellyDepthAt(dp, 0.51);
        list.push({
          depth: Math.max(bellyDepthAt(dp, 0.51) + 0.004, pawAvgD + 0.006) - depthLift,
          draw: () => {
            ctx.save();
            if (isBook) {
              // Warm cozy open book for Study / Life reading sessions!
              const bw = Math.max(8.5, 0.25 * sc * dp.scale), bh = bw * 0.72;
              ctx.fillStyle = "#92400e"; ctx.strokeStyle = "#451a03"; ctx.lineWidth = 1.05;
              ctx.beginPath(); ctx.roundRect(dp.sx - bw * 0.52, dp.sy - bh * 0.46, bw * 1.04, bh * 0.96, 2); ctx.fill(); ctx.stroke();
              ctx.fillStyle = "#fefce8";
              ctx.beginPath(); ctx.roundRect(dp.sx - bw * 0.46, dp.sy - bh * 0.42, bw * 0.44, bh * 0.82, 1.5); ctx.fill();
              ctx.beginPath(); ctx.roundRect(dp.sx + bw * 0.02, dp.sy - bh * 0.42, bw * 0.44, bh * 0.82, 1.5); ctx.fill();
              ctx.strokeStyle = "#94a3b8"; ctx.lineWidth = 0.8;
              for (let k = 0; k < 2; k++) {
                const ly = dp.sy - bh * 0.18 + k * bh * 0.30;
                ctx.beginPath(); ctx.moveTo(dp.sx - bw * 0.38, ly); ctx.lineTo(dp.sx - bw * 0.10, ly); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(dp.sx + bw * 0.10, ly); ctx.lineTo(dp.sx + bw * 0.38, ly); ctx.stroke();
              }
            } else {
              const dw = Math.max(7.5, 0.21 * sc * dp.scale), dh = dw * 1.12;
              const accent = isQa ? (this.isDark ? "#f472b6" : "#be185d") : (this.isDark ? "#2dd4bf" : "#0f766e");
              ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.94)") : "#f8fafc";
              ctx.strokeStyle = accent; ctx.lineWidth = 1.1;
              ctx.beginPath(); ctx.roundRect(dp.sx - dw * 0.5, dp.sy - dh * 0.5, dw, dh, 2.5); ctx.fill(); ctx.stroke();
              const scan = Math.floor(this.simTime * 3.5 + v.seed) % 3;
              for (let k = 0; k < 3; k++) {
                const ly = dp.sy - dh * 0.24 + k * (dh * 0.24);
                ctx.strokeStyle = k === scan ? (this.isDark ? "#ffffff" : "#0f172a") : accent;
                ctx.globalAlpha = k === scan ? 1.0 : 0.65;
                ctx.lineWidth = Math.max(1.0, dh * 0.09);
                ctx.beginPath(); ctx.moveTo(dp.sx - dw * 0.30, ly); ctx.lineTo(dp.sx + dw * (k === 2 ? 0.12 : 0.30), ly); ctx.stroke();
              }
            }
            ctx.restore();
          },
        });
      } else if (!isReady && !v.moving && !inHuddle && !waitingOnPeer && !isBrief && c.activity === "generating") {
        // Cute mini wooden artist paint palette held in left paw while generating art/video!
        const pp = projL(torsoX - 0.10, 0.49, torsoZ + 0.28);
        const pawLD = armDepths ? armDepths.left : bellyDepthAt(pp, 0.49);
        list.push({
          depth: Math.max(bellyDepthAt(pp, 0.49) + 0.004, pawLD + 0.006) - depthLift,
          draw: () => {
            const pr = Math.max(5.0, 0.135 * sc * pp.scale);
            ctx.save();
            ctx.fillStyle = "#fde68a"; ctx.strokeStyle = "#92400e"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(pp.sx, pp.sy, pr * 1.15, pr * 0.82, -0.25, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            const dots = [[-0.45, -0.18, "#f43f5e"], [0.05, -0.30, "#38bdf8"], [0.46, -0.04, "#4ade80"]];
            for (const [dx, dy, col] of dots) {
              ctx.fillStyle = col;
              ctx.beginPath(); ctx.arc(pp.sx + dx * pr, pp.sy + dy * pr, Math.max(1.2, pr * 0.24), 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          },
        });
      } else if (!isReady && !v.moving && !inHuddle && !waitingOnPeer && !isBrief && c.activity === "planning") {
        // Cute mini checklist clipboard held while planning!
        const cp = projL(torsoX, 0.50, torsoZ + 0.28);
        const pawAvgD = armDepths ? (armDepths.left + armDepths.right) * 0.5 : bellyDepthAt(cp, 0.50);
        list.push({
          depth: Math.max(bellyDepthAt(cp, 0.50) + 0.004, pawAvgD + 0.006) - depthLift,
          draw: () => {
            const cw = Math.max(7.2, 0.20 * sc * cp.scale), ch = cw * 1.20;
            ctx.save();
            ctx.fillStyle = "#d97706"; ctx.strokeStyle = "#78350f"; ctx.lineWidth = 1.0;
            ctx.beginPath(); ctx.roundRect(cp.sx - cw * 0.52, cp.sy - ch * 0.50, cw * 1.04, ch, 2.2); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#f8fafc";
            ctx.beginPath(); ctx.roundRect(cp.sx - cw * 0.40, cp.sy - ch * 0.34, cw * 0.80, ch * 0.74, 1.5); ctx.fill();
            ctx.fillStyle = "#94a3b8";
            ctx.beginPath(); ctx.roundRect(cp.sx - cw * 0.20, cp.sy - ch * 0.54, cw * 0.40, ch * 0.16, 1.5); ctx.fill();
            for (let k = 0; k < 3; k++) {
              const ly = cp.sy - ch * 0.18 + k * ch * 0.22;
              ctx.fillStyle = k < 2 ? "#22c55e" : "#94a3b8";
              ctx.beginPath(); ctx.arc(cp.sx - cw * 0.24, ly, Math.max(0.9, cw * 0.08), 0, Math.PI * 2); ctx.fill();
              ctx.strokeStyle = "#475569"; ctx.lineWidth = 0.85;
              ctx.beginPath(); ctx.moveTo(cp.sx - cw * 0.10, ly); ctx.lineTo(cp.sx + cw * 0.28, ly); ctx.stroke();
            }
            ctx.restore();
          },
        });
      }
    },

    _buildCrewHeadAccessories(rc, list) {
      const ctx = this.ctx;
      const {
        style, pal, info, isReady, sc, depthLift, isAstro,
        sr, cr, cpE, spE, headL, hp, hr, hrx, hry, projL, t,
      } = rc;
      const { headItem } = style;
      // ---- 7. TRUE 3D DEPTH-SORTED HEAD ACCESSORIES (Unified Head-Pitch Ears, 3D Ear-Cups, Zero-Pop Brim/Visor, Zero-Flip Antenna!) ----
      const earFront = clamp((cr - 0.05) / 0.55, 0, 1);
      // Project ear points in the EXACT same gentle stylized head pitch (pEff) as the face so ears & face never desync at high camPitch (1.08..1.25)!
      const headProj = (ox, oy, oz) => {
        const rx3 = ox * cr + oz * sr;
        const rz3 = -ox * sr + oz * cr;
        const cyUp = oy * cpE - rz3 * spE;
        const cz = oy * spE + rz3 * cpE;
        const sPx = sc * hp.scale;
        return { sx: hp.sx + rx3 * sPx, sy: hp.sy - cyUp * sPx, scale: hp.scale, depth: hp.depth - cz * sc };
      };
      if (headItem === "cat" || headItem === "bunny" || headItem === "bear") {
        for (const s of [-1, 1]) {
          const isBunny = headItem === "bunny";
          const isBear = headItem === "bear";
          const earY = isBear ? 0.245 : (isBunny ? 0.240 : 0.230);
          const earX = isBear ? 0.215 : 0.168;
          const eBase = headProj(s * earX, earY, headItem === "cat" ? 0.012 : -0.01);
          const eRef  = headProj(0, earY, 0);
          const eTip  = headProj(
            s * (isBunny ? 0.24 : 0.225),
            isBunny ? 0.455 : 0.380,
            isBunny && s === 1 ? 0.10 : (headItem === "cat" ? 0.025 : -0.01)
          );
          // Only elevate near ear onto the crown side once turned well into side-ish view (~42°+) so 0°/180°/3/4 never snaps!
          const isNear = eBase.depth < eRef.depth - 0.115 * sc;
          const dEar = (isNear ? (hp.depth - 0.008) : (hp.depth + 0.018)) - depthLift;
          const flopMidP = (isBunny && s === 1) ? headProj(0.21, 0.370, 0.05) : null;
          const flopTipP = (isBunny && s === 1) ? headProj(0.34, 0.255, 0.14) : null;
          list.push({
            depth: dEar,
            draw: () => {
              ctx.save();
              const er = Math.max(3.6, 0.105 * sc * eBase.scale);
              const earFill = pal.body;
              ctx.strokeStyle = pal.rim; ctx.lineWidth = Math.max(1.0, hr * 0.09); ctx.lineJoin = "round"; ctx.lineCap = "round";
              if (headItem === "cat") {
                const dx = eTip.sx - eBase.sx, dy = eTip.sy - eBase.sy;
                const ang = Math.atan2(dy, dx);
                const nx = -Math.sin(ang) * er * 0.84, ny = Math.cos(ang) * er * 0.84;
                // Soft lighting gradient matching the plush head crown so near ear blends seamlessly with ZERO flat patch!
                const cg = ctx.createLinearGradient(eTip.sx, eTip.sy, eBase.sx, eBase.sy);
                cg.addColorStop(0, pal.hi); cg.addColorStop(0.55, earFill); cg.addColorStop(1, isNear ? pal.hi : earFill);
                ctx.fillStyle = cg;
                // Fill full ear shape, then stroke ONLY the two outer edges (open root = zero dark cut seam when near!)
                ctx.beginPath();
                ctx.moveTo(eBase.sx - nx, eBase.sy - ny);
                ctx.quadraticCurveTo(eTip.sx - nx * 0.36, eTip.sy - ny * 0.28, eTip.sx, eTip.sy);
                ctx.quadraticCurveTo(eTip.sx + nx * 0.36, eTip.sy + ny * 0.28, eBase.sx + nx, eBase.sy + ny);
                ctx.closePath(); ctx.fill();
                ctx.beginPath();
                ctx.moveTo(eBase.sx - nx, eBase.sy - ny);
                ctx.quadraticCurveTo(eTip.sx - nx * 0.36, eTip.sy - ny * 0.28, eTip.sx, eTip.sy);
                ctx.quadraticCurveTo(eTip.sx + nx * 0.36, eTip.sy + ny * 0.28, eBase.sx + nx, eBase.sy + ny);
                ctx.stroke();
                if (earFront > 0.06) {
                  const iw = 0.46 * earFront;
                  const iRootX = lerp(eBase.sx, eTip.sx, 0.16), iRootY = lerp(eBase.sy, eTip.sy, 0.16);
                  ctx.fillStyle = "#fda4af";
                  ctx.beginPath();
                  ctx.moveTo(iRootX - nx * iw, iRootY - ny * iw);
                  ctx.lineTo(lerp(eBase.sx, eTip.sx, 0.66), lerp(eBase.sy, eTip.sy, 0.66));
                  ctx.lineTo(iRootX + nx * iw, iRootY + ny * iw);
                  ctx.closePath(); ctx.fill();
                }
              } else if (headItem === "bunny") {
                if (flopMidP && flopTipP) {
                  // Unified silky bent drooping bunny ear (butt-capped rim at scalp + round tip cap when near -> ZERO dark root plug!)
                  const wEar = Math.max(3.6, er * 0.94);
                  const rimW = Math.max(1.2, wEar * 0.24);
                  ctx.lineJoin = "round";
                  ctx.strokeStyle = pal.rim;
                  ctx.lineWidth = wEar + rimW * 2;
                  if (isNear) {
                    const u = 0.14;
                    const q0x = lerp(eBase.sx, flopMidP.sx, u), q0y = lerp(eBase.sy, flopMidP.sy, u);
                    const q1x = lerp(flopMidP.sx, flopTipP.sx, u), q1y = lerp(flopMidP.sy, flopTipP.sy, u);
                    const s0x = lerp(q0x, q1x, u), s0y = lerp(q0y, q1y, u);
                    ctx.lineCap = "butt";
                    ctx.beginPath();
                    ctx.moveTo(s0x, s0y);
                    ctx.quadraticCurveTo(q1x, q1y, flopTipP.sx, flopTipP.sy);
                    ctx.stroke();
                    ctx.fillStyle = pal.rim;
                    ctx.beginPath();
                    ctx.arc(flopTipP.sx, flopTipP.sy, wEar * 0.5 + rimW, 0, Math.PI * 2);
                    ctx.fill();
                  } else {
                    ctx.lineCap = "round";
                    ctx.beginPath();
                    ctx.moveTo(eBase.sx, eBase.sy);
                    ctx.quadraticCurveTo(flopMidP.sx, flopMidP.sy, flopTipP.sx, flopTipP.sy);
                    ctx.stroke();
                  }
                  const bg = ctx.createLinearGradient(flopMidP.sx, flopMidP.sy - wEar, flopTipP.sx, flopTipP.sy + wEar);
                  bg.addColorStop(0, pal.hi);
                  bg.addColorStop(0.55, earFill);
                  bg.addColorStop(1, mixHex(earFill, pal.rim, 0.35));
                  ctx.lineCap = "round";
                  ctx.strokeStyle = bg;
                  ctx.lineWidth = wEar;
                  ctx.beginPath();
                  ctx.moveTo(eBase.sx, eBase.sy);
                  ctx.quadraticCurveTo(flopMidP.sx, flopMidP.sy, flopTipP.sx, flopTipP.sy);
                  ctx.stroke();
                } else {
                  drawTaperedCapsule(ctx, eBase, eTip, er * 0.48, er * 0.58, earFill, pal.hi, pal.rim, null, { openStart: isNear });
                  if (earFront > 0.08) {
                    ctx.strokeStyle = "#fda4af";
                    ctx.lineWidth = Math.max(1.0, er * 0.36 * earFront); ctx.lineCap = "round";
                    ctx.beginPath();
                    ctx.moveTo(lerp(eBase.sx, eTip.sx, 0.24), lerp(eBase.sy, eTip.sy, 0.24));
                    ctx.lineTo(lerp(eBase.sx, eTip.sx, 0.74), lerp(eBase.sy, eTip.sy, 0.74));
                    ctx.stroke();
                  }
                }
              } else {
                // Seamless plush bear ear (unstroked bottom root when near -> blends smoothly into head crown!)
                const br = er * 0.86;
                const eg = ctx.createRadialGradient(eBase.sx - br * 0.30, eBase.sy - br * 0.34, br * 0.1, eBase.sx, eBase.sy, br * 1.05);
                eg.addColorStop(0, "#ffffff"); eg.addColorStop(0.28, pal.hi); eg.addColorStop(0.76, earFill); eg.addColorStop(1, pal.rim);
                ctx.fillStyle = eg;
                ctx.beginPath(); ctx.arc(eBase.sx, eBase.sy, br, 0, Math.PI * 2); ctx.fill();
                ctx.beginPath();
                if (isNear) {
                  const toHeadA = Math.atan2(hp.sy - eBase.sy, hp.sx - eBase.sx);
                  ctx.arc(eBase.sx, eBase.sy, br, toHeadA + 0.85, toHeadA + Math.PI * 2 - 0.85);
                } else {
                  ctx.arc(eBase.sx, eBase.sy, br, 0, Math.PI * 2);
                }
                ctx.stroke();
                if (earFront > 0.06) {
                  ctx.fillStyle = "#fed7aa";
                  ctx.beginPath(); ctx.ellipse(eBase.sx, eBase.sy, Math.max(0.6, er * 0.44 * earFront), er * 0.44, 0, 0, Math.PI * 2); ctx.fill();
                }
              }
              ctx.restore();
            },
          });
          // Drooping bunny ear tip is now drawn seamlessly in one continuous curve at dEar above (zero Z-split or bend seam!)
        }
      }

      // True 3D Ear-Pods (Astro archetype) OR Browser Headset (wraps outside cheeks + cup strictly in front of arch leg -> ZERO double Z-pop!)
      if (isAstro || headItem === "headset") {
        const isHeadset = headItem === "headset";
        const podFill = isHeadset ? "#06b6d4" : pal.body;
        const podHi   = isHeadset ? "#67e8f9" : pal.hi;
        const podRim  = isHeadset ? "#164e63" : pal.rim;
        const sideFace = Math.abs(sr);
        const cupX = isHeadset ? 0.335 : 0.320;
        for (const s of [-1, 1]) {
          const cup = headProj(s * cupX, 0.01, 0);
          const cupHorizRz = -s * cupX * sr;
          list.push({
            depth: hp.depth - cupHorizRz * sc + 0.004 - depthLift,
            draw: () => {
              const baseW = Math.max(3.2, (isHeadset ? 0.085 : 0.074) * sc * cup.scale);
              const cw = baseW * lerp(0.84, 1.30, sideFace);
              const ch = baseW * 1.38;
              drawRoundTip(ctx, cup, cw, ch, 0, podFill, podHi, podRim);
              if (isAstro && !isHeadset) {
                ctx.save();
                ctx.fillStyle = isReady ? "#34d399" : info.color;
                ctx.beginPath(); ctx.ellipse(cup.sx, cup.sy, cw * 0.44, ch * 0.42, 0, 0, Math.PI * 2); ctx.fill();
                ctx.restore();
              }
            },
          });
        }
        if (isHeadset) {
          const archPts = [];
          for (let i = 0; i <= 8; i++) {
            const a = Math.PI * (i / 8);
            archPts.push(headProj(-Math.cos(a) * cupX, 0.01 + Math.sin(a) * 0.330, 0));
          }
          const halves = [
            { pts: archPts.slice(0, 5), side: -1 },
            { pts: archPts.slice(4, 9), side: 1 },
          ];
          for (const hf of halves) {
            const hRz = -hf.side * (cupX * 0.72) * sr;
            list.push({
              depth: hp.depth - hRz * sc + 0.010 - depthLift,
              draw: () => {
                ctx.save(); ctx.lineCap = "round"; ctx.lineJoin = "round";
                ctx.beginPath();
                hf.pts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.sx, p.sy) : ctx.lineTo(p.sx, p.sy)));
                ctx.strokeStyle = "#0891b2"; ctx.lineWidth = Math.max(2.6, hr * 0.22); ctx.stroke();
                ctx.strokeStyle = "#22d3ee"; ctx.lineWidth = Math.max(1.3, hr * 0.11); ctx.stroke();
                ctx.restore();
              },
            });
          }
        }
      }

      // True 3D Helmet, Explorer Cap (brim genuinely juts out in 90° side profile with ZERO back-side snap!), Beanie, 3D Beret, Zero-Flip Antenna, Ahoge, Sprout!
      const customHead = R && R.get("headItems", headItem);
      if (customHead) {
        try { customHead(rc, list, headProj, earFront, P); } catch (_) {}
      } else if (headItem === "helmet") {
        // Brim stays beneath dome lip on front/side (cr >= -0.18) and tucks smoothly behind head on back hemisphere!
        const visorInFront = cr >= -0.18;
        list.push({
          depth: (visorInFront ? (hp.depth - 0.012) : (hp.depth + 0.012)) - depthLift,
          draw: () => {
            ctx.save();
            ctx.fillStyle = "#d97706"; ctx.strokeStyle = "#78350f"; ctx.lineWidth = 1.05;
            const backLift = Math.max(0, -cr) * hr * 0.16;
            const vx = hp.sx + sr * hrx * 0.56;
            const vy = hp.sy - hry * 0.28 + Math.max(0, cr) * hr * 0.16 * spE - backLift;
            const vRx = hrx * lerp(0.56, 0.88, Math.abs(cr));
            const vRy = hr * lerp(0.11, 0.20, clamp((cr + 0.55) / 1.55, 0, 1));
            ctx.beginPath(); ctx.ellipse(vx, vy, vRx, vRy, sr * 0.10, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
        list.push({
          depth: hp.depth - 0.015 - depthLift,
          draw: () => {
            ctx.save();
            const hg2 = ctx.createRadialGradient(hp.sx - hr * 0.25, hp.sy - hry * 0.95, hr * 0.10, hp.sx, hp.sy - hry * 0.38, hr * 1.08);
            hg2.addColorStop(0, "#fef08a"); hg2.addColorStop(0.45, "#f59e0b"); hg2.addColorStop(1, "#b45309");
            ctx.fillStyle = hg2; ctx.strokeStyle = "#78350f"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(hp.sx, hp.sy - hry * 0.28, hrx * 0.98, hry * 0.80, 0, Math.PI, Math.PI * 2); ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      } else if (headItem === "explorer_cap") {
        const brimInFront = cr >= -0.18;
        list.push({
          depth: (brimInFront ? (hp.depth - 0.012) : (hp.depth + 0.012)) - depthLift,
          draw: () => {
            ctx.save();
            ctx.fillStyle = "#0d9488"; ctx.strokeStyle = "#115e59"; ctx.lineWidth = 1.05;
            const backLift = Math.max(0, -cr) * hr * 0.14;
            const bx = hp.sx + sr * hrx * 0.60;
            const by = hp.sy - hry * 0.50 + Math.max(0, cr) * hr * 0.14 * spE - backLift;
            const bRx = hr * lerp(0.54, 0.84, Math.abs(cr));
            const bRy = hr * lerp(0.11, 0.20, clamp((cr + 0.55) / 1.55, 0, 1));
            ctx.beginPath(); ctx.ellipse(bx, by, bRx, bRy, sr * 0.12, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
        list.push({
          depth: hp.depth - 0.015 - depthLift,
          draw: () => {
            ctx.save();
            const cg2 = ctx.createRadialGradient(hp.sx - hr * 0.22, hp.sy - hry * 0.96, hr * 0.08, hp.sx, hp.sy - hry * 0.56, hr * 0.96);
            cg2.addColorStop(0, "#99f6e4"); cg2.addColorStop(0.50, "#2dd4bf"); cg2.addColorStop(1, "#0f766e");
            ctx.fillStyle = cg2; ctx.strokeStyle = "#115e59"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(hp.sx, hp.sy - hry * 0.50, hrx * 0.88, hry * 0.56, 0, Math.PI, Math.PI * 2); ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.restore();
          },
        });
      } else if (headItem === "beanie") {
        const bTop3 = projL(headL[0], headL[1] + 0.34, headL[2] - 0.03);
        const bTop = { sx: hp.sx + (bTop3.sx - hp.sx) * 0.45, sy: hp.sy - hry * 1.12 };
        list.push({
          depth: hp.depth - 0.012 - depthLift,
          draw: () => {
            ctx.save();
            const bg = ctx.createRadialGradient(hp.sx - hr * 0.25, hp.sy - hry * 0.9, hr * 0.1, hp.sx, hp.sy - hry * 0.5, hr);
            bg.addColorStop(0, pal.hi); bg.addColorStop(0.65, pal.body); bg.addColorStop(1, pal.rim);
            ctx.fillStyle = bg; ctx.strokeStyle = pal.rim; ctx.lineWidth = 1.1;
            ctx.beginPath(); ctx.ellipse(hp.sx, hp.sy - hry * 0.42, hrx * 0.95, hry * 0.72, 0, Math.PI * 1.02, Math.PI * 1.98); ctx.closePath(); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#f8fafc"; ctx.strokeStyle = pal.rim;
            ctx.beginPath(); ctx.roundRect(hp.sx - hrx * 0.98, hp.sy - hry * 0.56, hrx * 1.96, hry * 0.25, hry * 0.12); ctx.fill(); ctx.stroke();
            drawRoundTip(ctx, bTop, hr * 0.26, hr * 0.26, 0, "#fff7ed", "#ffffff", pal.rim);
            ctx.restore();
          },
        });
      } else if (headItem === "beret") {
        // True 3D-tilting artist beret (rotates smoothly from -0.22 tilt in front -> level at side -> +0.22 tilt in back!)
        list.push({
          depth: hp.depth - 0.014 - depthLift,
          draw: () => {
            ctx.save();
            const bx = hp.sx + hr * 0.10 * cr;
            const by = hp.sy - hry * 0.86;
            const tilt = -0.22 * cr;
            const bg2 = ctx.createRadialGradient(bx - hr * 0.20, by - hr * 0.18, hr * 0.08, bx, by, hr * 0.85);
            bg2.addColorStop(0, "#f9a8d4"); bg2.addColorStop(0.55, "#ec4899"); bg2.addColorStop(1, "#9d174d");
            ctx.fillStyle = bg2; ctx.strokeStyle = "#831843"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.ellipse(bx, by, hr * 0.80, hr * 0.30, tilt, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.strokeStyle = "#831843"; ctx.lineWidth = Math.max(1.2, hr * 0.11); ctx.lineCap = "round";
            ctx.beginPath(); ctx.moveTo(bx + hr * 0.04 * cr, by - hr * 0.26); ctx.lineTo(bx + hr * 0.10 * cr, by - hr * 0.40); ctx.stroke();
            ctx.restore();
          },
        });
      } else if (headItem === "antenna") {
        const aBase3 = projL(headL[0], headL[1] + 0.26, headL[2] - 0.03);
        const aBaseX = hp.sx + (aBase3.sx - hp.sx) * 0.50;
        const aBase = { sx: aBaseX, sy: hp.sy - hry * 0.94 };
        const aTip  = { sx: aBaseX + Math.sin(t * 4) * hr * 0.14, sy: hp.sy - hry * 1.50 };
        list.push({
          // Always rooted cleanly behind top silhouette rim -> ZERO depth-flip pop at 86°!
          depth: hp.depth + 0.008 - depthLift,
          draw: () => {
            ctx.save();
            ctx.strokeStyle = "#475569"; ctx.lineWidth = Math.max(1.6, hr * 0.11); ctx.lineCap = "round";
            ctx.beginPath(); ctx.moveTo(aBase.sx, aBase.sy); ctx.lineTo(aTip.sx, aTip.sy); ctx.stroke();
            const br = Math.max(2.8, hr * 0.20);
            drawRoundTip(ctx, aTip, br, br, 0, isReady ? "#34d399" : info.color, "#ffffff", "#0369a1");
            ctx.restore();
          },
        });
      } else if (headItem === "ahoge" || headItem === "sprout") {
        const crP3 = projL(headL[0], headL[1] + 0.27, headL[2] - 0.03);
        const crP = { sx: hp.sx + (crP3.sx - hp.sx) * 0.45, sy: hp.sy - hry * 0.94 };
        list.push({
          depth: hp.depth + 0.008 - depthLift, // Rooted cleanly behind forehead rim, always visible above crown!
          draw: () => {
            ctx.save();
            if (headItem === "ahoge") {
              const sw = Math.sin(t * 4.5) * hr * 0.14;
              ctx.strokeStyle = pal.rim; ctx.lineWidth = Math.max(2.2, hr * 0.19); ctx.lineCap = "round";
              ctx.beginPath(); ctx.moveTo(crP.sx, crP.sy + hr * 0.08); ctx.quadraticCurveTo(crP.sx + hr * 0.25 + sw, crP.sy - hr * 0.48, crP.sx + hr * 0.43 + sw, crP.sy - hr * 0.18); ctx.stroke();
              ctx.strokeStyle = pal.hi; ctx.lineWidth = Math.max(1.1, hr * 0.10);
              ctx.beginPath(); ctx.moveTo(crP.sx, crP.sy + hr * 0.08); ctx.quadraticCurveTo(crP.sx + hr * 0.25 + sw, crP.sy - hr * 0.48, crP.sx + hr * 0.43 + sw, crP.sy - hr * 0.18); ctx.stroke();
            } else {
              const sw = Math.sin(t * 3.2) * hr * 0.08;
              ctx.strokeStyle = "#166534"; ctx.lineWidth = Math.max(1.2, hr * 0.10); ctx.lineCap = "round";
              ctx.beginPath(); ctx.moveTo(crP.sx, crP.sy + hr * 0.08); ctx.lineTo(crP.sx + sw, crP.sy - hr * 0.26); ctx.stroke();
              ctx.fillStyle = "#4ade80"; ctx.strokeStyle = "#14532d"; ctx.lineWidth = 0.9;
              ctx.beginPath(); ctx.ellipse(crP.sx - hr * 0.22 + sw, crP.sy - hr * 0.30, hr * 0.24, hr * 0.12, -0.45, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
              ctx.beginPath(); ctx.ellipse(crP.sx + hr * 0.22 + sw, crP.sy - hr * 0.30, hr * 0.24, hr * 0.12, 0.45, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            }
            ctx.restore();
          },
        });
      }

    },

    _buildCrewHeadAndFace(rc, list) {
      const ctx = this.ctx;
      const {
        c, v, style, pal, info, isF, isReady, isLounging, baseSc, baseY, sc, hT, depthLift,
        isClassic, isCritter, isAstro, sr, cr, cpE, spE, gp, hp, hr, hrx, hry, t,
      } = rc;
      const { headItem, glasses } = style;
      const { inHuddle, isWaving, idleMood, sippingNow } = rc.pose;
      // Union hit region (resting + magnified bounds) so scaling up NEVER causes hover-exit flicker!
      const hasTallHead = (headItem === "bunny" || headItem === "antenna" || headItem === "beanie" || headItem === "cat" || headItem === "beret" || headItem === "sprout");
      const pillClearMult = hasTallHead ? 1.50 : 1.24;
      const restHp = this.project(v.x, 0.805 * baseSc + baseY, v.z);
      const restHr = Math.max(7.2, (isClassic ? 0.275 : 0.294) * baseSc * restHp.scale);
      const restPillBotY = restHp.sy - Math.max(restHr * pillClearMult + 4, restHr + (hasTallHead ? 11 : 7));
      const pillBotY = hp.sy - Math.max(hr * pillClearMult + 4, hr + (hasTallHead ? 11 : 7));
      // Compact resting hitbox (un-lifted depth + labelBox populated by labels_ui.js) so hovering one crew NEVER hijacks adjacent crews!
      const hitHalfW = Math.max(18, restHr * 1.55);
      this.hitBoxes.push({
        id: c.id,
        depth: hp.depth,
        x: hp.sx,
        y: hp.sy + restHr * 0.45,
        r: Math.max(16, restHr * 1.65),
        pillBox: {
          x0: hp.sx - hitHalfW,
          y0: Math.min(restPillBotY, pillBotY) - 24,
          x1: hp.sx + hitHalfW,
          y1: Math.max(gp.sy + 10, hp.sy + restHr * 2.3),
        },
        labelBox: null,
        crew: c,
      });
      this._hoverAnchors.set(c.id, { c, sx: hp.sx, sy: pillBotY, hr, isReady, isLounging, idleMood, info });

      // ---- 8. MAIN HEAD SPHERE & TRUE 3D SPHERICAL WRAPPING FACE (True Side-Profile + Zero-Pop!) ----
      list.push({
        depth: hp.depth - depthLift,
        draw: () => {
          ctx.save();
          const headSoft = isClassic ? 0.0 : (isCritter ? 0.115 : 0.085);
          const headFill = isAstro ? "#f8fafc" : pal.body;
          const headHi   = isAstro ? "#ffffff" : pal.hi;
          const headRim  = isAstro ? "#475569" : pal.rim;
          const g = ctx.createRadialGradient(hp.sx - hrx * 0.34, hp.sy - hry * 0.36, hr * 0.10, hp.sx, hp.sy, hrx * 1.10);
          g.addColorStop(0, "#ffffff"); g.addColorStop(0.26, headHi); g.addColorStop(0.76, headFill); g.addColorStop(1, headRim);
          ctx.fillStyle = g;
          mochiHeadPath(ctx, hp.sx, hp.sy, hrx, hry, headSoft);
          ctx.fill();

          // Exact 3D spherical projection on the mochi head surface (az=0 is nose center, el=0 is eye horizon)
          const sph = (az, el) => {
            const cel = Math.cos(el), sel = Math.sin(el);
            const nx = cel * Math.sin(az), ny = sel, nz = cel * Math.cos(az);
            const rx3 = nx * cr + nz * sr;
            const rz3 = -nx * sr + nz * cr;
            const cyUp = ny * cpE - rz3 * spE;
            const cz = ny * spE + rz3 * cpE;
            const bulge = 1 + headSoft * clamp(0.45 - cyUp * 0.78, -0.35, 1.0);
            return { sx: hp.sx + rx3 * hrx * bulge, sy: hp.sy - cyUp * hry, x: rx3, y: cyUp, z: cz };
          };
          const toScreen = (x, y) => {
            const bulge = 1 + headSoft * clamp(0.45 - y * 0.78, -0.35, 1.0);
            return { sx: hp.sx + x * hrx * bulge, sy: hp.sy - y * hry };
          };

          // Clip all facial features / curved Astro visor / glasses cleanly inside head silhouette (ZERO overhang & ZERO pop!)
          ctx.save();
          mochiHeadPath(ctx, hp.sx, hp.sy, hrx, hry, headSoft);
          ctx.clip();

          const er = Math.max(1.3, hr * (isClassic ? 0.13 : 0.152));

          if (isAstro) {
            // True 3D spherical curved glossy glass visor clipped cleanly against camera horizon (cz >= 0)!
            const N = 28, azMax = 1.06, el0 = -0.02, elMax = 0.44;
            const rawPts = [];
            for (let i = 0; i < N; i++) {
              const a = (i / N) * Math.PI * 2;
              const ca = Math.cos(a), sa = Math.sin(a);
              const u = Math.sign(ca) * Math.pow(Math.abs(ca), 0.56);
              const v2 = Math.sign(sa) * Math.pow(Math.abs(sa), 0.66);
              rawPts.push(sph(u * azMax, el0 + v2 * elMax));
            }
            // Sutherland-Hodgman clip against z >= 0, tracing the curved outer limb smoothly where wrapped around!
            const clipped = [];
            for (let i = 0; i < N; i++) {
              const A = rawPts[i], B = rawPts[(i + 1) % N];
              const aIn = A.z >= 0, bIn = B.z >= 0;
              if (aIn && bIn) {
                clipped.push({ x: B.x, y: B.y, limb: false });
              } else if (aIn && !bIn) {
                const tt = A.z / Math.max(1e-6, A.z - B.z);
                const mx = lerp(A.x, B.x, tt), my = lerp(A.y, B.y, tt);
                const ml = Math.max(1e-4, Math.hypot(mx, my));
                clipped.push({ x: (mx / ml) * 1.06, y: (my / ml) * 1.06, limb: true, kind: "exit" });
              } else if (!aIn && bIn) {
                const tt = (-A.z) / Math.max(1e-6, B.z - A.z);
                const mx = lerp(A.x, B.x, tt), my = lerp(A.y, B.y, tt);
                const ml = Math.max(1e-4, Math.hypot(mx, my));
                clipped.push({ x: (mx / ml) * 1.06, y: (my / ml) * 1.06, limb: true, kind: "enter" });
                clipped.push({ x: B.x, y: B.y, limb: false });
              }
            }
            if (clipped.length >= 3) {
              // Expand any exit->enter horizon gap with curved limb arc points so visor hugs the rounded helmet silhouette!
              const poly = [];
              for (let i = 0; i < clipped.length; i++) {
                const P = clipped[i];
                const Q = clipped[(i + 1) % clipped.length];
                poly.push(P);
                if (P.kind === "exit" && Q.kind === "enter") {
                  const a1 = Math.atan2(P.y, P.x), a2 = Math.atan2(Q.y, Q.x);
                  const dA = Math.atan2(Math.sin(a2 - a1), Math.cos(a2 - a1));
                  for (let k = 1; k <= 5; k++) {
                    const ak = a1 + dA * (k / 6);
                    poly.push({ x: Math.cos(ak) * 1.08, y: Math.sin(ak) * 1.08 });
                  }
                }
              }
              const traceVisor = () => {
                ctx.beginPath();
                for (let i = 0; i < poly.length; i++) {
                  const sp2 = toScreen(poly[i].x, poly[i].y);
                  if (i === 0) ctx.moveTo(sp2.sx, sp2.sy); else ctx.lineTo(sp2.sx, sp2.sy);
                }
                ctx.closePath();
              };

              ctx.save();
              const vg = ctx.createLinearGradient(hp.sx, hp.sy - hry * 0.62, hp.sx, hp.sy + hry * 0.62);
              vg.addColorStop(0, "#1e293b"); vg.addColorStop(0.5, "#0f172a"); vg.addColorStop(1, "#020617");
              ctx.fillStyle = vg;
              traceVisor();
              ctx.fill();

              // Draw specular reflection + 3D-wrapped LED eyes/cheeks/mouth strictly inside the curved visor!
              ctx.save();
              traceVisor();
              ctx.clip();

              const pSpec = sph(-0.22, 0.24);
              if (pSpec.z > 0.08) {
                ctx.fillStyle = "rgba(255,255,255,0.16)";
                ctx.beginPath();
                ctx.ellipse(pSpec.sx, pSpec.sy, hrx * 0.34 * pSpec.z, hry * 0.10, -0.15 * cr, 0, Math.PI * 2);
                ctx.fill();
              }

              const ledCol = isReady ? "#34d399" : info.color;
              ctx.strokeStyle = ledCol; ctx.fillStyle = ledCol;
              ctx.lineWidth = Math.max(1.5, hr * 0.105); ctx.lineCap = "round";
              for (const s of [-1, 1]) {
                const pe = sph(s * 0.34, 0.04);
                if (pe.z <= 0.03) continue;
                const fw = clamp(pe.z, 0.06, 1.0);
                const rxE = er * 0.88 * fw, ryE = er * 1.02 * lerp(0.90, 1.0, fw);
                if (idleMood === "snooze") {
                  ctx.beginPath(); ctx.moveTo(pe.sx - rxE * 0.82, pe.sy); ctx.lineTo(pe.sx + rxE * 0.82, pe.sy); ctx.stroke();
                } else if (v.blink < 0 || isWaving || idleMood === "stretch" || sippingNow) {
                  ctx.beginPath(); ctx.ellipse(pe.sx, pe.sy + er * 0.24, rxE * 1.04, er * 0.85, 0, Math.PI * 1.15, Math.PI * 1.85); ctx.stroke();
                } else {
                  ctx.fillStyle = ledCol;
                  ctx.beginPath(); ctx.ellipse(pe.sx, pe.sy - er * 0.04, rxE, ryE, 0, 0, Math.PI * 2); ctx.fill();
                  ctx.fillStyle = "#ffffff";
                  ctx.beginPath(); ctx.ellipse(pe.sx - rxE * 0.22, pe.sy - ryE * 0.34, Math.max(0.6, er * 0.28 * fw), Math.max(0.6, er * 0.28), 0, 0, Math.PI * 2); ctx.fill();
                }
              }
              ctx.fillStyle = "rgba(251,113,133,0.74)";
              for (const s of [-1, 1]) {
                const pc = sph(s * 0.62, -0.15);
                if (pc.z <= 0.03) continue;
                ctx.beginPath(); ctx.ellipse(pc.sx, pc.sy, er * 0.78 * clamp(pc.z, 0.06, 1.0), er * 0.36, 0, 0, Math.PI * 2); ctx.fill();
              }
              ctx.strokeStyle = ledCol; ctx.lineWidth = Math.max(1.1, hr * 0.075);
              if (idleMood === "snooze" || (v.emoteTimer > 0 && v.emote === "❗")) {
                const pm = sph(0, -0.22);
                if (pm.z > 0.03) {
                  ctx.beginPath(); ctx.ellipse(pm.sx, pm.sy, Math.max(0.6, er * 0.28 * pm.z), Math.max(1.0, er * 0.28), 0, 0, Math.PI * 2); ctx.stroke();
                }
              } else {
                const mPts = [-0.16, -0.08, 0, 0.08, 0.16].map((az) => sph(az, -0.20 - 0.05 * Math.cos((az / 0.16) * Math.PI * 0.5)));
                if (mPts.some((p) => p.z > 0.03)) {
                  ctx.beginPath();
                  let started = false;
                  for (const mp2 of mPts) {
                    if (mp2.z <= -0.04) continue;
                    if (!started) { ctx.moveTo(mp2.sx, mp2.sy); started = true; } else ctx.lineTo(mp2.sx, mp2.sy);
                  }
                  if (started) ctx.stroke();
                }
              }
              ctx.restore();

              ctx.strokeStyle = pal.accent; ctx.lineWidth = Math.max(1.1, hr * 0.072); ctx.lineJoin = "round";
              traceVisor();
              ctx.stroke();
              ctx.restore();
            }
          } else {
            // Warm Plush Chibi Face: True 3D spherical wrapping per eye, cheek, mouth & wrap-around glasses!
            // 1. Rosy Blush Cheeks (in 90° side profile, ONLY the near cheek glows cleanly beneath the near eye!)
            ctx.fillStyle = (idleMood === "toast" || idleMood === "snack") ? "rgba(251,113,133,0.68)" : "rgba(251,113,133,0.48)";
            for (const s of [-1, 1]) {
              const pc = sph(s * 0.62, -0.19);
              if (pc.z <= 0.03) continue;
              const cw = clamp(pc.z, 0.06, 1.0);
              ctx.beginPath(); ctx.ellipse(pc.sx, pc.sy, er * 1.16 * cw, er * 0.64, 0, 0, Math.PI * 2); ctx.fill();
            }

            // 2. Sparkling Chibi Eyes (independent left/right spherical projection — true side-profile eye at 75°-105°!)
            ctx.fillStyle = "#0f172a"; ctx.strokeStyle = "#0f172a"; ctx.lineWidth = Math.max(1.2, hr * 0.10); ctx.lineCap = "round";
            for (const s of [-1, 1]) {
              const pe = sph(s * 0.35, 0.02);
              if (pe.z <= 0.03) continue;
              const fw = clamp(pe.z, 0.06, 1.0);
              const rxE = er * fw, ryE = er * 1.12 * lerp(0.90, 1.0, fw);
              if (idleMood === "snooze") {
                ctx.beginPath(); ctx.ellipse(pe.sx, pe.sy - er * 0.06, rxE * 0.96, er * 0.82, 0, Math.PI * 0.15, Math.PI * 0.85); ctx.stroke();
              } else if (v.blink < 0 || isWaving || idleMood === "stretch" || idleMood === "toast" || idleMood === "vibe" || sippingNow) {
                ctx.beginPath(); ctx.ellipse(pe.sx, pe.sy + er * 0.26, rxE * 1.04, er * 0.92, 0, Math.PI * 1.15, Math.PI * 1.85); ctx.stroke();
              } else {
                ctx.fillStyle = "#0f172a";
                ctx.beginPath(); ctx.ellipse(pe.sx, pe.sy, rxE, ryE, 0, 0, Math.PI * 2); ctx.fill();
                ctx.fillStyle = "#ffffff";
                const cShift = (sr >= 0 ? 0.18 : -0.18) * (1 - fw) - 0.24 * fw;
                ctx.beginPath(); ctx.ellipse(pe.sx + rxE * cShift, pe.sy - ryE * 0.30, Math.max(0.6, er * 0.35 * Math.max(0.35, fw)), Math.max(0.65, er * 0.35), 0, 0, Math.PI * 2); ctx.fill();
                if (!isClassic && fw > 0.24) {
                  ctx.beginPath(); ctx.ellipse(pe.sx + rxE * 0.26, pe.sy + ryE * 0.28, Math.max(0.4, er * 0.16 * fw), Math.max(0.4, er * 0.16), 0, 0, Math.PI * 2); ctx.fill();
                }
              }
            }

            // 3. True 3D Curved Mouth (wraps naturally into a cute side-profile smile right at the facing rim!)
            ctx.strokeStyle = "#0f172a"; ctx.lineWidth = Math.max(1.0, hr * 0.08); ctx.lineCap = "round"; ctx.lineJoin = "round";
            const pmCenter = sph(0, -0.22);
            if (idleMood === "snooze" || (v.emoteTimer > 0 && v.emote === "❗")) {
              if (pmCenter.z > 0.03) {
                ctx.fillStyle = "#0f172a";
                ctx.beginPath(); ctx.ellipse(pmCenter.sx, pmCenter.sy + er * 0.04, Math.max(0.6, er * 0.44 * pmCenter.z), er * 0.50, 0, 0, Math.PI * 2); ctx.fill();
              }
            } else if (isWaving || idleMood === "stretch" || sippingNow || inHuddle || v.hopT > 0.18) {
              const pL = sph(-0.18, -0.19), pM = sph(0, -0.31), pR = sph(0.18, -0.19);
              if (pL.z > 0.02 || pM.z > 0.02 || pR.z > 0.02) {
                ctx.fillStyle = "#f43f5e";
                ctx.beginPath();
                ctx.moveTo(pL.sx, pL.sy);
                ctx.quadraticCurveTo(pM.sx, pM.sy + er * 0.36, pR.sx, pR.sy);
                ctx.quadraticCurveTo(pmCenter.sx, pmCenter.sy - er * 0.06, pL.sx, pL.sy);
                ctx.closePath(); ctx.fill(); ctx.stroke();
              }
            } else {
              // Dual-lobe cute ":3" smile projected directly on the sphere (far lobe curls smoothly off rim in side profile!)
              const mL = sph(-0.21, -0.20), mLM = sph(-0.105, -0.27), mC = sph(0, -0.20), mRM = sph(0.105, -0.27), mR = sph(0.21, -0.20);
              if (mL.z > 0.02 || mC.z > 0.02) {
                ctx.beginPath(); ctx.moveTo(mL.sx, mL.sy); ctx.quadraticCurveTo(mLM.sx, mLM.sy + er * 0.16, mC.sx, mC.sy); ctx.stroke();
              }
              if (mR.z > 0.02 || mC.z > 0.02) {
                ctx.beginPath(); ctx.moveTo(mC.sx, mC.sy); ctx.quadraticCurveTo(mRM.sx, mRM.sy + er * 0.16, mR.sx, mR.sy); ctx.stroke();
              }
            }

            // 4. True 3D Wrap-Around Glasses (contrast-aware rim so frames never vanish on bright/warm heads!)
            if (glasses) {
              ctx.strokeStyle = (isAstro || c.color_index === 2 || c.color_index === 4 || c.color_index === 5) ? "#334155" : "#fde68a";
              ctx.lineWidth = Math.max(0.95, hr * 0.075); ctx.lineCap = "round";
              const grY = er * 1.34;
              const gL = sph(-0.35, 0.02), gR = sph(0.35, 0.02), gMid = sph(0, 0.03);
              const lVis = gL.z > 0.04, rVis = gR.z > 0.04;
              const lRx = grY * Math.max(0.14, clamp(gL.z, 0, 1));
              const rRx = grY * Math.max(0.14, clamp(gR.z, 0, 1));
              if (lVis) { ctx.beginPath(); ctx.ellipse(gL.sx, gL.sy, lRx, grY, 0, 0, Math.PI * 2); ctx.stroke(); }
              if (rVis) { ctx.beginPath(); ctx.ellipse(gR.sx, gR.sy, rRx, grY, 0, 0, Math.PI * 2); ctx.stroke(); }
              // Nose bridge
              if (lVis && rVis) {
                const x1 = gL.sx + lRx, x2 = gR.sx - rRx;
                if (x2 > x1) { ctx.beginPath(); ctx.moveTo(x1, gL.sy); ctx.lineTo(x2, gR.sy); ctx.stroke(); }
              } else if (lVis && gMid.z > -0.05) {
                ctx.beginPath(); ctx.moveTo(gL.sx + lRx, gL.sy); ctx.lineTo(gMid.sx, gMid.sy); ctx.stroke();
              } else if (rVis && gMid.z > -0.05) {
                ctx.beginPath(); ctx.moveTo(gR.sx - rRx, gR.sy); ctx.lineTo(gMid.sx, gMid.sy); ctx.stroke();
              }
              // Side temple arms wrapping neatly along the side of the head toward the ears in 3/4 & side profile!
              for (const s of [-1, 1]) {
                const armAzs = [s * 0.56, s * 0.92, s * 1.32, s * 1.72];
                const armPts = armAzs.map((az, idx) => sph(az, 0.03 + idx * 0.022));
                let started = false;
                ctx.beginPath();
                for (const ap of armPts) {
                  if (ap.z <= 0.02) { started = false; continue; }
                  if (!started) { ctx.moveTo(ap.sx, ap.sy); started = true; } else ctx.lineTo(ap.sx, ap.sy);
                }
                ctx.stroke();
              }
            }
          }
          ctx.restore(); // End head silhouette clip

          // Re-stroke crisp outer head border over clipped features (100% razor-sharp Chroma-Key edge!)
          ctx.strokeStyle = headRim; ctx.lineWidth = Math.max(1.15, hr * 0.095);
          mochiHeadPath(ctx, hp.sx, hp.sy, hrx, hry, headSoft);
          ctx.stroke();

          if (idleMood === "snooze") {
            ctx.save();
            ctx.textAlign = "center"; ctx.textBaseline = "middle";
            for (let k = 0; k < 2; k++) {
              const ph = (this.simTime * 0.42 + v.seed + k * 0.5) % 1;
              const za = Math.sin(ph * Math.PI) * 0.90;
              if (this.transparentBg && za < 0.25) continue;
              const zx = hp.sx + hr * (1.14 + ph * 0.52) + Math.sin(ph * 5.0) * 2.0;
              const zy = hp.sy - hr * (0.28 + ph * 0.72);
              const zfs = Math.max(7.2, hr * (0.40 + ph * 0.25));
              ctx.font = `700 ${zfs.toFixed(1)}px ui-monospace, monospace`;
              ctx.fillStyle = this.transparentBg
                ? (this.isDark ? "#bae6fd" : "#475569")
                : (this.isDark ? `rgba(186,230,253,${za.toFixed(2)})` : `rgba(71,85,105,${za.toFixed(2)})`);
              ctx.fillText(k === 0 ? "z" : "Z", zx, zy);
            }
            ctx.restore();
          } else if (idleMood === "vibe") {
            // Playful floating pastel lo-fi musical notes drifting UPWARD above shoulders (never bumps neighbors!)
            ctx.save();
            ctx.textAlign = "center"; ctx.textBaseline = "middle";
            const noteColsDark = ["#f472b6", "#38bdf8"];
            const noteColsLight = ["#db2777", "#0284c7"];
            for (let k = 0; k < 2; k++) {
              const ph = (this.simTime * 0.55 + v.seed * 0.7 + k * 0.5) % 1;
              const na = Math.sin(ph * Math.PI) * 0.95;
              if (this.transparentBg && na < 0.28) continue;
              const sideX = k === 0 ? -0.78 : 0.78;
              const nx = hp.sx + hr * (sideX + (k === 0 ? -0.18 : 0.18) * ph) + Math.sin(ph * 6.0 + k) * 2.0;
              const ny = hp.sy - hr * (0.92 + ph * 0.78);
              const nfs = Math.max(8.2, hr * (0.44 + ph * 0.16));
              ctx.font = `700 ${nfs.toFixed(1)}px sans-serif`;
              ctx.globalAlpha = this.transparentBg ? 1.0 : na;
              ctx.fillStyle = this.isDark ? noteColsDark[k] : noteColsLight[k];
              ctx.fillText(k === 0 ? "♪" : "♫", nx, ny);
            }
            ctx.restore();
          }

          // Activity cues offset cleanly OUTSIDE ear silhouettes so `!` / `...` NEVER overlap cat/bunny ears!
          if (!isReady && c.activity === "generating") {
            ctx.save();
            const sp = 0.55 + 0.45 * Math.sin(this.simTime * 6.5 + v.seed);
            ctx.fillStyle = this.transparentBg ? "#fde047" : `rgba(253, 224, 71, ${sp.toFixed(2)})`;
            ctx.font = `700 ${Math.max(7, hr * (0.46 + 0.12 * sp)).toFixed(1)}px sans-serif`;
            ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText("✦", hp.sx + hrx * 1.12, hp.sy - hry * 0.96);
            ctx.restore();
          } else if (!isReady && !v.moving && !inHuddle && c.activity === "thinking") {
            ctx.save();
            const bx = hp.sx + hrx * 1.24, by = hp.sy - hry * 0.34;
            const bw = Math.max(12, hr * 0.92), bh = Math.max(7, hr * 0.44);
            ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.92)") : "#ffffff";
            ctx.strokeStyle = this.isDark ? "#c084fc" : "#7c3aed"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.roundRect(bx - bw * 0.5, by - bh * 0.5, bw, bh, bh * 0.5); ctx.fill(); ctx.stroke();
            for (let k = 0; k < 3; k++) {
              const ph = Math.sin(this.simTime * 5.2 - k * 1.1 + v.seed);
              const dy = Math.max(0, ph) * 1.5;
              const dr = Math.max(1.0, bh * 0.16);
              ctx.fillStyle = ph > 0.35 ? (this.isDark ? "#f5d0fe" : "#581c87") : (this.isDark ? "#a855f7" : "#9333ea");
              ctx.beginPath(); ctx.arc(bx + (k - 1) * (bw * 0.25), by - dy, dr, 0, Math.PI * 2); ctx.fill();
            }
            ctx.restore();
          } else if (!isReady && !v.moving && c.activity === "waiting") {
            ctx.save();
            const bounce = Math.sin(this.simTime * 6.0 + v.seed) * 1.8;
            const ax = hp.sx + hrx * 1.22, ay = hp.sy - hry * 0.36 + bounce;
            const ar = Math.max(5.0, hr * 0.32);
            ctx.fillStyle = "#facc15"; ctx.strokeStyle = "#854d0e"; ctx.lineWidth = 1.05;
            ctx.beginPath(); ctx.arc(ax, ay, ar, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
            ctx.fillStyle = "#0f172a"; ctx.font = `800 ${Math.max(7, ar * 1.35).toFixed(1)}px ui-monospace, monospace`;
            ctx.textAlign = "center"; ctx.textBaseline = "middle";
            ctx.fillText(/error|hiccup/i.test(c.detail || "") ? "!" : "?", ax, ay + 0.5);
            ctx.restore();
          }

          this._labelQueue.push({
            c, v, pal, info, hp, hr,
            ly: pillBotY,
            isF, isReady, isLounging, idleMood, hT, t,
            hideNamePill: (this.expandedId === c.id && this._expandT > 0.15),
          });
          ctx.restore();
        },
      });
    },

    _buildCrew(c, v, list) {
      const ctx = this.ctx;
      const ci = safeModIdx(c.color_index, PALETTES.length);
      const pal = PALETTES[ci];
      const isReady = !c.is_subagent && c.zone === "ready";
      const isBrief = !c.is_subagent && c.zone === "briefing";
      const info = getActInfo(isReady ? "idle" : c.activity);
      const t = this.simTime + v.seed;
      const hT = easeOut(v.hoverT || 0);
      const depthLift = 2.0 * hT;
      const baseSc = (c.is_subagent ? 0.75 : 0.96) * easeOut(v.spawnT);
      if (baseSc < 0.08) return;
      const sc = baseSc * (1 + 0.58 * hT);
      const isLounging = isReady && Boolean(v.inLounge);
      // Use smooth v.sitT directly so stand-up animates cleanly out of the sofa (ZERO 1-frame teleport inside cushion!)
      const sitT = clamp(v.sitT || 0, 0, 1);
      const sitDrop = 0.052 * sitT;  // Seats belly cleanly ON TOP of the y=0.25 plush sofa cushion!
      const sitFwd = 0.055 * sitT;   // Centers torso snugly on the plush seat cushion (well clear of the backrest bolster!)
      const hop = Math.sin(v.hopT * Math.PI) * 0.30;
      const walk = v.moving ? Math.abs(Math.sin(t * 15)) * 0.082 : 0;
      const baseY = v.yFloor + sitDrop + hop + walk + Math.sin(t * 2.6) * (0.013 * (1 - 0.45 * sitT));
      const cf = Math.cos(v.facing), sf = Math.sin(v.facing);
      const toW = (lx, ly, lz) => [v.x + (lx * cf + (lz + sitFwd) * sf) * sc, ly * sc + baseY, v.z + (-lx * sf + (lz + sitFwd) * cf) * sc];
      const projL = (lx, ly, lz) => this.project(...toW(lx, ly, lz));

      const style = this._resolveCrewStyle(c);
      const { archetype } = style;
      const isExplorer = archetype === "explorer";
      const isCritter = archetype === "critter";
      const isAstro = archetype === "astro";
      const isClassic = archetype === "classic";

      const gp = this.project(v.x, v.yFloor + 0.012, v.z), isF = c.id === this.focusedId;
      const isUnreadReady = isReady && !isLounging;
      const isLocalGpu = !isReady && (c.activity === "local_ai" || c.role === "gpu");
      // Ground shadow stays flat on floor/rug (2.25 sorts cleanly ABOVE the opaque Lounge Rug at 8.0 while below 3D chairs/bodies!)
      if (sitT < 0.85) {
        list.push({ depth: gp.depth + 2.25, draw: () => { const r = Math.max(3.5, (0.36 - hop * 0.18) * sc * gp.scale); ctx.save(); ctx.globalAlpha = 1 - sitT * 0.7; ctx.fillStyle = this.isDark ? "rgba(0,0,0,0.44)" : "rgba(15,23,42,0.19)"; ctx.beginPath(); ctx.ellipse(gp.sx, gp.sy, r, r * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill(); if (isF || isUnreadReady || hT > 0.08 || isLocalGpu) { ctx.strokeStyle = isLocalGpu ? "#4ade80" : (isUnreadReady ? "#34d399" : pal.accent); ctx.lineWidth = (isF || hT > 0.2 || isLocalGpu) ? 1.8 + 0.6 * hT : 1.3; ctx.beginPath(); ctx.ellipse(gp.sx, gp.sy, r * 1.36, r * 1.36 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke(); } if (isUnreadReady) { const pulse = 0.5 + 0.5 * Math.sin(this.simTime * 4.4 + v.seed); ctx.strokeStyle = `rgba(52, 211, 153, ${(0.28 + 0.36 * pulse).toFixed(2)})`; ctx.lineWidth = 1.25; ctx.beginPath(); ctx.ellipse(gp.sx, gp.sy, r * (1.58 + 0.14 * pulse), r * (1.58 + 0.14 * pulse) * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke(); } if (isLocalGpu) { const pulse = 0.5 + 0.5 * Math.sin(this.simTime * 5.2 + v.seed); ctx.strokeStyle = `rgba(74, 222, 128, ${(0.35 + 0.40 * pulse).toFixed(2)})`; ctx.lineWidth = 1.4 + 0.4 * hT; ctx.setLineDash([4, 3]); ctx.beginPath(); ctx.ellipse(gp.sx, gp.sy, r * (1.68 + 0.14 * pulse), r * (1.68 + 0.14 * pulse) * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]); } ctx.restore(); } });
      }

      const pose = this._computeCrewPose(c, v, t, sitT, isReady, isBrief);
      const stretchAmt = (pose.idleMood === "stretch") ? Math.sin(clamp((v.idlePhase || 0) / Math.max(0.6, v.idleDur || 3.6), 0, 1) * Math.PI) : 0;
      const squeezeAmt = v.moving ? clamp(v.squeezeT || 0, 0, 1) : 0;
      const shimmy = squeezeAmt > 0.02 ? Math.sin(t * 24 + v.seed) * 0.085 * squeezeAmt : 0;
      const sqY = (1 + Math.sin(v.hopT * Math.PI) * 0.11 + (v.moving ? (walk - 0.04) * 0.65 : 0) + stretchAmt * 0.07 + squeezeAmt * 0.15) * (1 - 0.045 * sitT);
      const sqX = (1 / Math.sqrt(Math.max(0.84, sqY))) * (1 - 0.18 * squeezeAmt);
      const torsoX = pose.htx * 0.22 + shimmy, torsoZ = pose.lean * 0.58;
      const colors = this._resolveCrewColors(style, pal, ci);

      // Exact character-to-camera relative orientation (100% consistent across 360° orbit & facing!)
      const rel = v.facing - this.camYaw;
      const sr = Math.sin(rel), cr = Math.cos(rel);
      const pEff = clamp(this.camPitch * 0.34, 0.09, 0.44);
      const cpE = Math.cos(pEff), spE = Math.sin(pEff);

      const headY = (pose.idleMood === "snooze") ? 0.775 : 0.805;
      const headL = [pose.htx, headY, pose.lean * 0.70 + 0.02];
      const hp = projL(...headL);
      const bellyP = projL(torsoX, 0.44, torsoZ);
      const bellyDepthAt = (pt, ly) => bellyP.depth + (pt.depth - projL(torsoX, ly, torsoZ).depth);
      const headDepthAt  = (pt, ly) => hp.depth + (pt.depth - projL(headL[0], ly, headL[2]).depth);
      const hr = Math.max(7.2, (isClassic ? 0.275 : 0.294) * sc * hp.scale);
      const hrx = hr * (isClassic ? 1.06 : 1.10) * sqX;
      const hry = hr * (isClassic ? 0.96 : 0.95) * sqY;

      const rc = {
        c, v, style, pal, ci, info, isF, isReady, isBrief, isLounging,
        baseSc, baseY, sc, sitT, hT, depthLift, t,
        isExplorer, isCritter, isAstro, isClassic,
        rel, sr, cr, cpE, spE, sqX, sqY, torsoX, torsoZ,
        pose, colors, gp, headL, hp, hr, hrx, hry, bellyP, bellyDepthAt, headDepthAt, toW, projL,
      };

      this._buildCrewLegs(rc, list);
      this._buildCrewTorso(rc, list);
      this._buildCrewBackSlot(rc, list, bellyP);
      this._buildCrewArms(rc, list);
      this._buildCrewHandProp(rc, list);
      this._buildCrewHeadAccessories(rc, list);
      this._buildCrewHeadAndFace(rc, list);
    },
  };

  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
  global.IdleCrewsStageModules.crewRenderer = CrewRendererModule;
})(window);
