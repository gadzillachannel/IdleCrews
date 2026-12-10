/**
 * IdleCrews 2D Stage HUD Overlay Module (Name Pills, Speech/Thought Bubbles & Expanded Hover Card)
 * Responsive typography scales smoothly from compact 480x360 overlays up to 1080p YouTube & 9:16 mobile captures!
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  const { PALETTES, UI_FONT, safeModIdx, clamp, easeOut } = P;
  const TALL_SCRIPT_RE = /[\u0E00-\u0E7F\u0E80-\u0EFF]/;
  const THAI_COMB_RE = /[\u0E31\u0E33\u0E34-\u0E3A\u0E47-\u0E4E]/;

  function fmtElapsed(elSec) {
    if (elSec >= 3600) {
      const h = Math.floor(elSec / 3600);
      const m = Math.floor((elSec % 3600) / 60);
      return m > 0 ? `${h}h${m}m` : `${h}h`;
    }
    return elSec >= 60 ? `${Math.floor(elSec / 60)}m` : `${elSec}s`;
  }

  const LabelsUiModule = {
    _hudScale() {
      // Keeps compact 480x360 overlays crisp at ~1.0x while scaling cleanly for 1080p/9:16 video capture!
      return clamp(Math.min(this.width || 640, this.height || 480) / 460, 0.96, 1.75);
    },

    _drawCompactLabels() {
      if (!this._labelQueue || this._labelQueue.length === 0) return;
      const ctx = this.ctx;
      const fs = this._hudScale();
      const nameItems = [];
      const bubbleItems = [];

      // Pass 1: Build LOCKED Name Pills for EVERY crew (keep pillBox stable even when hover card hides the pill!)
      const maxPillW = Math.max(72, this.width - 12);
      for (const q of this._labelQueue) {
        const { c, v, pal, info, hp, hr, ly, isF, isReady, isLounging, idleMood, hT, t } = q;
        const actTextCol = this.isDark ? info.color : (info.lightColor || info.color);
        let kind = "none", bw = 0, bh = 0, txt = "", pctStr = "", nameW = 0, stepW = 0, col = info.color, textCol = actTextCol;
        if (!c.is_subagent && isReady && isLounging) {
          kind = "lounge";
          const restIco = idleMood === "snooze" ? "💤" : "☕";
          txt = `${restIco} ${c.name}`;
          col = this.isDark ? "#64748b" : "#94a3b8";
          textCol = col;
          ctx.font = `600 ${(8.4 * fs).toFixed(1)}px ${UI_FONT}`;
          bw = Math.min(maxPillW, Math.max(54 * fs, ctx.measureText(txt).width + 14 * fs));
          bh = (TALL_SCRIPT_RE.test(txt) ? 20 : 17.5) * fs;
        } else if (!c.is_subagent && (isF || isReady)) {
          kind = "focus_or_ready";
          txt = isReady ? `✓ ${c.name}` : c.name;
          col = isReady ? "#34d399" : info.color;
          textCol = isReady ? (this.isDark ? "#34d399" : "#047857") : actTextCol;
          ctx.font = `600 ${(9.4 * fs).toFixed(1)}px ${UI_FONT}`;
          let minProgW = 68 * fs;
          if (!isReady) {
            const hasRealPctF = c.progress_pct !== null && c.progress_pct !== undefined && c.progress_pct > 0.001;
            if (!hasRealPctF) {
              const elSecF = c.turn_started_at ? Math.max(0, Math.floor(Date.now() / 1000 - c.turn_started_at)) : 0;
              const elTxtF = fmtElapsed(elSecF);
              const stepLabelF = c.turn_steps > 0 ? `s${c.turn_steps}·${elTxtF}` : elTxtF;
              ctx.font = `600 ${(7.2 * fs).toFixed(1)}px ui-monospace, monospace`;
              stepW = ctx.measureText(stepLabelF).width;
              minProgW = Math.max(minProgW, stepW + 34 * fs);
              ctx.font = `600 ${(9.4 * fs).toFixed(1)}px ${UI_FONT}`;
            }
          }
          bw = Math.min(maxPillW, Math.max(minProgW, ctx.measureText(txt).width + 20 * fs));
          const tall = TALL_SCRIPT_RE.test(txt) ? 3.2 : 0;
          bh = ((isReady ? 18.5 : 27.5) + tall) * fs;
        } else if (!c.is_subagent) {
          kind = "slim";
          const hasRealPct = c.progress_pct !== null && c.progress_pct !== undefined && c.progress_pct > 0.001;
          pctStr = hasRealPct ? ` ${Math.round(c.progress_pct * 100)}%` : "";
          ctx.font = `600 ${(8.8 * fs).toFixed(1)}px ${UI_FONT}`;
          nameW = ctx.measureText(c.name).width;
          ctx.font = `700 ${(7.8 * fs).toFixed(1)}px ui-monospace, monospace`;
          const pctW = pctStr ? ctx.measureText(pctStr).width : 0;
          bw = Math.min(maxPillW, Math.max(50 * fs, nameW + pctW + 18 * fs));
          nameW = Math.min(nameW, Math.max(20, bw - pctW - 18 * fs));
          bh = (TALL_SCRIPT_RE.test(c.name) ? 21 : 18.5) * fs;
        } else {
          kind = "sub_slim";
          ctx.font = `600 ${(8.0 * fs).toFixed(1)}px ${UI_FONT}`;
          nameW = ctx.measureText(c.name).width;
          bw = Math.min(maxPillW, Math.max(36 * fs, nameW + 12 * fs));
          bh = (TALL_SCRIPT_RE.test(c.name) ? 18.5 : 15.5) * fs;
        }
        const cx = clamp(hp.sx, bw * 0.5 + 6, Math.max(bw * 0.5 + 6, this.width - bw * 0.5 - 6));
        const cy = clamp(ly - bh * 0.5, bh * 0.5 + 6, Math.max(bh * 0.5 + 6, this.height - bh * 0.5 - 6));
        const prio = (isReady && !isLounging) ? 0 : isF ? 1 : (kind === "lounge" ? 3 : c.is_subagent ? 4 : 2);
        nameItems.push({ ...q, kind, bw, bh, txt, pctStr, nameW, stepW, col, textCol, cx, cy, origY: cy, prio });
      }

      // Place ALL locked Name Pills first so names stay glued directly above each bean's head!
      nameItems.sort((a, b) => (a.prio - b.prio) || (b.hp.sy - a.hp.sy));
      const placedNames = [];
      const placedNameById = new Map();
      for (const it of nameItems) {
        let tries = 0;
        const minTopY = it.bh * 0.5 + 6;
        const maxBotY = Math.max(minTopY, this.height - it.bh * 0.5 - 6);
        while (tries < 6) {
          let hit = null;
          for (const p of placedNames) {
            if (Math.abs(it.cx - p.cx) < (it.bw + p.bw) * 0.5 + 3.5 * fs && Math.abs(it.cy - p.cy) < (it.bh + p.bh) * 0.5 + 2.5 * fs) {
              hit = p;
              break;
            }
          }
          if (!hit) break;
          const upY = hit.cy - (it.bh + hit.bh) * 0.5 - 3 * fs;
          if (upY >= minTopY) {
            it.cy = upY;
          } else {
            // Near top edge: try gentle horizontal nudge before falling back downward so pills never stack!
            const dir = it.cx >= hit.cx ? 1 : -1;
            const minX = it.bw * 0.5 + 6;
            const maxX = Math.max(minX, this.width - it.bw * 0.5 - 6);
            const wantX = clamp(hit.cx + dir * ((it.bw + hit.bw) * 0.5 + 4 * fs), minX, maxX);
            const altX = clamp(hit.cx - dir * ((it.bw + hit.bw) * 0.5 + 4 * fs), minX, maxX);
            if (Math.abs(wantX - it.cx) > 6 && Math.abs(wantX - hit.cx) >= (it.bw + hit.bw) * 0.45) {
              it.cx = wantX;
            } else if (Math.abs(altX - it.cx) > 6 && Math.abs(altX - hit.cx) >= (it.bw + hit.bw) * 0.45) {
              it.cx = altX;
            } else {
              it.cy = Math.min(maxBotY, hit.cy + (it.bh + hit.bh) * 0.5 + 3 * fs);
            }
          }
          tries++;
        }
        placedNames.push(it);
        placedNameById.set(it.c.id, it);
        const hb = this.hitBoxes.find((h) => h.id === it.c.id);
        if (hb) {
          hb.labelBox = {
            x0: it.cx - it.bw * 0.5 - 3,
            x1: it.cx + it.bw * 0.5 + 3,
            y0: it.cy - it.bh * 0.5 - 3,
            y1: it.cy + it.bh * 0.5 + 3,
          };
        }
      }

      // Pass 2: Separate Comic Speech & Thought Bubbles floating cleanly ABOVE each owner's locked Name Pill (or hover card)!
      const placedAll = [...placedNames];
      for (const q of this._labelQueue) {
        const { c, v, pal, hp, t, isReady, hideNamePill } = q;
        if (!(v.emoteTimer > 0 && v.emote)) continue;
        const owner = hideNamePill ? null : placedNameById.get(c.id);
        const bKind = v.bubbleKind === "thought" ? "thought" : "speech";
        let txt = String(v.emote);
        ctx.font = `600 ${(9.6 * fs).toFixed(1)}px ${UI_FONT}`;
        const maxBubW = Math.min(220 * fs, Math.max(112, this.width * 0.56));
        const padX = 14 * fs;
        if (ctx.measureText(txt).width + padX > maxBubW) {
          const chars = Array.from(txt);
          let end = chars.length;
          while (end > 4 && ctx.measureText(chars.slice(0, end).join("") + "…").width + padX > maxBubW) {
            end--;
          }
          // Preserve Thai grapheme clusters including Sara Am (ำ / \u0E33)
          if (end < chars.length && THAI_COMB_RE.test(chars[end])) {
            while (end > 0 && THAI_COMB_RE.test(chars[end - 1])) end--;
            if (end > 0) end--;
          }
          const cut = chars.slice(0, Math.max(1, end)).join("").replace(/[\u0E40-\u0E44\s·,:;(-]+$/, "");
          txt = (cut || chars.slice(0, Math.max(1, end)).join("").trim()) + "…";
        }
        const bw = Math.max(26 * fs, Math.min(maxBubW, ctx.measureText(txt).width + padX));
        const bh = (TALL_SCRIPT_RE.test(txt) ? 23 : 20.5) * fs;
        const bob = Math.sin(t * 5.2 + v.seed) * 1.4 * fs;
        const cardH = (isReady ? 46 : 58) * fs;
        const baseY = owner
          ? (owner.cy - (owner.bh + bh) * 0.5 - 7.5 * fs)
          : (hideNamePill ? (q.ly - cardH - bh * 0.5 - 10 * fs) : (q.ly - bh * 0.5 - 16 * fs));
        const cx = clamp(owner ? owner.cx : hp.sx, bw * 0.5 + 6, this.width - bw * 0.5 - 6);
        let cy = clamp(baseY + bob, bh * 0.5 + 6, this.height - bh * 0.5 - 6);
        const maxT = Math.max(0.5, v.emoteMax || 2.0);
        const elapsed = Math.max(0, maxT - v.emoteTimer);
        const popIn = 0.35 + 0.65 * easeOut(clamp(elapsed / 0.14, 0, 1));
        const fadeOut = clamp(v.emoteTimer / 0.35, 0, 1);
        const alpha = Math.min(popIn, fadeOut);
        const bit = { ...q, kind: "bubble", bKind, bw, bh, txt, col: bKind === "thought" ? "#38bdf8" : pal.accent, cx, cy, origX: cx, origY: cy, alpha, popIn, tailX: hp.sx, ownerY: owner ? owner.cy - owner.bh * 0.5 : q.ly };
        const minTopY = bit.bh * 0.5 + 14;
        const maxUpPush = 78 * fs;
        let tries = 0;
        while (tries < 6) {
          let hit = null;
          for (const p of placedAll) {
            if (Math.abs(bit.cx - p.cx) < (bit.bw + p.bw) * 0.5 + 3 * fs && Math.abs(bit.cy - p.cy) < (bit.bh + p.bh) * 0.5 + 3 * fs) {
              hit = p;
              break;
            }
          }
          if (!hit) break;
          const nextY = hit.cy - (bit.bh + hit.bh) * 0.5 - 3.5 * fs;
          // Try gentle horizontal separation BEFORE stacking into a tall vertical skyscraper (>78px or near top edge)!
          const tooHigh = nextY < minTopY || (bit.origY - nextY) > maxUpPush;
          if (!tooHigh) {
            bit.cy = nextY;
          } else {
            const dir = bit.cx >= hit.cx ? 1 : -1;
            const wantX = hit.cx + dir * ((bit.bw + hit.bw) * 0.5 + 4.5 * fs);
            const clampedX = clamp(wantX, bit.bw * 0.5 + 8, this.width - bit.bw * 0.5 - 8);
            const altX = clamp(hit.cx - dir * ((bit.bw + hit.bw) * 0.5 + 4.5 * fs), bit.bw * 0.5 + 8, this.width - bit.bw * 0.5 - 8);
            if (Math.abs(clampedX - bit.cx) > 6 && Math.abs(clampedX - hit.cx) >= (bit.bw + hit.bw) * 0.45) {
              bit.cx = clampedX;
            } else if (Math.abs(altX - bit.cx) > 6 && Math.abs(altX - hit.cx) >= (bit.bw + hit.bw) * 0.45) {
              bit.cx = altX;
            } else {
              bit.cy = Math.max(minTopY, nextY);
            }
          }
          tries++;
        }
        placedAll.push(bit);
        bubbleItems.push(bit);
      }

      // Draw Locked Name Pills first (back-to-front), then Comic Speech/Thought Bubbles cleanly on top!
      placedNames.reverse();
      for (const it of placedNames) {
        if (it.hideNamePill) continue;
        const { c, info, hp, hr, isF, isReady, kind, bw, bh, txt, pctStr, nameW, stepW, col, textCol, cx, cy, origY } = it;
        const ci = safeModIdx(c.color_index, PALETTES.length);
        ctx.save();
        if (origY - cy > 10 * fs) {
          ctx.strokeStyle = col;
          ctx.globalAlpha = this.transparentBg ? 1.0 : 0.48;
          ctx.lineWidth = Math.max(1.0, fs);
          ctx.beginPath();
          ctx.moveTo(hp.sx, cy + bh * 0.5);
          ctx.lineTo(hp.sx, hp.sy - hr * 1.05);
          ctx.stroke();
          ctx.globalAlpha = 1.0;
        }
        // Soft drop shadow in Web Preview & OBS RGBA mode (disabled under Win32 chroma-key!)
        if (!this.transparentBg) {
          ctx.shadowColor = this.isDark ? "rgba(2,6,23,0.45)" : "rgba(15,23,42,0.16)";
          ctx.shadowBlur = 5 * fs;
          ctx.shadowOffsetY = 1.5 * fs;
        }
        if (kind === "focus_or_ready") {
          const hasRealPct = c.progress_pct !== null && c.progress_pct !== undefined && c.progress_pct > 0.001;
          const tallOff = TALL_SCRIPT_RE.test(txt) ? 1.6 * fs : 0;
          ctx.font = `600 ${(9.4 * fs).toFixed(1)}px ${UI_FONT}`;
          ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.92)") : "#ffffff";
          ctx.strokeStyle = col; ctx.lineWidth = (isF ? 1.45 : 1.15) * Math.min(1.35, fs);
          ctx.beginPath(); ctx.roundRect(cx - bw / 2, cy - bh / 2, bw, bh, 7 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          const rowY = isReady ? cy : (cy - bh / 2 + 9.4 * fs + tallOff);
          ctx.fillStyle = col; ctx.beginPath(); ctx.arc(cx - bw / 2 + 6.5 * fs, rowY, 2.5 * fs, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = this.isDark ? "#f8fafc" : "#0f172a"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
          ctx.fillText(txt, cx - bw / 2 + 12 * fs, rowY + 0.2 * fs, Math.max(20, bw - 18 * fs));
          if (!isReady) {
            const rightReserve = hasRealPct ? 36 * fs : Math.max(36 * fs, (stepW || 0) + 16 * fs);
            const bx = cx - bw / 2 + 6.5 * fs, by = cy - bh / 2 + 19.2 * fs + tallOff, barW = Math.max(12, bw - rightReserve), barH = 4 * fs;
            ctx.fillStyle = this.isDark ? "rgba(148,163,184,0.22)" : "rgba(100,116,139,0.22)";
            ctx.beginPath(); ctx.roundRect(bx, by, barW, barH, 2 * fs); ctx.fill();
            if (hasRealPct) {
              ctx.fillStyle = col; ctx.beginPath(); ctx.roundRect(bx, by, Math.max(3, barW * c.progress_pct), barH, 2 * fs); ctx.fill();
              ctx.fillStyle = textCol;
              ctx.font = `700 ${(7.8 * fs).toFixed(1)}px ui-monospace, monospace`; ctx.textAlign = "right";
              ctx.fillText(`${Math.round(c.progress_pct * 100)}%`, cx + bw / 2 - 5 * fs, by + 2.5 * fs);
            } else {
              const pos = ((Math.sin(this.simTime * 3.2 + ci) + 1) * 0.5) * 0.65;
              ctx.fillStyle = col; ctx.beginPath(); ctx.roundRect(bx + barW * pos, by, barW * 0.35, barH, 2 * fs); ctx.fill();
              const elSec = c.turn_started_at ? Math.max(0, Math.floor(Date.now() / 1000 - c.turn_started_at)) : 0;
              const elTxt = fmtElapsed(elSec);
              const stepLabel = c.turn_steps > 0 ? `s${c.turn_steps}·${elTxt}` : elTxt;
              ctx.fillStyle = this.isDark ? "#94a3b8" : "#475569"; ctx.font = `600 ${(7.2 * fs).toFixed(1)}px ui-monospace, monospace`; ctx.textAlign = "right";
              ctx.fillText(stepLabel, cx + bw / 2 - 4.5 * fs, by + 2.5 * fs);
            }
          }
        } else if (kind === "lounge") {
          ctx.globalAlpha = this.transparentBg ? 1.0 : ((it.hT || 0) > 0.15 ? 0.94 : 0.72);
          ctx.fillStyle = this.isDark ? (this.transparentBg ? "#131c2e" : "rgba(15,23,42,0.80)") : "#f1f5f9";
          ctx.strokeStyle = this.transparentBg ? ((it.hT || 0) > 0.15 ? "#64748b" : "#334155") : col; ctx.lineWidth = Math.max(0.95, fs);
          ctx.beginPath(); ctx.roundRect(cx - bw / 2, cy - bh / 2, bw, bh, 7 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          ctx.fillStyle = this.isDark ? ((it.hT || 0) > 0.15 ? "#e2e8f0" : "#94a3b8") : "#475569";
          ctx.font = `600 ${(8.4 * fs).toFixed(1)}px ${UI_FONT}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.fillText(txt, cx, cy + 0.5 * fs, Math.max(20, bw - 10 * fs));
        } else if (kind === "slim") {
          ctx.globalAlpha = this.transparentBg ? 1.0 : 0.94;
          ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.88)") : "#ffffff";
          ctx.strokeStyle = info.color; ctx.lineWidth = 1.05 * Math.min(1.3, fs);
          ctx.beginPath(); ctx.roundRect(cx - bw / 2, cy - bh / 2, bw, bh, 7 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          ctx.fillStyle = info.color; ctx.beginPath(); ctx.arc(cx - bw / 2 + 6.5 * fs, cy, 2.4 * fs, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = this.isDark ? "#e2e8f0" : "#0f172a";
          ctx.font = `600 ${(8.8 * fs).toFixed(1)}px ${UI_FONT}`; ctx.textAlign = "left"; ctx.textBaseline = "middle";
          ctx.fillText(c.name, cx - bw / 2 + 12 * fs, cy + 0.5 * fs, Math.max(20, nameW));
          if (pctStr) {
            ctx.fillStyle = textCol;
            ctx.font = `700 ${(7.8 * fs).toFixed(1)}px ui-monospace, monospace`;
            ctx.fillText(pctStr, cx - bw / 2 + 12 * fs + nameW, cy + 0.5 * fs);
          }
        } else if (kind === "sub_slim") {
          ctx.globalAlpha = this.transparentBg ? 1.0 : 0.88;
          ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15,23,42,0.84)") : "#ffffff";
          ctx.strokeStyle = info.color; ctx.lineWidth = 0.95 * Math.min(1.25, fs);
          ctx.beginPath(); ctx.roundRect(cx - bw / 2, cy - bh / 2, bw, bh, 6 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          ctx.fillStyle = this.isDark ? "#cbd5e1" : "#334155";
          ctx.font = `600 ${(8.0 * fs).toFixed(1)}px ${UI_FONT}`; ctx.textAlign = "center"; ctx.textBaseline = "middle";
          ctx.fillText(c.name, cx, cy + 0.4 * fs, Math.max(20, bw - 8 * fs));
        }
        ctx.restore();
      }

      // Draw Comic Speech Bubbles (pointer tail ▾) & Thought Clouds (floating dots ● •) ABOVE locked names!
      for (const b of bubbleItems) {
        const { bKind, bw, bh, txt, col, cx, cy, alpha, popIn, tailX, ownerY } = b;
        if (this.transparentBg ? alpha <= 0.16 : alpha <= 0.03) continue;
        // Subtle dashed tether when collision avoidance displaced a bubble far from its owner so attribution stays 100% clear!
        if (ownerY - (cy + bh * 0.5) > 24 * fs || Math.abs(cx - tailX) > bw * 0.42) {
          ctx.save();
          ctx.strokeStyle = bKind === "thought" ? (this.isDark ? "#38bdf8" : "#0284c7") : col;
          ctx.globalAlpha = this.transparentBg ? 0.85 : (0.42 * alpha);
          ctx.lineWidth = Math.max(1.0, fs * 0.9);
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          ctx.moveTo(cx + clamp(tailX - cx, -bw * 0.34, bw * 0.34), cy + bh * 0.5 + 3 * fs);
          ctx.lineTo(tailX, Math.max(cy + bh * 0.5 + 6, ownerY - 2));
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.restore();
        }
        ctx.save();
        ctx.globalAlpha = this.transparentBg ? 1.0 : alpha;
        const sc = this.transparentBg ? (0.76 + 0.24 * alpha) : (0.86 + 0.14 * popIn);
        ctx.translate(cx, cy);
        ctx.scale(sc, sc);
        const tx = clamp(tailX - cx, -bw * 0.34, bw * 0.34);
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        if (!this.transparentBg) {
          ctx.shadowColor = this.isDark ? "rgba(2,6,23,0.42)" : "rgba(15,23,42,0.16)";
          ctx.shadowBlur = 6 * fs;
          ctx.shadowOffsetY = 2 * fs;
        }

        // Cohesive crisp light-card speech/thought bubbles in BOTH Dark & Light themes (zero harsh black boxes in Light Mode!)
        if (bKind === "thought") {
          const fillCol = this.isDark
            ? (this.transparentBg ? "#f0f9ff" : "rgba(240,249,255,0.96)")
            : (this.transparentBg ? "#e0f2fe" : "rgba(240,249,255,0.98)");
          ctx.fillStyle = fillCol;
          ctx.strokeStyle = this.isDark ? "#38bdf8" : "#0284c7";
          ctx.lineWidth = 1.2 * Math.min(1.3, fs);
          ctx.beginPath(); ctx.roundRect(-bw / 2, -bh / 2, bw, bh, 8.5 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          ctx.fillStyle = fillCol;
          ctx.beginPath(); ctx.arc(tx, bh / 2 + 2.4 * fs, 2.2 * fs, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          ctx.beginPath(); ctx.arc(tx * 0.75, bh / 2 + 5.6 * fs, 1.35 * fs, 0, Math.PI * 2); ctx.fill();
        } else {
          const fillCol = this.transparentBg ? "#ffffff" : "rgba(255,255,255,0.97)";
          ctx.fillStyle = fillCol;
          ctx.strokeStyle = this.isDark ? col : "#0f172a";
          ctx.lineWidth = 1.25 * Math.min(1.3, fs);
          ctx.beginPath(); ctx.roundRect(-bw / 2, -bh / 2, bw, bh, 8 * fs); ctx.fill(); ctx.stroke();
          ctx.shadowColor = "transparent";
          // Seamless pointer tail with round join
          ctx.beginPath();
          ctx.moveTo(tx - 3.6 * fs, bh / 2 - 1.2);
          ctx.lineTo(tx, bh / 2 + 4.4 * fs);
          ctx.lineTo(tx + 3.6 * fs, bh / 2 - 1.2);
          ctx.closePath();
          ctx.fill();
          ctx.beginPath();
          ctx.moveTo(tx - 3.6 * fs, bh / 2 - 0.2);
          ctx.lineTo(tx, bh / 2 + 4.4 * fs);
          ctx.lineTo(tx + 3.6 * fs, bh / 2 - 0.2);
          ctx.stroke();
        }

        ctx.shadowColor = "transparent";
        ctx.font = `600 ${(9.6 * fs).toFixed(1)}px ${UI_FONT}`;
        ctx.fillStyle = "#0f172a";
        ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(txt, 0, 0.5 * fs);
        ctx.restore();
      }
    },

    _drawExpandedHoverCard() {
      if (!this.expandedId || this._expandT <= (this.transparentBg ? 0.14 : 0.04)) return;
      const anchor = this._hoverAnchors.get(this.expandedId);
      if (!anchor) return;
      const ctx = this.ctx;
      const fs = this._hudScale();
      const { c, sx, sy, isReady, isLounging, idleMood, info } = anchor;
      const ci = safeModIdx(c.color_index, PALETTES.length);
      const t = easeOut(this._expandT);
      const col = isReady ? (isLounging ? "#64748b" : "#34d399") : info.color;
      const textCol = isReady ? (isLounging ? "#64748b" : (this.isDark ? "#34d399" : "#047857")) : (this.isDark ? info.color : (info.lightColor || info.color));
      const title = (isReady ? (isLounging ? (idleMood === "snooze" ? "💤 " : "☕ ") : "✓ ") : "") + (c.full_name || c.name || this._tr("stage.session", "Session"));
      const subBits = [];
      const actKey = isReady ? "idle" : (c.activity || "coding");
      const actTag = this._tr(`act.${actKey}`, info.tag);
      if (!isReady && actTag) subBits.push(actTag);
      if (c.project && c.project.toLowerCase() !== String(actTag || "").toLowerCase() && c.project.toLowerCase() !== "local ai") {
        subBits.push(c.project);
      }
      if (isReady) {
        subBits.push(isLounging
          ? this._tr("stage.lounge_sub", "Resting in lounge · Click to focus")
          : this._tr("stage.done_sub", "Done · Click to ack & rest"));
      } else if (c.detail) {
        const locDet = global.IdleCrewsI18n
          ? global.IdleCrewsI18n.localizeDetail(this.lang || "en", c.detail)
          : c.detail;
        const normDet = String(locDet || "").replace(/^[\p{Extended_Pictographic}\uFE0E\uFE0F\u200D\s]+/u, "").replace(/…$/, "").trim();
        const normTag = String(actTag || "").trim();
        if (normDet && normDet.toLowerCase() !== normTag.toLowerCase()) {
          subBits.push(locDet);
        }
      }
      if (c.context_tokens > 0) {
        const k = c.context_tokens >= 1000000
          ? `${(c.context_tokens / 1000000).toFixed(1)}M`
          : (c.context_tokens >= 1000 ? `${Math.round(c.context_tokens / 1000)}k` : `${Math.round(c.context_tokens)}`);
        subBits.push(`${this._tr("stage.ctx", "Ctx")} ${k}`);
      }
      const subLine = subBits.join(" · ") || (isReady ? this._tr("stage.hub_ready", "Ready at Center HUB") : actTag);
      const tallScript = TALL_SCRIPT_RE.test(title) || TALL_SCRIPT_RE.test(subLine);

      ctx.save();
      ctx.globalAlpha = this.transparentBg ? 1.0 : t;
      ctx.font = `700 ${(11 * fs).toFixed(1)}px ${UI_FONT}`;
      const wTitle = ctx.measureText(title).width;
      ctx.font = `500 ${(9.5 * fs).toFixed(1)}px ${UI_FONT}`;
      const wSub = ctx.measureText(subLine).width;

      const bw = Math.min(this.width - 20, Math.max(140 * fs, Math.max(wTitle, wSub) + 28 * fs));
      const bh = ((isReady ? 43 : 56) + (tallScript ? 5 : 0)) * fs;
      const cx = clamp(sx, bw * 0.5 + 10, this.width - bw * 0.5 - 10);
      const cy = clamp(sy - bh * 0.52 - 4, bh * 0.5 + 8, this.height - bh * 0.5 - 10);

      const sc = this.transparentBg ? (0.82 + 0.18 * t) : (0.90 + 0.10 * t);
      ctx.translate(cx, cy);
      ctx.scale(sc, sc);
      if (!this.transparentBg) {
        ctx.shadowColor = this.isDark ? "rgba(2,6,23,0.52)" : "rgba(15,23,42,0.18)";
        ctx.shadowBlur = 10 * fs;
        ctx.shadowOffsetY = 3 * fs;
      }

      ctx.fillStyle = this.isDark ? (this.transparentBg ? "#0f172a" : "rgba(15, 23, 42, 0.95)") : "#ffffff";
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.6 * Math.min(1.3, fs);
      ctx.beginPath();
      ctx.roundRect(-bw / 2, -bh / 2, bw, bh, 9 * fs);
      ctx.fill();
      ctx.stroke();
      ctx.shadowColor = "transparent";

      const titleY = -bh / 2 + (tallScript ? 15.5 : 14.5) * fs;
      const subY = -bh / 2 + (tallScript ? 33.5 : 31) * fs;

      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(-bw / 2 + 10 * fs, titleY - 0.5 * fs, 3.2 * fs, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = this.isDark ? "#f8fafc" : "#0f172a";
      ctx.font = `700 ${(11 * fs).toFixed(1)}px ${UI_FONT}`;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(title, -bw / 2 + 18 * fs, titleY, bw - 26 * fs);

      ctx.fillStyle = this.isDark ? "#94a3b8" : "#475569";
      ctx.font = `500 ${(9.5 * fs).toFixed(1)}px ${UI_FONT}`;
      ctx.fillText(subLine, -bw / 2 + 10 * fs, subY, bw - 20 * fs);

      if (!isReady) {
        const hasPct = c.progress_pct !== null && c.progress_pct !== undefined && c.progress_pct > 0.001;
        let rightTxt = "";
        if (hasPct) {
          rightTxt = `${Math.round(c.progress_pct * 100)}%`;
          ctx.font = `700 ${(8.5 * fs).toFixed(1)}px ui-monospace, monospace`;
        } else {
          const elSec = c.turn_started_at ? Math.max(0, Math.floor(Date.now() / 1000 - c.turn_started_at)) : 0;
          const elTxt = fmtElapsed(elSec);
          rightTxt = c.turn_steps > 0 ? `s${c.turn_steps}·${elTxt}` : elTxt;
          ctx.font = `600 ${(8 * fs).toFixed(1)}px ui-monospace, monospace`;
        }
        const rightW = Math.ceil(ctx.measureText(rightTxt).width);
        const bx = -bw / 2 + 10 * fs, by = -bh / 2 + (tallScript ? 47.5 : 43.5) * fs;
        const barW = Math.max(16, bw - rightW - 28 * fs), barH = 4.5 * fs;
        ctx.fillStyle = this.isDark ? "rgba(148,163,184,0.22)" : "rgba(100,116,139,0.22)";
        ctx.beginPath(); ctx.roundRect(bx, by, barW, barH, 2.2 * fs); ctx.fill();
        if (hasPct) {
          ctx.fillStyle = col;
          ctx.beginPath(); ctx.roundRect(bx, by, Math.max(4, barW * clamp(c.progress_pct, 0, 1)), barH, 2.2 * fs); ctx.fill();
          ctx.fillStyle = textCol;
          ctx.font = `700 ${(8.5 * fs).toFixed(1)}px ui-monospace, monospace`; ctx.textAlign = "right";
          ctx.fillText(rightTxt, bw / 2 - 10 * fs, by + 2.5 * fs);
        } else {
          const pos = ((Math.sin(this.simTime * 3.2 + ci) + 1) * 0.5) * 0.65;
          ctx.fillStyle = col;
          ctx.beginPath(); ctx.roundRect(bx + barW * pos, by, barW * 0.35, barH, 2.2 * fs); ctx.fill();
          ctx.fillStyle = this.isDark ? "#94a3b8" : "#475569"; ctx.font = `600 ${(8 * fs).toFixed(1)}px ui-monospace, monospace`; ctx.textAlign = "right";
          ctx.fillText(rightTxt, bw / 2 - 10 * fs, by + 2.5 * fs);
        }
      }
      ctx.restore();
    },
  };

  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
  global.IdleCrewsStageModules.labelsUi = LabelsUiModule;
})(window);
