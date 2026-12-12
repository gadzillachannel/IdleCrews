/**
 * IdleCrews Core 3D Stage Engine (Modular Orchestrator)
 *
 * Rendering & cosmetic modules live cleanly under `ui/stage/`:
 *   - `ui/stage/primitives.js`    : Math/shape helpers + `window.IdleCrewsRegistry` extension API
 *   - `ui/stage/world_scenery.js` : Stage floor, islands, sofas, stations & planted 3D props (flags/banners)
 *   - `ui/stage/holo_fx.js`       : Ground work auras, sparks & 3D floating hologram work screens
 *   - `ui/stage/crew_poses.js`    : Style/wardrobe resolver + 2-segment pose kinematics
 *   - `ui/stage/crew_renderer.js` : Modular 3D character renderer (legs, torso/outfits, back, arms, props, head)
 *   - `ui/stage/labels_ui.js`     : Name pills, speech/thought bubbles & hover cards
 *
 * Zero WebGL / zero bundler / zero external dependencies (~1.1-1.7 ms/frame at 30 fps).
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  if (!P) {
    throw new Error("IdleCrewsStage requires ui/stage/primitives.js to be loaded first.");
  }
  const {
    PALETTES, AVATAR_THEMES,
    safeModIdx, clamp, lerp, lerpAngle, easeOut, hashStr, trimLabel,
  } = P;

  class IdleCrewsStage {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.isDark = opts.darkTheme !== false;
      this.transparentBg = Boolean(opts.transparentBg);
      this.isOverlay = Boolean(opts.isOverlay);
      this.targetFps = clamp(Number(opts.targetFps) || 30, 15, 60);
      this.autoOrbit = opts.autoOrbit !== false;
      this.autoDim = opts.autoDim !== false;
      this.avatarTheme = AVATAR_THEMES.includes(opts.avatarTheme) ? opts.avatarTheme : "smart_mix";
      this.outfitMode = (opts.outfitMode === "random") ? "random" : "topic";
      this.wardrobeSeed = Number.isFinite(Number(opts.wardrobeSeed)) ? Math.max(0, Math.floor(Number(opts.wardrobeSeed))) : 0;
      this.privacyMode = "safe";
      this.onFocusChange = opts.onFocusChange || null;
      this.onDoubleClickCrew = opts.onDoubleClickCrew || null;

      this.crews = [];
      this.visuals = new Map();
      this.seenPulses = new Set();
      this.beams = [];
      this.pings = [];
      this.archiveGhost = { active: 0, target: 0, reveal: 0, linger: 0, label: "Past Log" };
      this.localAiStation = { active: 0, target: 0, reveal: 0, linger: 0, label: "Local AI" };
      this.webStation = { active: 0, target: 0, reveal: 0, linger: 0, label: "Web" };
      this._standaloneLocalAi = [];
      this._hasInitialState = false;

      this.focusedId = null;
      this._lastUserInputSeen = new Map();
      this._ackedFinishTs = new Map();  // session_id -> updated_at when user clicked/acked finished crew
      this._downHitId = null;
      this.onAcknowledgeCrew = opts.onAcknowledgeCrew || null;

      this.floorR = 4.25;
      this.tableR = 0.78;
      this.centerStandR = 1.28;
      this.workRingR = 2.72;
      this.loungeRingR = 3.22;
      this.subRingR = 3.65;
      this.loungeZoneReveal = 0;
      this._loungeRugHalfW = 1.48;
      this._loungeRugHalfZ = 1.06;
      this._loungeRugCenterZ = 2.55;
      this.loungeCenter = { x: 0, z: 2.55 };
      this.loungeTablePos = { x: 0, z: 2.99 };
      this.loungeLampPos = { x: 1.42, z: 1.92 };
      this.loungeSlots = [];
      this.archivePos = { x: Math.cos(Math.PI * 0.005) * 3.69, z: Math.sin(Math.PI * 0.005) * 3.69 };
      this.webPos = { x: Math.cos(Math.PI * 0.14) * 3.65, z: Math.sin(Math.PI * 0.14) * 3.65 };
      this.localAiPos = { x: Math.cos(Math.PI * 0.86) * 3.65, z: Math.sin(Math.PI * 0.86) * 3.65 };

      this.camYaw = Number.isFinite(opts.initYaw) ? opts.initYaw : 0;
      this.targetYaw = this.camYaw;
      this.camPitch = Number.isFinite(opts.initPitch) ? clamp(opts.initPitch, 0.32, 1.35) : 0.74;
      this.targetPitch = this.camPitch;
      this.camDist = Number.isFinite(opts.initZoom) ? clamp(opts.initZoom, 7.5, 22.0) : 12.8;
      this.targetDist = this.camDist;
      this._userZoomed = Number.isFinite(opts.initZoom);
      this._lockedInitYaw = Number.isFinite(opts.initYaw);
      this._lastLayoutTier = -1;

      this.dragging = false;
      this._computeLayout();
      this.dragX = 0;
      this.dragY = 0;
      this.dragMoved = false;
      this.pointer = { x: -999, y: -999 };
      this.hitBoxes = [];
      this.hoveredId = null;
      this._hoverCandidateId = null;
      this._hoverDwellSec = 0;
      this.expandedId = null;
      this._expandT = 0;
      this._hoverAnchors = new Map();
      this._labelQueue = [];

      this.width = 640;
      this.height = 360;
      this._cachedW = 0;
      this._cachedH = 0;
      this._sizeDirty = true;
      this.dpr = 1;
      this.diskBounds = { left: 80, right: 560, top: 60, bottom: 320 };
      this.simTime = 0;
      this.lang = "en";
      this.fpsEma = 30;
      this.drawMsEma = 0.3;
      this.lastPrims = 0;
      this._bounceSquash = 0;
      this._bounceSquashV = 0;
      this._bounceTilt = 0;
      this._bounceTiltV = 0;
      this._lastTs = performance.now();
      this._running = false;
      this._rafId = 0;
      this._resizeObs = null;

      if (typeof ResizeObserver !== "undefined" && this.canvas) {
        try {
          this._resizeObs = new ResizeObserver(() => { this._sizeDirty = true; });
          this._resizeObs.observe(this.canvas);
        } catch (_) {}
      }
      if (typeof window !== "undefined" && window.addEventListener) {
        this._onWinResize = () => { this._sizeDirty = true; };
        window.addEventListener("resize", this._onWinResize);
      }

      this._bindPointer();
    }

    _bindPointer() {
      const c = this.canvas;
      this._activePointers = new Map();
      this._primaryPointerId = null;
      this._pinchDist = 0;

      const _pairDist = () => {
        const pts = Array.from(this._activePointers.values());
        if (pts.length < 2) return 0;
        return Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      };

      c.addEventListener("pointerdown", (e) => {
        // Left-drag / touch orbits camera; in desktop overlay mode Shift+Left-Drag moves the window directly!
        if (e.button !== 0 || ((this.isOverlay || this.transparentBg) && e.shiftKey)) return;
        this._activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        try { c.setPointerCapture(e.pointerId); } catch (_) {}

        if (this._activePointers.size >= 2) {
          // 2-finger pinch-to-zoom: cancel single-finger orbit cleanly (zero whip-spin!)
          this.dragging = false;
          this.dragMoved = true;
          this._downHitId = null;
          this._primaryPointerId = null;
          this._pinchDist = _pairDist();
          return;
        }

        const r = c.getBoundingClientRect();
        const px = e.clientX - r.left, py = e.clientY - r.top;
        this._primaryPointerId = e.pointerId;
        this.dragging = true;
        this.dragMoved = false;
        this.dragX = e.clientX;
        this.dragY = e.clientY;

        const hit = this._hitTest(px, py);
        this._downHitId = hit ? hit.id : null;
      });

      c.addEventListener("dblclick", (e) => {
        if (!this.onDoubleClickCrew) return;
        const r = c.getBoundingClientRect();
        const hit = this._hitTest(e.clientX - r.left, e.clientY - r.top);
        if (hit) this.onDoubleClickCrew(hit.crew);
      });

      c.addEventListener("pointermove", (e) => {
        const r = c.getBoundingClientRect();
        if (this._activePointers.has(e.pointerId)) {
          this._activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }
        if (this._activePointers.size >= 2) {
          const d = _pairDist();
          if (this._pinchDist > 8 && d > 8) {
            this._userZoomed = true;
            const ratio = clamp(this._pinchDist / d, 0.75, 1.35);
            this.targetDist = clamp(this.targetDist * ratio, 7.0, 19.5);
          }
          this._pinchDist = d;
          return;
        }
        this.pointer.x = e.clientX - r.left;
        this.pointer.y = e.clientY - r.top;
        if (this.dragging && e.pointerId === this._primaryPointerId) {
          if (e.pointerType === "mouse" && typeof e.buttons === "number" && (e.buttons & 1) === 0) {
            this.dragging = false;
            this._downHitId = null;
            this._primaryPointerId = null;
            this._activePointers.delete(e.pointerId);
            return;
          }
          const dx = e.clientX - this.dragX, dy = e.clientY - this.dragY;
          if (Math.abs(dx) + Math.abs(dy) > 3) this.dragMoved = true;
          this.targetYaw -= dx * 0.008;
          this.targetPitch = clamp(this.targetPitch + dy * 0.006, 0.28, 1.25);
          this.dragX = e.clientX;
          this.dragY = e.clientY;
        }
      });

      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        this._userZoomed = true;
        // Normalize Firefox DOM_DELTA_LINE (1) and DOM_DELTA_PAGE (2) to pixel equivalents!
        const dy = e.deltaMode === 1 ? e.deltaY * 18 : (e.deltaMode === 2 ? e.deltaY * 240 : e.deltaY);
        this.targetDist = clamp(this.targetDist + dy * 0.007, 7.0, 19.5);
      }, { passive: false });

      const _releasePointer = (e, allowClick) => {
        const wasPrimary = (e.pointerId === this._primaryPointerId);
        const wasClick = allowClick && wasPrimary && this.dragging && !this.dragMoved && this._downHitId;
        this._activePointers.delete(e.pointerId);
        this._pinchDist = this._activePointers.size >= 2 ? _pairDist() : 0;

        if (this._activePointers.size === 1) {
          // One finger remains after 2-finger pinch -> anchor smoothly to remaining finger without whip-spin!
          const [remId, remPt] = this._activePointers.entries().next().value;
          this._primaryPointerId = remId;
          this.dragging = true;
          this.dragMoved = true;
          this.dragX = remPt.x;
          this.dragY = remPt.y;
          this._downHitId = null;
          return;
        }
        if (this._activePointers.size > 1) {
          this.dragging = false;
          this._downHitId = null;
          this._primaryPointerId = null;
          return;
        }

        this.dragging = false;
        this._primaryPointerId = null;
        if (wasClick) {
          const r = c.getBoundingClientRect();
          const hit = this._hitTest(e.clientX - r.left, e.clientY - r.top);
          if (hit && hit.id === this._downHitId) {
            if (!hit.crew.is_subagent) {
              const ackAction = this.acknowledgeCrew(hit.crew.id);
              this.focusCaptain(hit.crew.id, !ackAction, ackAction, true);
              const hv = this.visuals.get(hit.crew.id);
              if (hv && hit.crew.zone === "working") hv.hopT = Math.max(hv.hopT || 0, 0.40);
            } else {
              // Playful tap reaction for subagents too!
              const sv = this.visuals.get(hit.crew.id);
              if (sv) {
                sv.hopT = Math.max(sv.hopT || 0, 0.52);
                this._say(sv, "🫡", "speech", 1.35);
              }
            }
          }
        }
        this._downHitId = null;
      };

      c.addEventListener("pointerup", (e) => _releasePointer(e, true));
      c.addEventListener("pointercancel", (e) => _releasePointer(e, false));
      c.addEventListener("lostpointercapture", (e) => _releasePointer(e, false));
      c.addEventListener("pointerleave", () => {
        if (!this.dragging && this._activePointers.size === 0) { this.pointer.x = -999; this.pointer.y = -999; }
      });
    }

    _hitTest(px, py) {
      if (px < -100 || py < -100) return null;
      // 1. Exact rendered name-pill match (topmost front-to-back wins cleanly!)
      for (let i = this.hitBoxes.length - 1; i >= 0; i--) {
        const hb = this.hitBoxes[i];
        const lb = hb.labelBox;
        if (lb && px >= lb.x0 && px <= lb.x1 && py >= lb.y0 && py <= lb.y1) return hb;
      }
      // 2. Body hit-test: tie-break overlapping neighbors by closest Euclidean center so adjacent crews NEVER hijack clicks!
      let best = null;
      let bestDist = Infinity;
      for (let i = this.hitBoxes.length - 1; i >= 0; i--) {
        const hb = this.hitBoxes[i];
        const d = Math.hypot(px - hb.x, py - hb.y);
        const pb = hb.pillBox;
        const inBody = (d <= hb.r) || Boolean(pb && px >= pb.x0 && px <= pb.x1 && py >= pb.y0 && py <= pb.y1);
        if (inBody && d < bestDist) {
          bestDist = d;
          best = hb;
        }
      }
      return best;
    }

    setExternalPointer(x, y, inside) {
      if (inside) {
        this.pointer.x = x;
        this.pointer.y = y;
      } else {
        this.pointer.x = -999;
        this.pointer.y = -999;
      }
    }

    setTheme(isDark) { this.isDark = Boolean(isDark); }
    setAutoOrbit(on) { this.autoOrbit = Boolean(on); }
    setAutoDim(on) { this.autoDim = Boolean(on); }

    focusCaptain(id, hop = false, ackAction = null, userInitiated = false) {
      this.focusedId = id;
      const cap = this.crews.find((c) => c.id === id && !c.is_subagent);
      const v = this.visuals.get(id);
      if (cap) {
        if (this._isLounging(cap, v)) {
          // Lounging crews sit in the Front Communal Lounge facing forward toward viewer —
          // frame their seat cleanly instead of spinning 180° behind sofa backrests!
          const lh = this._getLoungeSpot(cap);
          this.targetYaw = clamp(Math.atan2(lh.x, 7.5), -0.28, 0.28);
        } else if (typeof cap._angle === "number") {
          this.targetYaw = -Math.PI * 0.5 - cap._angle;
        }
      }
      if (v && hop) v.hopT = 0.6;
      if (userInitiated && this.onFocusChange) this.onFocusChange(id, ackAction);
    }

    _pickFreeLoungeSlot(excludeId = null) {
      const used = new Set();
      for (const oc of this.crews) {
        if (oc.is_subagent || oc.id === excludeId) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov) continue;
        if ((ov.inLounge || (ov.loungeReveal || 0) > 0.02) && typeof ov.loungeSlot === "number" && ov.loungeSlot >= 0) {
          used.add(ov.loungeSlot);
        }
      }
      let idx = 0;
      while (used.has(idx)) idx++;
      return idx;
    }

    _ensureLoungeSlot(c, v = null) {
      const vis = v || (c ? this.visuals.get(c.id) : null);
      if (!c || !vis || c.is_subagent) return 0;
      const maxSlots = (this.loungeSlots && this.loungeSlots.length) ? this.loungeSlots.length : 9;
      if (typeof vis.loungeSlot === "number" && vis.loungeSlot >= 0) {
        let takenByOther = false;
        for (const oc of this.crews) {
          if (oc.is_subagent || oc.id === c.id) continue;
          const ov = this.visuals.get(oc.id);
          if (ov && (ov.inLounge || (ov.loungeReveal || 0) > 0.02) && ov.loungeSlot === vis.loungeSlot) {
            takenByOther = true;
            break;
          }
        }
        // Re-compact overflow slots back into primary seats if earlier seats freed up!
        if (!takenByOther && vis.loungeSlot < maxSlots) return vis.loungeSlot;
      }
      vis.loungeSlot = this._pickFreeLoungeSlot(c.id);
      return vis.loungeSlot;
    }

    _cancelPulseState(v) {
      if (!v) return;
      v.pulseWalk = false;
      v.visitingPeerId = null;
      v.archiveVisit = false;
      v.timer = 0;
      v.afterTimer = null;
      v.carrying = null;
    }

    _segHitsCircle(ax, az, bx, bz, cx, cz, r) {
      const dx = bx - ax, dz = bz - az;
      const l2 = dx * dx + dz * dz;
      if (l2 < 1e-6) return Math.hypot(ax - cx, az - cz) < r;
      const t = clamp(((cx - ax) * dx + (cz - az) * dz) / l2, 0, 1);
      const px = ax + t * dx, pz = az + t * dz;
      return Math.hypot(px - cx, pz - cz) < r;
    }

    _clampStagePoint(x, z, margin = 0.22) {
      const lim = Math.max(1.4, this.floorR - margin);
      const r = Math.hypot(x, z);
      if (r > lim && r > 1e-6) {
        return { x: (x / r) * lim, z: (z / r) * lim };
      }
      return { x, z };
    }

    _collectLoungeObstacles(excludeId = null, crewR = 0.25) {
      const obs = [];
      const anyLounge = (this.loungeZoneReveal || 0) > 0.15 || this.crews.some((oc) => {
        if (oc.is_subagent || oc.id === excludeId) return false;
        const ov = this.visuals.get(oc.id);
        return ov && (ov.inLounge || (ov.loungeReveal || 0) > 0.22);
      });
      if (anyLounge && this.loungeTablePos) {
        obs.push({ x: this.loungeTablePos.x, z: this.loungeTablePos.z, r: 0.33 + crewR, isTable: true });
      }
      for (const oc of this.crews) {
        if (oc.is_subagent || oc.id === excludeId) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov || (!ov.inLounge && (ov.loungeReveal || 0) <= 0.22)) continue;
        const olh = this._getLoungeSpot(oc);
        obs.push({ x: olh.x, z: olh.z, r: 0.34 + crewR, isTable: false });
      }
      return obs;
    }

    _scanLoungeSideBounds(side, excludeId = null) {
      const zBase = this.loungeZBase || (this.floorR * (this.floorR >= 4.6 ? 0.445 : 0.485));
      let backOuterX = 0;
      let frontOuterOcc = false;
      for (const oc of this.crews) {
        if (oc.is_subagent || oc.id === excludeId) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov || (!ov.inLounge && (ov.loungeReveal || 0) <= 0.22)) continue;
        const olh = this._getLoungeSpot(oc);
        if (olh.x * side > 0.2) {
          if (olh.z < zBase + 0.9) {
            backOuterX = Math.max(backOuterX, Math.abs(olh.x));
          } else if (Math.abs(olh.x) > 1.6) {
            frontOuterOcc = true;
          }
        }
      }
      return { zBase, backOuterX, frontOuterOcc };
    }

    _buildLoungeApproachWaypoints(v, lh, crewId = null) {
      // Approach our armchair from the FRONT without ever clipping backrests, coffee table, or crowded lounge rows!
      // When other lounge chairs block the straight line, walk gracefully around the outer flank & front promenade.
      const fwdX = Math.sin(lh.facing), fwdZ = Math.cos(lh.facing);
      const crewR = 0.25;
      const obs = this._collectLoungeObstacles(crewId, crewR);
      let fx = lh.x + fwdX * 0.56;
      let fz = lh.z + fwdZ * 0.56;
      const tbl = this.loungeTablePos;
      const tRad = 0.33 + crewR;
      if (tbl && Math.hypot(fx - tbl.x, fz - tbl.z) < tRad + 0.08) {
        const side0 = (lh.x > 0.05 || (Math.abs(lh.x) <= 0.05 && v.x >= 0)) ? 1 : -1;
        fx = lh.x + side0 * 0.66;
        fz = lh.z + 0.52;
      }
      const fp = this._clampStagePoint(fx, fz, 0.22);
      fx = fp.x; fz = fp.z;

      const relDot = (v.x - lh.x) * fwdX + (v.z - lh.z) * fwdZ;
      const needFront = relDot < 0.22 && Math.hypot(v.x - lh.x, v.z - lh.z) > 0.55;
      const blockedToFront = obs.some((o) => this._segHitsCircle(v.x, v.z, fx, fz, o.x, o.z, o.r + 0.04));
      if (!needFront && !blockedToFront) {
        return [{ x: lh.x, z: lh.z }];
      }

      const wps = [];
      if (blockedToFront) {
        const side = Math.abs(lh.x) > 0.25 ? (lh.x < 0 ? -1 : 1) : (v.x < 0 ? -1 : 1);
        const { zBase, backOuterX, frontOuterOcc } = this._scanLoungeSideBounds(side, crewId);
        const sRad = 0.34 + crewR;
        const flank = this._clampStagePoint(
          side * Math.min(Math.max(1.85, backOuterX + sRad + 0.24), this.floorR * 0.62),
          zBase + 0.30,
          0.24
        );
        if (v.z < zBase + 0.45) {
          wps.push(flank);
        }
        const isFrontRow = lh.z > zBase + 0.95;
        const promR = Math.max(1.6, this.floorR - 0.34);
        if (isFrontRow) {
          if (frontOuterOcc) {
            wps.push({ x: Math.sin(side * 0.62) * promR, z: Math.cos(side * 0.62) * promR });
            if (Math.abs(lh.x) < 1.6) {
              wps.push({ x: Math.sin(side * 0.34) * promR, z: Math.cos(side * 0.34) * promR });
            }
          } else {
            wps.push(this._clampStagePoint(side * Math.max(2.35, Math.abs(lh.x) + 0.85), lh.z + 0.42, 0.24));
          }
        } else if (obs.some((o) => this._segHitsCircle(flank.x, flank.z, fx, fz, o.x, o.z, o.r))) {
          if (frontOuterOcc) {
            // Outer front seat blocks side aisle -> promenade around front rim & step through wide central doorway beside coffee table!
            wps.push({ x: Math.sin(side * 0.62) * promR, z: Math.cos(side * 0.62) * promR });
            wps.push({ x: Math.sin(side * 0.20) * promR, z: Math.cos(side * 0.20) * promR });
            wps.push({ x: side * 0.64, z: zBase + 1.18 });
            if (Math.abs(lh.x) > 1.3) {
              wps.push({ x: side * 1.15, z: zBase + 0.88 });
            }
          } else {
            wps.push(this._clampStagePoint(side * (backOuterX + 0.55), zBase + 0.96, 0.26));
            if (Math.abs(lh.x) < 0.25) {
              wps.push({ x: side * 0.72, z: zBase + 0.68 });
            }
          }
        }
      }
      wps.push({ x: fx, z: fz });
      wps.push({ x: lh.x, z: lh.z });
      return wps;
    }

    _buildLoungeExitWaypoints(v, dest, crewId = null, crewR = 0.25) {
      const obs = this._collectLoungeObstacles(crewId, crewR);
      if (!obs.length || !obs.some((o) => this._segHitsCircle(v.x, v.z, dest.x, dest.z, o.x, o.z, o.r + 0.04))) {
        return [{ x: dest.x, z: dest.z }];
      }
      const zBase = this.loungeZBase || (this.floorR * (this.floorR >= 4.6 ? 0.445 : 0.485));
      const startInLounge = v.z > zBase - 0.35 && Math.abs(v.x) < 3.1;
      const endInLounge = dest.z > zBase - 0.15 && Math.abs(dest.x) < 3.1;
      const promR = Math.max(1.6, this.floorR - 0.34);
      const sRad = 0.34 + crewR;

      if (startInLounge && !endInLounge) {
        // Exiting the lounge back toward HUB / Work Island / Huddle: step out front & curve cleanly around outer flank!
        const side = Math.abs(v.x) > 0.25 ? (v.x < 0 ? -1 : 1) : (dest.x < 0 ? -1 : 1);
        const { backOuterX, frontOuterOcc } = this._scanLoungeSideBounds(side, crewId);
        const flank = this._clampStagePoint(
          side * Math.min(Math.max(1.85, backOuterX + sRad + 0.24), this.floorR * 0.62),
          zBase + 0.30,
          0.24
        );
        const wps = [];
        const isFrontRow = v.z > zBase + 0.95;
        if (isFrontRow) {
          const sf = Number.isFinite(v.facing) ? v.facing : (-side * 0.36);
          wps.push(this._clampStagePoint(v.x + Math.sin(sf) * 0.56, v.z + Math.cos(sf) * 0.56, 0.22));
          if (frontOuterOcc) {
            if (Math.abs(v.x) < 1.6) {
              wps.push({ x: Math.sin(side * 0.34) * promR, z: Math.cos(side * 0.34) * promR });
            }
            wps.push({ x: Math.sin(side * 0.62) * promR, z: Math.cos(side * 0.62) * promR });
          } else {
            wps.push(this._clampStagePoint(side * Math.max(2.35, Math.abs(v.x) + 0.85), v.z + 0.42, 0.24));
          }
        } else if (obs.some((o) => this._segHitsCircle(v.x, v.z, flank.x, flank.z, o.x, o.z, o.r))) {
          if (frontOuterOcc) {
            if (Math.abs(v.x) > 1.3) {
              wps.push({ x: side * 1.15, z: zBase + 0.88 });
            }
            wps.push({ x: side * 0.64, z: zBase + 1.18 });
            wps.push({ x: Math.sin(side * 0.20) * promR, z: Math.cos(side * 0.20) * promR });
            wps.push({ x: Math.sin(side * 0.62) * promR, z: Math.cos(side * 0.62) * promR });
          } else {
            if (Math.abs(v.x) < 0.25) {
              wps.push({ x: side * 0.72, z: zBase + 0.68 });
            }
            wps.push(this._clampStagePoint(side * (backOuterX + 0.55), zBase + 0.96, 0.26));
          }
        }
        wps.push(flank);
        wps.push({ x: dest.x, z: dest.z });
        return wps;
      }

      if (!startInLounge && endInLounge) {
        // Approaching a lounging teammate from behind: curve around outer flank & front promenade to greet face-to-face!
        const side = Math.abs(dest.x) > 0.25 ? (dest.x < 0 ? -1 : 1) : (v.x < 0 ? -1 : 1);
        const { backOuterX, frontOuterOcc } = this._scanLoungeSideBounds(side, crewId);
        const flank = this._clampStagePoint(
          side * Math.min(Math.max(1.85, backOuterX + sRad + 0.24), this.floorR * 0.62),
          zBase + 0.30,
          0.24
        );
        const wps = [flank];
        if (dest.z > zBase + 0.95 || frontOuterOcc) {
          wps.push({ x: Math.sin(side * 0.62) * promR, z: Math.cos(side * 0.62) * promR });
          if (Math.abs(dest.x) < 1.6) {
            wps.push({ x: Math.sin(side * 0.34) * promR, z: Math.cos(side * 0.34) * promR });
          }
        }
        wps.push({ x: dest.x, z: dest.z });
        return wps;
      }

      return [{ x: dest.x, z: dest.z }];
    }

    _buildPathWaypoints(c, v, dest) {
      if (!v || !dest) return [];
      const cid = c ? c.id : null;
      const crewR = c && c.is_subagent ? 0.21 : 0.25;
      if (dest.lounge) {
        return this._buildLoungeApproachWaypoints(v, dest, cid);
      }
      return this._buildLoungeExitWaypoints(v, dest, cid, crewR);
    }

    _getLoungeSpot(c, forcedSlot = null) {
      const v = c ? this.visuals.get(c.id) : null;
      let idx = (typeof forcedSlot === "number" && forcedSlot >= 0)
        ? forcedSlot
        : (v && typeof v.loungeSlot === "number" && v.loungeSlot >= 0 ? v.loungeSlot : null);
      if (idx === null) {
        // Fallback deterministic slot before assignment (never overlaps when assigned via _ensureLoungeSlot!)
        const caps = this.crews.filter((x) => !x.is_subagent);
        idx = Math.max(0, c ? caps.indexOf(c) : 0);
      }
      const slots = this.loungeSlots || [];
      if (idx < slots.length) {
        const s = slots[idx];
        return { x: s.x, z: s.z, facing: s.facing, yPad: 0, hubA: Math.atan2(s.z, s.x), slot: idx, lounge: true };
      }
      // Graceful non-overlapping overflow if 10+ captains ever lounge simultaneously (walks forward along front rim, strictly clear of primary seats & Rim Stations!)
      const extra = idx - slots.length;
      const side = extra % 2 === 0 ? -1 : 1;
      const ring = Math.floor(extra / 2);
      const ang = side * Math.max(0.26, 0.88 - ring * 0.22);
      const rad = Math.min(this.floorR - 0.46, Math.max(3.30, this.floorR * (0.82 + Math.min(0.08, ring * 0.06))));
      const x = Math.sin(ang) * rad;
      const z = Math.cos(ang) * rad;
      const facing = -side * 0.52;
      return { x, z, facing, yPad: 0, hubA: Math.atan2(z, x), slot: idx, lounge: true };
    }

    _computeLoungeRugTarget() {
      const tbl = this.loungeTablePos || { x: 0, z: this.floorR * 0.505 + 0.82 };
      let maxAbsX = 0.92;
      let minZ = tbl.z - 1.24;
      let maxZ = tbl.z + 0.44;
      for (const c of this.crews) {
        if (c.is_subagent) continue;
        const v = this.visuals.get(c.id);
        if (!v || (!v.inLounge && (v.loungeReveal || 0) <= 0.04)) continue;
        const lh = this._getLoungeSpot(c);
        maxAbsX = Math.max(maxAbsX, Math.abs(lh.x) + 0.54);
        minZ = Math.min(minZ, lh.z - 0.54);
        maxZ = Math.max(maxZ, lh.z + 0.48);
      }
      const halfW = clamp(maxAbsX + 0.36, 1.44, Math.min(2.98, this.floorR * 0.62));
      const centerZ = clamp((minZ + maxZ) * 0.5, tbl.z - 0.58, tbl.z + 0.24);
      const halfZ = clamp((maxZ - minZ) * 0.54, 1.04, Math.min(1.58, this.floorR - centerZ - 0.24));
      return { halfW, halfZ, centerZ };
    }

    _isLounging(c, v = null) {
      if (!c || c.is_subagent || c.zone !== "ready" || this._getHuddleState(c)) return false;
      const vis = v || this.visuals.get(c.id);
      if (vis && vis.inLounge) return true;
      const ack = this._ackedFinishTs.get(c.id);
      if (ack !== undefined && (c.updated_at || 0) <= ack + 0.5) return true;
      return false;
    }

    acknowledgeCrew(id) {
      const c = this.crews.find((x) => x.id === id && !x.is_subagent);
      const v = c ? this.visuals.get(c.id) : null;
      if (!c || !v || c.zone !== "ready" || this._getHuddleState(c)) return null;
      if (!v.inLounge) {
        this._ackedFinishTs.set(c.id, c.updated_at || (Date.now() / 1000));
        this._cancelPulseState(v);
        v.inLounge = true;
        this._ensureLoungeSlot(c, v);
        v.waveTimer = 0;
        v.hopT = 0.72;
        const lh = this._getLoungeSpot(c);
        this._say(v, this._tr("bub.break_time", "🫡 Break time!"), "speech", 2.2);
        v.waypoints = this._buildLoungeApproachWaypoints(v, lh, c.id);
        v.onArrive = () => {
          v.targetFacing = lh.facing;
          v.hopT = 0.35;
          v.idleState = "relax";
          v.idleTimer = 1.8 + Math.random() * 2.2;
          v.idlePhase = 0;
          v.idleLookId = null;
        };
        if (this.onAcknowledgeCrew) this.onAcknowledgeCrew(c, "sent_to_lounge");
        return "sent_to_lounge";
      }
      // Already chilling on cushion -> cute happy pat reaction!
      v.hopT = 0.45;
      this._say(v, "💚", "speech", 1.5);
      if (this.onAcknowledgeCrew) this.onAcknowledgeCrew(c, "pat");
      return "pat";
    }

    _computeLayout() {
      const caps = this.crews.filter((c) => !c.is_subagent);
      const n = Math.max(1, caps.length);
      this.floorR = n <= 1 ? 3.70 : n <= 4 ? 4.30 : n <= 6 ? 4.68 : 5.10;
      this.tableR = n <= 1 ? 0.72 : 0.78;
      this.centerStandR = this.tableR + 0.50;
      this.workRingR = this.floorR * 0.64;
      this.loungeRingR = this.floorR * 0.78;
      this.subRingR = this.floorR * 0.86;

      // Symmetric Summon-on-Demand Rim Stations on Left & Right flanks -> 100% clear of Work Zone AND Front Communal Lounge!
      const rimR = this.floorR * 0.85;
      this.localAiPos = { x: Math.cos(Math.PI * 0.86) * rimR, z: Math.sin(Math.PI * 0.86) * rimR };
      this.webPos = { x: Math.cos(Math.PI * 0.14) * rimR, z: Math.sin(Math.PI * 0.14) * rimR };
      this.archivePos = { x: Math.cos(Math.PI * 0.005) * (rimR + 0.04), z: Math.sin(Math.PI * 0.005) * (rimR + 0.04) };

      // Dedicated Front-Center Communal Lounge Zone: resting crews walk over & chill together around a shared oak coffee table!
      // All armchairs face forward/gently inward toward viewer & table so 100% of faces stay clear of backrests at default camYaw=0.
      const zBase = this.floorR * (this.floorR >= 4.6 ? 0.445 : 0.485);
      this.loungeZBase = zBase;
      this.loungeTablePos = { x: 0, z: zBase + 0.88 };
      this.loungeCenter = { x: 0, z: zBase + 0.46 };
      this.loungeLampPos = { x: Math.min(1.62, this.floorR * 0.38), z: zBase - 0.34 };
      const rawOffsets = [
        [ 0.00, 0.00,  0.00],  // 0: center hero armchair (straight forward toward viewer & table)
        [-1.02, 0.14,  0.20],  // 1: inner left (gently angled inward)
        [ 1.02, 0.14, -0.20],  // 2: inner right
        [-1.98, 0.44,  0.40],  // 3: outer left (cozy semicircle -> 100% face clear!)
        [ 1.98, 0.44, -0.40],  // 4: outer right
        [-1.20, 1.50,  0.34],  // 5: cozy front-left wing (leaves walkable row aisle + wide front doorway!)
        [ 1.20, 1.50, -0.34],  // 6: cozy front-right wing
        [-2.22, 1.38,  0.48],  // 7: far-left overflow (generous outer promenade cliff clearance!)
        [ 2.22, 1.38, -0.48],  // 8: far-right overflow
      ];
      this.loungeSlots = rawOffsets.map(([ox, oz, facing]) => ({
        x: ox,
        z: zBase + oz,
        facing,
      }));

      const tier = n <= 1 ? 0 : n <= 4 ? 1 : n <= 6 ? 2 : 3;
      if (!this.dragging && !this._userZoomed && tier !== this._lastLayoutTier) {
        this._lastLayoutTier = tier;
        this.targetDist = tier === 0 ? 10.6 : tier === 1 ? 12.8 : tier === 2 ? 14.0 : 15.4;
      }

      // Group captains by project (preserving first-seen project order) so shared project islands stay contiguous!
      const projOrder = new Map();
      for (const cap of caps) {
        const pk = cap.project || "\uffff";
        if (!projOrder.has(pk)) projOrder.set(pk, projOrder.size);
      }
      const orderedCaps = caps.slice().sort((a, b) => {
        const oa = projOrder.get(a.project || "\uffff");
        const ob = projOrder.get(b.project || "\uffff");
        return oa - ob;
      });

      // Keep ALL Work Islands strictly in the back/upper arc (-0.12*PI..-0.88*PI for n<=5, -0.10*PI..-0.90*PI for n>=6)
      // so Work Zone (back), Rim Stations (flanks), and Communal Lounge Zone (front) stay 100% distinct and collision-free!
      for (let i = 0; i < orderedCaps.length; i++) {
        if (n === 1) {
          orderedCaps[i]._angle = -Math.PI * 0.50;
        } else if (n === 2) {
          orderedCaps[i]._angle = i === 0 ? -Math.PI * 0.34 : -Math.PI * 0.66;
        } else if (n <= 5) {
          orderedCaps[i]._angle = lerp(-Math.PI * 0.12, -Math.PI * 0.88, i / Math.max(1, n - 1));
        } else {
          orderedCaps[i]._angle = lerp(-Math.PI * 0.10, -Math.PI * 0.90, i / Math.max(1, n - 1));
        }
      }
    }

    _getBaseHome(c) {
      if (!c.is_subagent) {
        const a = typeof c._angle === "number" ? c._angle : -Math.PI * 0.5;
        if (c.zone === "ready") {
          if (this._isLounging(c)) {
            return this._getLoungeSpot(c);
          }
          // Freshly finished unread captain stands at Center HUB greeting you with its report!
          const x = Math.cos(a) * this.centerStandR, z = Math.sin(a) * this.centerStandR;
          return { x, z, facing: this.camYaw, yPad: 0, hubA: a, lounge: false };
        }
        if (c.zone === "briefing") {
          const x = Math.cos(a) * this.centerStandR, z = Math.sin(a) * this.centerStandR;
          return { x, z, facing: Math.atan2(-x, -z), yPad: 0, hubA: a };
        }
        const x = Math.cos(a) * this.workRingR, z = Math.sin(a) * this.workRingR;
        return { x, z, facing: Math.atan2(-x, -z), yPad: c.project ? 0.085 : 0, hubA: a };
      }

      const caps = this.crews.filter((p) => !p.is_subagent);
      const par = caps.find((p) => p.id === c.parent_id) || caps[0];
      const parId = par ? par.id : null;
      const pa = par && typeof par._angle === "number" ? par._angle : -Math.PI * 0.5;
      // Include orphan subagents resolved onto the fallback captain so they fan out cleanly instead of stacking!
      const sibs = this.crews.filter((x) => {
        if (!x.is_subagent) return false;
        const xp = caps.find((p) => p.id === x.parent_id) || caps[0];
        return (xp ? xp.id : null) === parId;
      });
      const sIdx = Math.max(0, sibs.indexOf(c));
      const sCount = Math.max(1, sibs.length);
      // Keep every subagent strictly inside its own parent's angular sector AND inside the back work arc
      // ([-0.94*PI, -0.06*PI]) so squads NEVER drift into neighbors OR cross z=0 into the Archive Totem!
      // For large workflow fan-outs (5+ parallel subagents), spread evenly across 2–3 staggered amphitheater rows
      // with proportional radial spacing so outer rows NEVER clamp onto the same radius and stack!
      let minGap = Math.PI * 0.5;
      for (const oc of caps) {
        if (!par || oc.id === par.id || typeof oc._angle !== "number") continue;
        minGap = Math.min(minGap, Math.abs(oc._angle - pa));
      }
      const isLargeSquad = sCount >= 5;
      const maxFan = isLargeSquad
        ? Math.min(0.42, minGap * 0.44)
        : Math.min(0.24, Math.max(0.09, minGap * 0.34));
      const perRow = !isLargeSquad ? 2 : (sCount <= 8 ? 4 : Math.min(6, Math.max(4, Math.ceil(sCount / 3))));
      const numRows = Math.max(1, Math.ceil(sCount / perRow));
      const row = Math.floor(sIdx / perRow);
      const inRowIdx = sIdx % perRow;
      const inRowCount = Math.min(perRow, sCount - row * perRow);
      const workMinA = -Math.PI * 0.94;
      const workMaxA = -Math.PI * 0.06;
      let a = pa;
      if (sCount === 1) {
        a = clamp(pa + Math.min(0.10, maxFan * 0.65), workMinA, workMaxA);
      } else if (inRowCount === 1) {
        a = clamp(pa, workMinA, workMaxA); // Odd trailing helper centers neatly behind its own captain!
      } else if (!isLargeSquad && inRowCount === 2) {
        const dirSign = inRowIdx === 0 ? 1 : -1;
        const rowFrac = row === 0 ? 0.54 : 0.96;
        const halfS = Math.min(minGap * 0.44, Math.max(0.085, maxFan * rowFrac));
        a = clamp(pa + dirSign * halfS, workMinA, workMaxA);
      } else {
        // Multi-wide amphitheater formation: distribute evenly across clamped safe arc [aLo, aHi] with honeycomb stagger!
        const rowFrac = isLargeSquad
          ? (inRowCount <= 2 ? 0.58 : (row % 2 === 1 ? 0.84 : 1.0))
          : (row === 0 ? 0.88 : 1.0);
        const halfS = maxFan * rowFrac;
        const aLo = Math.max(workMinA, pa - halfS);
        const aHi = Math.min(workMaxA, pa + halfS);
        a = lerp(aLo, aHi, inRowIdx / (inRowCount - 1));
      }
      const maxRadial = Math.max(0.75, (this.floorR - 0.16) - this.workRingR);
      let rStep;
      if (!isLargeSquad) {
        rStep = row === 0 ? Math.min(0.62, maxRadial * 0.48) : Math.min(maxRadial, 0.62 + row * 0.62);
      } else {
        const minR = Math.min(0.54, Math.max(0.46, maxRadial * 0.36));
        rStep = numRows <= 1 ? minR : lerp(minR, maxRadial, row / (numRows - 1));
      }
      const subR = Math.min(this.floorR - 0.16, this.workRingR + rStep);
      const x = Math.cos(a) * subR, z = Math.sin(a) * subR;
      const parX = Math.cos(pa) * this.workRingR, parZ = Math.sin(pa) * this.workRingR;
      return { x, z, facing: Math.atan2(parX - x, parZ - z), yPad: 0, hubA: a };
    }

    _getHuddleState(c) {
      if (!c || c.is_subagent) return null;
      let asker = null, answerer = null;
      if (c.consulting_peer_id && c.consulting_peer_id !== c.id) {
        const other = this.crews.find((x) => x.id === c.consulting_peer_id && !x.is_subagent);
        if (!other) return null;
        // If teammate is currently BUSY on another task (not answering us and not free at HUB),
        // wait politely at our own station instead of barging in!
        if (other.zone === "working" && other.answering_peer_id !== c.id) {
          return { state: "waiting", peer: other };
        }
        asker = c;
        answerer = other;
      } else if (c.answering_peer_id && c.answering_peer_id !== c.id) {
        const other = this.crews.find((x) => x.id === c.answering_peer_id && !x.is_subagent);
        if (!other || other.consulting_peer_id !== c.id) return null;
        asker = other;
        answerer = c;
      } else {
        return null;
      }

      const peer = c.id === asker.id ? answerer : asker;
      const aA = typeof asker._angle === "number" ? asker._angle : -Math.PI * 0.5;
      const aB = typeof answerer._angle === "number" ? answerer._angle : -Math.PI * 0.9;
      let midA = aA + Math.atan2(Math.sin(aB - aA), Math.cos(aB - aA)) * 0.5;
      // Keep the Midpoint Huddle Ring clear of the ARCHIVE Memory Totem at +0.24*PI
      const normMid = Math.atan2(Math.sin(midA), Math.cos(midA));
      if (normMid > Math.PI * 0.12 && normMid < Math.PI * 0.36) {
        midA = normMid >= Math.PI * 0.24 ? Math.PI * 0.42 : Math.PI * 0.04;
      }

      // Open Midway Huddle Ring strictly between Center HUB ready crews and outer Project Islands (zero crowding!)
      const huddleR = clamp((this.centerStandR + this.workRingR) * 0.52, 1.82, 2.02);
      const hx = Math.cos(midA) * huddleR;
      const hz = Math.sin(midA) * huddleR;
      const tx = -Math.sin(midA), tz = Math.cos(midA);
      const diffA = Math.atan2(Math.sin(aA - midA), Math.cos(aA - midA));
      const sideA = diffA >= 0 ? 1 : -1;
      const side = c.id === asker.id ? sideA : -sideA;
      const sx = hx + tx * 0.43 * side;
      const sz = hz + tz * 0.43 * side;
      const px = hx - tx * 0.43 * side;
      const pz = hz - tz * 0.43 * side;
      return {
        state: "huddle",
        role: c.id === asker.id ? "asker" : "answerer",
        peer,
        x: sx,
        z: sz,
        hx,
        hz,
        facing: Math.atan2(px - sx, pz - sz),
        yPad: 0,
        hubA: midA,
      };
    }

    _getRimStationTarget(c) {
      if (!c || c.zone !== "working") return null;
      if (c.activity !== "local_ai" && c.activity !== "web") return null;
      // Standalone Local AI workers promoted onto the main 3D stage stay proudly on their own island (rendering the 3D Tensor Cube hologram!)
      if (c.activity === "local_ai" && c.source === "local_ai") return null;
      const kind = c.activity;
      const pos = kind === "local_ai" ? this.localAiPos : this.webPos;
      const rad = Math.hypot(pos.x, pos.z) || 1;
      const ux = pos.x / rad, uz = pos.z / rad;
      const tx = -uz, tz = ux;
      const users = this.crews.filter((x) => {
        if (x.zone !== "working" || x.activity !== kind) return false;
        if (kind === "local_ai" && x.source === "local_ai") return false;
        const hs = this._getHuddleState(x);
        return !hs || hs.state !== "huddle";
      });
      const idx = Math.max(0, users.indexOf(c));
      const spread = users.length > 1 ? (idx - (users.length - 1) * 0.5) * 0.68 : 0;
      const standDist = 0.96;
      const sx = pos.x - ux * standDist + tx * spread;
      const sz = pos.z - uz * standDist + tz * spread;
      return {
        kind,
        x: sx,
        z: sz,
        facing: Math.atan2(pos.x - sx, pos.z - sz),
        yPad: 0,
        hubA: Math.atan2(pos.z, pos.x),
        rimStation: kind,
      };
    }

    _getApproachSpot(targetX, targetZ, targetVisual, targetCrew, stepDist = 0.82, fromX = 0, fromZ = 0) {
      // Approach lounging crews from the FRONT of their armchair (never behind backrests, never on the shared coffee table!)
      if (targetVisual && targetVisual.inLounge && targetCrew && !targetCrew.is_subagent) {
        const lh = this._getLoungeSpot(targetCrew);
        let sx = lh.x + Math.sin(lh.facing) * stepDist;
        let sz = lh.z + Math.cos(lh.facing) * stepDist;
        const tbl = this.loungeTablePos;
        if (tbl) {
          const tx = sx - tbl.x, tz = sz - tbl.z;
          const td = Math.hypot(tx, tz);
          const minTbl = 0.64;
          if (td < minTbl) {
            const side = (fromX - tbl.x) >= 0 ? 1 : -1;
            const ang = td > 0.05 ? Math.atan2(tz, tx) : (side > 0 ? -0.35 : Math.PI + 0.35);
            sx = tbl.x + Math.cos(ang) * minTbl;
            sz = tbl.z + Math.sin(ang) * minTbl;
            if (Math.hypot(sx - lh.x, sz - lh.z) < 0.62) {
              sx = tbl.x + side * minTbl;
              sz = tbl.z - 0.22;
            }
          }
        }
        const maxR = Math.max(1.4, this.floorR - 0.36);
        const sr = Math.hypot(sx, sz);
        if (sr > maxR) { sx = (sx / sr) * maxR; sz = (sz / sr) * maxR; }
        return { x: sx, z: sz };
      }
      const rad = Math.hypot(targetX, targetZ) || 1;
      const ux = targetX / rad, uz = targetZ / rad;
      const ostep = rad >= 1.9 ? -stepDist : stepDist;
      return { x: targetX + ux * ostep, z: targetZ + uz * ostep };
    }

    _getHome(c) {
      const hs = this._getHuddleState(c);
      if (hs && hs.state === "huddle") {
        // If answerer is still at HUB or lounging and hasn't flipped answering_peer_id yet, wait on the walkable front side!
        if (hs.role === "asker" && hs.peer.zone === "ready" && hs.peer.answering_peer_id !== c.id) {
          const oh = this._getBaseHome(hs.peer);
          const ov = this.visuals.get(hs.peer.id);
          const myV = this.visuals.get(c.id);
          const ap = this._getApproachSpot(oh.x, oh.z, ov, hs.peer, 0.88, myV ? myV.x : 0, myV ? myV.z : 0);
          return { x: ap.x, z: ap.z, facing: Math.atan2(oh.x - ap.x, oh.z - ap.z), yPad: 0, hubA: oh.hubA, consulting: true };
        }
        return { x: hs.x, z: hs.z, facing: hs.facing, yPad: 0, hubA: hs.hubA, consulting: true };
      }
      const rim = this._getRimStationTarget(c);
      if (rim) return rim;
      return this._getBaseHome(c);
    }

    _say(v, text, kind = "speech", dur = 2.0) {
      if (!v || !text) return;
      v.emote = text;
      v.bubbleKind = kind;
      v.emoteTimer = dur;
      v.emoteMax = dur;
    }

    _workBubbleText(c, isPeriodic = false) {
      const act = c.activity || "thinking";
      const rawDet = String(c.detail || "").trim();
      const locDet = (global.IdleCrewsI18n && rawDet)
        ? global.IdleCrewsI18n.localizeDetail(this.lang || "en", rawDet)
        : rawDet;
      const shortDet = trimLabel(locDet, 32);
      const hasLeadIcon = /^\p{Extended_Pictographic}/u.test(shortDet);
      const icons = {
        coding: "✏️",
        terminal: "💻",
        reading: "📖",
        local_ai: "⚡",
        generating: "🎨",
        web: "🌐",
        visual_qa: "🔍",
        planning: "📋",
        commanding: "🤖",
        communicating: "💬",
        waiting: "⏳",
        thinking: "💭",
      };
      if (act === "thinking") {
        if (shortDet && !/^(synthesizing|thinking|working|got update|got .*result)/i.test(rawDet)) {
          return hasLeadIcon ? shortDet : `💭 ${shortDet}`;
        }
        const phrases = [
          this._tr("bub.think_1", "💭 Thinking…"),
          this._tr("bub.think_2", "💭 Reasoning…"),
          this._tr("bub.think_3", "💡 Working on it…"),
        ];
        const idx = (Math.floor(this.simTime * 0.25) + (hashStr(c.id) % 3) + (isPeriodic ? 1 : 0)) % phrases.length;
        return phrases[idx];
      }
      const ico = (act === "waiting" && /error|hiccup/i.test(rawDet)) ? "⚠️" : (icons[act] || "💭");
      if (shortDet) return hasLeadIcon ? shortDet : `${ico} ${shortDet}`;
      const fbKeys = {
        coding: ["bub.fb_coding", "✏️ Editing code"],
        terminal: ["bub.fb_terminal", "💻 Running cmd"],
        reading: ["bub.fb_reading", "📖 Reading docs"],
        local_ai: ["bub.fb_local_ai", "⚡ Local GPU…"],
        generating: ["bub.fb_generating", "🎨 Creating…"],
        web: ["bub.fb_web", "🌐 Searching…"],
        visual_qa: ["bub.fb_visual_qa", "🔍 Checking QA"],
        planning: ["bub.fb_planning", "📋 Planning…"],
        commanding: ["bub.fb_commanding", "🤖 Coordinating…"],
        waiting: ["bub.fb_waiting", "⏳ Waiting…"],
      };
      const fb = fbKeys[act];
      return fb ? this._tr(fb[0], fb[1]) : this._tr("bub.fb_working", "💭 Working…");
    }

    setLanguage(lang) {
      if (global.IdleCrewsI18n) {
        this.lang = global.IdleCrewsI18n.resolve(lang, lang);
      } else if (typeof lang === "string" && lang.trim()) {
        this.lang = lang.trim().toLowerCase();
      }
    }

    _tr(key, fallback, vars) {
      const i18n = global.IdleCrewsI18n;
      if (i18n && i18n.STRINGS) {
        const code = this.lang || "en";
        const tbl = i18n.STRINGS[code] || i18n.STRINGS.en;
        const known = Object.prototype.hasOwnProperty.call(tbl, key)
          || Object.prototype.hasOwnProperty.call(i18n.STRINGS.en, key);
        if (known) {
          return i18n.t(code, key, vars);
        }
      }
      let out = fallback || key;
      if (vars && typeof vars === "object") {
        out = String(out).replace(/\{([a-zA-Z0-9_]+)\}/g, (m, vk) =>
          Object.prototype.hasOwnProperty.call(vars, vk) ? String(vars[vk] ?? "") : m
        );
      }
      return out;
    }

    setAvatarStyle(style = {}) {
      if (!style || typeof style !== "object") return;
      if (typeof style.avatar_theme === "string" && AVATAR_THEMES.includes(style.avatar_theme)) {
        this.avatarTheme = style.avatar_theme;
      }
      if (style.outfit_mode === "topic" || style.outfit_mode === "random") {
        this.outfitMode = style.outfit_mode;
      }
      const ws = style.wardrobe_seed;
      if (ws !== undefined && ws !== null && ws !== "" && typeof ws !== "boolean" && Number.isFinite(Number(ws))) {
        this.wardrobeSeed = Math.max(0, Math.floor(Number(ws)));
      }
    }

    setState(snapshot) {
      if (!snapshot || typeof snapshot !== "object") return;
      if (snapshot.stats) {
        if (snapshot.stats.privacy_mode) this.privacyMode = snapshot.stats.privacy_mode;
        this.setAvatarStyle(snapshot.stats);
      }
      const rawIncoming = (snapshot && Array.isArray(snapshot.crews))
        ? snapshot.crews.filter((c) => c && typeof c === "object")
        : [];
      // When IDE/agent crews exist, route Local AI servers (ComfyUI/Ollama/LM Studio) to the LOCAL AI Rim Station
      // to keep the ring uncluttered; when ONLY Local AI servers are running, promote them onto the main 3D stage!
      const localAiWorkers = rawIncoming.filter((c) => c.source === "local_ai");
      const nonLocalWorkers = rawIncoming.filter((c) => c.source !== "local_ai");
      let incoming;
      if (nonLocalWorkers.length === 0 && localAiWorkers.length > 0) {
        this._standaloneLocalAi = [];
        incoming = localAiWorkers;
      } else {
        this._standaloneLocalAi = localAiWorkers;
        incoming = nonLocalWorkers;
      }
      const pulses = (snapshot && Array.isArray(snapshot.pulses)) ? snapshot.pulses : [];
      const prevZones = new Map(this.crews.map((c) => [c.id, c.zone]));
      const prevActs = new Map(this.crews.map((c) => [c.id, c.activity]));
      const prevDetails = new Map(this.crews.map((c) => [c.id, c.detail || ""]));
      const prevConsulting = new Map(this.crews.map((c) => [c.id, c.consulting_peer_id || null]));
      const prevRim = new Map();
      const prevHuddlePeer = new Map();
      const prevWaitPeer = new Map();
      for (const oldC of this.crews) {
        const hs = this._getHuddleState(oldC);
        if (hs && hs.state === "huddle") prevHuddlePeer.set(oldC.id, hs.peer.id);
        if (hs && hs.state === "waiting") prevWaitPeer.set(oldC.id, hs.peer.id);
        if (oldC.zone === "working" && oldC.source !== "local_ai" && (oldC.activity === "local_ai" || oldC.activity === "web")) {
          prevRim.set(oldC.id, oldC.activity);
        }
      }

      this.crews = incoming.map((c, idx) => {
        const copy = Object.assign({}, c);
        copy.id = (c.id !== null && c.id !== undefined && String(c.id).trim() !== "") ? String(c.id) : `crew-${idx}`;
        copy.name = (c.name !== null && c.name !== undefined && String(c.name).trim() !== "") ? String(c.name) : "Crew";
        copy.project = (c.project !== null && c.project !== undefined) ? String(c.project) : "";
        copy.color_index = safeModIdx(c.color_index, PALETTES.length);
        const rawUpd = Number(c.updated_at);
        copy.updated_at = Number.isFinite(rawUpd) ? rawUpd : 0;
        if (c.progress_pct !== null && c.progress_pct !== undefined) {
          const pp = Number(c.progress_pct);
          copy.progress_pct = Number.isFinite(pp) ? clamp(pp, 0, 1) : null;
        }
        return copy;
      });
      this._computeLayout();

      const keepIds = new Set(this.crews.map((c) => c.id));
      for (const id of this.visuals.keys()) {
        if (!keepIds.has(id)) this.visuals.delete(id);
      }
      for (const id of this._lastUserInputSeen.keys()) {
        if (!keepIds.has(id)) this._lastUserInputSeen.delete(id);
      }
      for (const id of this._ackedFinishTs.keys()) {
        if (!keepIds.has(id)) this._ackedFinishTs.delete(id);
      }

      const caps = this.crews.filter((c) => !c.is_subagent);
      let needInitFocusYaw = false;
      if (caps.length === 0) {
        this.focusedId = null;
      } else if (!this.focusedId || !keepIds.has(this.focusedId)) {
        // Pick the centermost WORKING captain so initial boot camera stays cleanly front-facing (zero -68deg whip-pan!)
        const workingCaps = caps.filter((c) => c.zone === "working");
        const pool = workingCaps.length > 0 ? workingCaps : caps;
        pool.sort((a, b) => Math.abs((a._angle || -Math.PI * 0.5) + Math.PI * 0.5) - Math.abs((b._angle || -Math.PI * 0.5) + Math.PI * 0.5));
        this.focusedId = pool[0].id;
        needInitFocusYaw = true;
      }

      // Sync visuals & detect zone / consultation transitions + Auto-Orbit on fresh USER_INPUT
      const nowEpoch = Date.now() / 1000;
      let anySpawnedInLounge = false;
      for (const c of this.crews) {
        let v = this.visuals.get(c.id);
        // Clear any prior read-acknowledgement the instant a crew wakes up or completes a brand-new turn (<0.5s too!)
        if (!c.is_subagent) {
          if (c.zone !== "ready") {
            this._ackedFinishTs.delete(c.id);
            if (v) {
              const wokeFromLounge = Boolean(v.inLounge && c.zone === "working");
              v.inLounge = false;
              if (wokeFromLounge) {
                v.idleState = "relax";
                v.idleLookId = null;
                v.hopT = Math.max(v.hopT || 0, 0.46);
                this._say(v, this._tr("stage.back_to_work", "⚡ Back on it!"), "speech", 1.9);
              }
            }
          } else {
            const ackTs = this._ackedFinishTs.get(c.id);
            if (ackTs !== undefined && (c.updated_at || 0) > ackTs + 0.5) {
              this._ackedFinishTs.delete(c.id);
              if (v) v.inLounge = false;
            }
          }
        }
        if (!v) {
          const doneAge = (!c.is_subagent && c.zone === "ready" && c.updated_at) ? Math.max(0, nowEpoch - c.updated_at) : 0;
          const spawnInLounge = !c.is_subagent && c.zone === "ready" && (this._isLounging(c) || doneAge >= 50);
          const initSlot = spawnInLounge ? this._pickFreeLoungeSlot(c.id) : null;
          if (spawnInLounge) anySpawnedInLounge = true;
          const h = spawnInLounge ? this._getLoungeSpot(c, initSlot) : this._getHome(c);
          const parC = c.is_subagent && c.parent_id ? this.crews.find((x) => x.id === c.parent_id) : null;
          const parV = parC ? this.visuals.get(parC.id) : null;
          const spawnPos = parV
            ? (parV.inLounge ? this._getApproachSpot(parV.x, parV.z, parV, parC, 0.80, h.x, h.z) : { x: parV.x, z: parV.z })
            : { x: h.x, z: h.z };
          v = {
            x: spawnPos.x,
            z: spawnPos.z,
            yFloor: parV ? 0 : h.yPad,
            facing: h.facing,
            targetFacing: h.facing,
            waypoints: parV ? [{ x: h.x, z: h.z }] : [],
            onArrive: null,
            timer: 0,
            afterTimer: null,
            visitingPeerId: null,
            carrying: null,
            emote: (c.is_subagent && this._hasInitialState) ? "🫡" : "",
            bubbleKind: "speech",
            emoteTimer: (c.is_subagent && this._hasInitialState) ? 1.5 : 0,
            emoteMax: 1.5,
            auraAlpha: parV ? 0 : 1,
            spawnT: parV ? 0 : 1,
            hopT: 0.45,
            blink: 1.5 + Math.random() * 3.5,
            seed: (hashStr(c.id) % 1000) * 0.08,
            moving: Boolean(parV),
            hoverT: 0,
            orbitPhase: 0,
            ringPhase: 0,
            inLounge: spawnInLounge,
            loungeSlot: initSlot,
            loungeReveal: spawnInLounge ? 1 : 0,
            sitT: spawnInLounge ? 1 : 0,
            waveTimer: (!c.is_subagent && c.zone === "ready" && !spawnInLounge && doneAge < 12) ? 4.5 : 0,
            readySince: c.zone === "ready" ? (this.simTime - Math.min(doneAge, 60)) : null,
            pulseWalk: false,
            archiveVisit: false,
            toastSide: 1,
            _pose: null,
            _lastDt: 0.033,
            idleState: (spawnInLounge && doneAge > 180) ? "snooze" : "relax",
            idleTimer: 2.0 + (hashStr(c.id) % 50) * 0.11,
            idleDur: 5.0,
            idlePhase: 0,
            idleLookId: null,
            wasHovered: false,
            waitStyle: "glance",
            waitTimer: 3.0 + (hashStr(c.id) % 25) * 0.1,
            workBubbleTimer: 2.0 + (hashStr(c.id) % 30) * 0.12,
          };
          if (c.zone === "working" && !c.is_subagent) {
            this._say(v, this._workBubbleText(c), "thought", 3.2);
            v.workBubbleTimer = 7.5 + (hashStr(c.id) % 25) * 0.12;
          }
          this.visuals.set(c.id, v);
        } else {
          if (c.zone !== "ready") v.inLounge = false;
          else if (v.inLounge) this._ensureLoungeSlot(c, v);
          const h = this._getHome(c);
          const prevZ = prevZones.get(c.id);
          const prevAct = prevActs.get(c.id);
          const prevDet = prevDetails.get(c.id) || "";
          const prevPeer = prevConsulting.get(c.id) || null;
          const curPeer = c.consulting_peer_id || null;
          const hs = this._getHuddleState(c);
          const curHuddle = hs && hs.state === "huddle" ? hs.peer.id : null;
          const oldHuddle = prevHuddlePeer.get(c.id) || null;
          const curWait = hs && hs.state === "waiting" ? hs.peer.id : null;
          const oldWait = prevWaitPeer.get(c.id) || null;
          const huddleChanged = oldHuddle !== curHuddle;

          if (huddleChanged) {
            this._cancelPulseState(v);
            if (curHuddle) {
              v.inLounge = false;
              v.idleState = "relax";
              v.idleLookId = null;
            }
          }
          const curDet = c.detail || "";
          const workChanged = (prevAct !== c.activity) || (prevDet !== curDet) || (prevZ !== "working");
          if (curWait && curWait !== oldWait) {
            this._say(v, this._tr("bub.waiting_peer", "⏳ Waiting {name}…", { name: hs.peer.name }), "thought", 2.6);
          } else if (c.zone === "working" && workChanged && !curHuddle && !curWait) {
            // Don't immediately overwrite a fresh specific tool bubble (e.g. Editing...) with generic Thinking...
            const isGenericThink = c.activity === "thinking" && (!curDet || /^(synthesizing|thinking)/i.test(curDet));
            if (!(isGenericThink && v.emoteTimer > 0.45)) {
              this._say(v, this._workBubbleText(c), "thought", isGenericThink ? 2.6 : 3.3);
              v.workBubbleTimer = 7.2 + Math.random() * 3.8;
            }
          }
          // P0 FIX: NEVER clobber in-flight pulse visits or ongoing walks already heading to the same target on 0.5s SSE ticks!
          const inPulseVisit = Boolean(v.pulseWalk || v.visitingPeerId);
          if (v.timer <= 0 && !inPulseVisit) {
            const oldRim = prevRim.get(c.id) || null;
            const curRim = (c.zone === "working" && c.source !== "local_ai" && !curHuddle && (c.activity === "local_ai" || c.activity === "web")) ? c.activity : null;
            const distHome = Math.hypot(h.x - v.x, h.z - v.z);
            const lastWp = v.waypoints && v.waypoints.length > 0 ? v.waypoints[v.waypoints.length - 1] : null;
            const alreadyHeadingThere = Boolean(lastWp && Math.hypot(lastWp.x - h.x, lastWp.z - h.z) <= 0.18);
            const stateTransition = Boolean(
              huddleChanged
              || curRim !== oldRim
              || prevZ !== c.zone
              || prevPeer !== curPeer
            );
            if (distHome > 0.14 && (!alreadyHeadingThere || stateTransition)) {
              v.waypoints = this._buildPathWaypoints(c, v, h);
              if (curHuddle && huddleChanged) {
                v.carrying = null;
                this._say(v, hs.role === "asker" ? this._tr("bub.lets_talk", "💬 Let's talk!") : this._tr("bub.coming", "🏃 Coming!"), "speech", 2.1);
                v.onArrive = () => { v.targetFacing = h.facing; v.hopT = 0.42; };
              } else if (curRim && curRim !== oldRim) {
                v.carrying = null;
                this._say(v, curRim === "local_ai" ? this._tr("bub.to_local_ai", "⚡ To Local AI") : this._tr("bub.to_web", "🌐 To Web"), "thought", 1.9);
                v.onArrive = () => { v.targetFacing = h.facing; v.hopT = 0.40; };
              } else if (oldRim && !curRim && c.zone === "working") {
                // Finished at LOCAL AI or WEB Rim Station -> carry glowing result cube back to own island!
                v.carrying = "memory";
                this._say(v, oldRim === "local_ai" ? this._tr("bub.got_render", "💾 Got render!") : this._tr("bub.got_info", "💾 Got info!"), "thought", 2.0);
                v.onArrive = () => { v.carrying = null; v.targetFacing = h.facing; v.hopT = 0.55; };
              } else if (prevPeer && !curPeer && c.zone === "working") {
                // Got reply from peer -> carry glowing data cube back to OWN island to process!
                v.carrying = "memory";
                this._say(v, this._tr("bub.got_reply", "💾 Got reply!"), "thought", 2.1);
                v.onArrive = () => { v.carrying = null; v.targetFacing = h.facing; v.hopT = 0.55; };
              } else if (!c.is_subagent && prevZ === "working" && c.zone === "ready") {
                const doneAgeNow = c.updated_at ? Math.max(0, nowEpoch - c.updated_at) : 0;
                if (doneAgeNow >= 50) {
                  // Pre-aged ready crew (e.g. Demo phase 6 returning to Lounge) walks smoothly straight into Lounge!
                  const lSlot = this._pickFreeLoungeSlot(c.id);
                  v.loungeSlot = lSlot;
                  v.inLounge = true;
                  v.readySince = this.simTime - Math.min(doneAgeNow, 60);
                  const lhSpot = this._getLoungeSpot(c, lSlot);
                  v.waypoints = this._buildLoungeApproachWaypoints(v, lhSpot, c.id);
                  v.carrying = null;
                  v.onArrive = () => {
                    v.targetFacing = lhSpot.facing;
                    v.idleState = "relax";
                    v.idleTimer = 3.5 + Math.random() * 3.0;
                    v.idlePhase = 0;
                    v.idleLookId = null;
                  };
                } else {
                  v.inLounge = false;
                  v.carrying = "report";
                  this._say(v, this._tr("bub.done", "📄 Done!"), "speech", 1.7);
                  v.onArrive = () => {
                    v.carrying = null;
                    v.targetFacing = h.facing;
                    v.hopT = 0.75;
                    this._say(v, this._tr("bub.ready", "✅ Ready!"), "speech", 2.0);
                    v.waveTimer = 5.0;
                    v.readySince = this.simTime - Math.min(doneAgeNow, 60);
                    v.idleState = "relax";
                    v.idleTimer = 4.0 + Math.random() * 3.5;
                    v.idlePhase = 0;
                    v.idleLookId = null;
                  };
                }
              } else if (!c.is_subagent && c.zone === "briefing" && prevZ !== "briefing") {
                v.carrying = null;
                this._say(v, this._tr("bub.briefing", "👂 Briefing"), "thought", 1.7);
                v.onArrive = () => { v.targetFacing = h.facing; v.hopT = 0.55; };
              } else {
                v.onArrive = () => { v.carrying = null; v.targetFacing = h.facing; };
              }
            } else if (stateTransition && distHome <= 0.14) {
              // Rapid flip back to home while already at home: clear stale transit carry/waypoints cleanly!
              v.waypoints = [];
              v.onArrive = null;
              v.carrying = null;
              v.moving = false;
              v.targetFacing = h.facing;
            } else if (!alreadyHeadingThere) {
              v.targetFacing = h.facing;
            }
          }
        }

        // Auto-Orbit strictly on fresh USER_INPUT timestamp!
        if (!c.is_subagent && c.last_user_input_at) {
          const prevTs = this._lastUserInputSeen.get(c.id) || 0;
          if (c.last_user_input_at > prevTs) {
            this._lastUserInputSeen.set(c.id, c.last_user_input_at);
            if (prevTs > 0 && this.autoOrbit && !this.dragging) {
              this.focusCaptain(c.id, true);
            }
          }
        }
      }

      if (anySpawnedInLounge && this.loungeZoneReveal < 0.01) {
        this.loungeZoneReveal = 1;
        const rt = this._computeLoungeRugTarget();
        this._loungeRugHalfW = rt.halfW;
        this._loungeRugHalfZ = rt.halfZ;
        this._loungeRugCenterZ = rt.centerZ;
      }
      if (!this._hasInitialState && this.crews.length > 0) {
        this._hasInitialState = true;
      }
      if (needInitFocusYaw && caps.length > 0 && !this.dragging && !this._lockedInitYaw) {
        const fc0 = caps.find((x) => x.id === this.focusedId) || caps[0];
        const fv0 = this.visuals.get(fc0.id);
        if (this._isLounging(fc0, fv0)) {
          const lh0 = this._getLoungeSpot(fc0);
          this.targetYaw = clamp(Math.atan2(lh0.x, 7.5), -0.22, 0.22);
        } else {
          // Keep initial showcase framing gently front-facing (never whip-pan -68deg sideways on boot!)
          this.targetYaw = clamp(-Math.PI * 0.5 - (fc0._angle || -Math.PI * 0.5), -0.22, 0.22);
        }
      }

      // Process new pulses -> walk to ARCHIVE Ghost, in-place reply handoff, or passive transcript peek
      for (const p of pulses) {
        if (this.seenPulses.has(p.id)) continue;
        this.seenPulses.add(p.id);
        if (this.seenPulses.size > 200) {
          const first = this.seenPulses.values().next().value;
          this.seenPulses.delete(first);
        }
        this._handlePulse(p);
      }
    }

    _handlePulse(p) {
      const fromId = p && p.from_id;
      const fc = this.crews.find((c) => c.id === fromId);
      const v = fc ? this.visuals.get(fc.id) : null;
      if (!fc || !v) return;

      if (p.kind === "ask_archive" || p.to_id === "ARCHIVE") {
        this._cancelPulseState(v);
        const standX = lerp(this.archivePos.x, 0, 0.24);
        const standZ = lerp(this.archivePos.z, 0, 0.24);
        this.archiveGhost.linger = 5.5;
        v.pulseWalk = true;
        v.archiveVisit = true;
        this._say(v, this._tr("bub.archive", "🕰️ Archive"), "thought", 1.9);
        v.waypoints = this._buildPathWaypoints(fc, v, { x: standX, z: standZ });
        v.onArrive = () => {
          v.targetFacing = Math.atan2(this.archivePos.x - v.x, this.archivePos.z - v.z);
          this.archiveGhost.linger = 4.2;
          const rawLbl = String(p.label || "").trim();
          this.archiveGhost.label = (!rawLbl || /^past\s*log$/i.test(rawLbl)) ? this._tr("stage.past_log", "Past Log") : trimLabel(rawLbl, 15);
          this._say(v, this._tr("bub.past_log", "👻 Past log"), "thought", 2.1);
          v.timer = 2.1;
          v.afterTimer = () => {
            v.archiveVisit = false;
            this.archiveGhost.linger = 1.6;
            const fresh = this.crews.find((x) => x.id === fromId);
            if (!fresh) { v.pulseWalk = false; v.carrying = null; return; }
            v.carrying = "memory";
            this._say(v, this._tr("bub.memory", "💾 Memory!"), "thought", 1.7);
            const home = this._getHome(fresh);
            v.waypoints = this._buildPathWaypoints(fresh, v, home);
            v.onArrive = () => { v.pulseWalk = false; v.carrying = null; v.targetFacing = home.facing; v.hopT = 0.6; };
          };
        };
      } else if (p.kind === "ping") {
        // Lightweight flying call-spark ("Hey! Come chat when free!") — bounded & skipped while tab is hidden!
        const other = this.crews.find((c) => c.id === p.to_id);
        if (other && this.visuals.has(other.id)) {
          if (typeof document === "undefined" || !document.hidden) {
            if (this.pings.length >= 24) this.pings.shift();
            this.pings.push({ fromId: fc.id, toId: other.id, t: 0, dur: 0.78, color: "#38bdf8" });
          }
          v.hopT = Math.max(v.hopT, 0.34);
          if (v.emoteTimer <= 0.1) {
            this._say(v, this._tr("bub.ping", "👋 Ping!"), "speech", 1.5);
          }
        }
      } else if (p.kind === "reply_live") {
        // In-person reply handoff: if already huddled nearby, hand off right on the spot;
        // if far apart (e.g. broadcast or busy peer finishing later), PHYSICALLY RUN OVER to deliver in person!
        const other = this.crews.find((c) => c.id === p.to_id);
        const vo = other ? this.visuals.get(other.id) : null;
        if (other && vo) {
          const dist = Math.hypot(v.x - vo.x, v.z - vo.z);
          if (dist <= 1.45) {
            this._say(v, this._tr("bub.handed", "🤝 Handed!"), "speech", 1.8);
            v.hopT = 0.48;
            vo.hopT = 0.48;
            this._say(vo, this._tr("bub.thanks", "😊 Thanks!"), "speech", 1.7);
          } else {
            this._cancelPulseState(v);
            v.visitingPeerId = other.id;
            v.carrying = "memory";
            this._say(v, this._tr("bub.to_peer", "🏃 To {name}", { name: other.name }), "speech", 1.9);
            const ap = this._getApproachSpot(vo.x, vo.z, vo, other, 0.86, v.x, v.z);
            v.waypoints = this._buildPathWaypoints(fc, v, ap);
            v.onArrive = () => {
              const curVo = this.visuals.get(other.id);
              if (curVo) {
                v.targetFacing = Math.atan2(curVo.x - v.x, curVo.z - v.z);
                curVo.targetFacing = Math.atan2(v.x - curVo.x, v.z - curVo.z);
                this._say(curVo, this._tr("bub.got_it", "✨ Got it!"), "speech", 1.8);
                curVo.hopT = 0.50;
              }
              v.carrying = null;
              this._say(v, this._tr("bub.here", "🤝 Here!"), "speech", 1.7);
              v.hopT = 0.45;
              v.timer = 1.5;
              v.afterTimer = () => {
                v.visitingPeerId = null;
                const fresh = this.crews.find((x) => x.id === fromId);
                if (!fresh) return;
                const home = this._getHome(fresh);
                v.waypoints = this._buildPathWaypoints(fresh, v, home);
                v.onArrive = () => { v.targetFacing = home.facing; };
              };
            };
          }
        }
      } else if (p.kind === "ask_live" || p.kind === "message") {
        // If already in a live huddle with this peer, do NOT bounce back!
        const hs = this._getHuddleState(fc);
        if (hs && hs.peer && hs.peer.id === p.to_id) return;
        const other = this.crews.find((c) => c.id === p.to_id);
        const vo = other ? this.visuals.get(other.id) : null;
        if (!other || !vo) return;
        if (v.timer > 0 && v.visitingPeerId === other.id) {
          v.timer = 1.8;
          return;
        }
        this._cancelPulseState(v);
        v.visitingPeerId = other.id;
        this._say(v, this._tr("bub.checking", "👀 Checking"), "thought", 1.8);
        // Walk up beside teammate without ever climbing onto the Center HUB table or Lounge Coffee Table!
        const ap = this._getApproachSpot(vo.x, vo.z, vo, other, 0.88, v.x, v.z);
        v.waypoints = this._buildPathWaypoints(fc, v, ap);
        v.onArrive = () => {
          const curVo = this.visuals.get(other.id);
          if (curVo) {
            v.targetFacing = Math.atan2(curVo.x - v.x, curVo.z - v.z);
            this._say(curVo, this._tr("bub.chat_here", "💬 Here!"), "speech", 1.6);
            curVo.hopT = 0.42;
          }
          this._say(v, this._tr("bub.synced", "🤝 Synced!"), "speech", 1.7);
          v.timer = 1.7;
          v.afterTimer = () => {
            v.visitingPeerId = null;
            const fresh = this.crews.find((x) => x.id === fromId);
            if (!fresh) return;
            const home = this._getHome(fresh);
            v.waypoints = this._buildPathWaypoints(fresh, v, home);
            v.onArrive = () => { v.targetFacing = home.facing; };
          };
        };
      } else if (p.kind === "report") {
        // Subagent physically RUNS INWARD carrying its glowing result cube to hand-deliver to Captain!
        const par = this.crews.find((c) => c.id === p.to_id);
        const vp = par ? this.visuals.get(par.id) : null;
        if (par && vp) {
          this._cancelPulseState(v);
          v.visitingPeerId = par.id;
          v.carrying = "memory";
          this._say(v, this._tr("bub.report", "📦 Report!"), "speech", 1.9);
          // Stop cleanly on the open front side facing Captain eye-to-eye (including when Captain is in Communal Lounge!)
          const ap = this._getApproachSpot(vp.x, vp.z, vp, par, 0.78, v.x, v.z);
          v.waypoints = this._buildPathWaypoints(fc, v, ap);
          v.onArrive = () => {
            const curVp = this.visuals.get(par.id);
            if (curVp) {
              v.targetFacing = Math.atan2(curVp.x - v.x, curVp.z - v.z);
              curVp.hopT = 0.55;
              this._say(curVp, this._tr("bub.got_it", "✨ Got it!"), "speech", 1.8);
            }
            v.carrying = null;
            this._say(v, this._tr("bub.handed", "🤝 Handed!"), "speech", 1.6);
            v.hopT = 0.50;
            v.timer = 1.25;
            v.afterTimer = () => {
              v.visitingPeerId = null;
              const fresh = this.crews.find((x) => x.id === fromId);
              if (!fresh) return;
              const home = this._getHome(fresh);
              v.waypoints = this._buildPathWaypoints(fresh, v, home);
              v.onArrive = () => { v.targetFacing = home.facing; };
            };
          };
        }
      }
    }

    project(x, y, z) {
      const cy = Math.cos(this.camYaw), sy = Math.sin(this.camYaw);
      const cp = Math.cos(this.camPitch), sp = Math.sin(this.camPitch);
      const py = y - 0.50;
      const rx = x * cy - z * sy, rz = x * sy + z * cy;
      const vy = py * cp - rz * sp, vz = this.camDist - py * sp - rz * cp;
      const aspect = this.width / Math.max(1, this.height);
      const fovMul = aspect < 0.82 ? lerp(1.24, 1.42, clamp((aspect - 0.50) / 0.32, 0, 1)) : 1.42;
      const persp = (Math.min(this.width, this.height) * fovMul) / Math.max(1.2, vz);
      return { sx: this.width * 0.5 + rx * persp, sy: this.height * 0.465 - vy * persp, scale: persp, depth: vz };
    }

    triggerBounce(kind, vx = 0, vy = 0, amp = 1.0) {
      const rawAmp = Number(amp);
      const rawVx = Number(vx);
      const a = Number.isFinite(rawAmp) ? clamp(rawAmp, 0.15, 1.10) : 1.0;
      const dirX = Number.isFinite(rawVx) ? clamp(rawVx / 1400, -1, 1) : 0;
      if (kind === "launch") {
        this._bounceSquash = Math.max(-0.09, this._bounceSquash - 0.065 * a);
        this._bounceSquashV -= 0.95 * a;
        this._bounceTiltV += dirX * 0.72 * a;
      } else if (kind === "wall_x") {
        this._bounceSquash = Math.max(-0.09, this._bounceSquash - 0.08 * a);
        this._bounceSquashV -= 1.15 * a;
        this._bounceTiltV += dirX * 0.85 * a;
      } else {
        // floor / ceil rubber-ball squash impact!
        this._bounceSquash = Math.min(0.09, this._bounceSquash + 0.08 * a);
        this._bounceSquashV += 1.10 * a;
        this._bounceTiltV -= dirX * 0.45 * a;
      }
    }

    update(rawDt) {
      const dt = Number.isFinite(rawDt) ? clamp(rawDt, 0, 0.05) : 0.033;
      this.simTime += dt;
      if (
        Math.abs(this._bounceSquash) > 0.0005 || Math.abs(this._bounceSquashV) > 0.005
        || Math.abs(this._bounceTilt) > 0.0005 || Math.abs(this._bounceTiltV) > 0.005
      ) {
        const sub = Math.min(dt, 0.033);
        const kS = 240, cS = 14;
        const aS = -kS * this._bounceSquash - cS * this._bounceSquashV;
        this._bounceSquashV += aS * sub;
        this._bounceSquash += this._bounceSquashV * sub;
        const kT = 170, cT = 13;
        const aT = -kT * this._bounceTilt - cT * this._bounceTiltV;
        this._bounceTiltV += aT * sub;
        this._bounceTilt += this._bounceTiltV * sub;
        if (
          Math.abs(this._bounceSquash) < 0.0008 && Math.abs(this._bounceSquashV) < 0.008
          && Math.abs(this._bounceTilt) < 0.0008 && Math.abs(this._bounceTiltV) < 0.008
        ) {
          this._bounceSquash = 0; this._bounceSquashV = 0;
          this._bounceTilt = 0; this._bounceTiltV = 0;
        }
      }
      this.camYaw = lerpAngle(this.camYaw, this.targetYaw, 1 - Math.exp(-6 * dt));
      this.camPitch = lerp(this.camPitch, this.targetPitch, 1 - Math.exp(-6 * dt));
      this.camDist = lerp(this.camDist, this.targetDist, 1 - Math.exp(-6 * dt));

      // Derive Archive Ghost active target dynamically each frame so interrupts/disconnects NEVER leave Ghost stuck on!
      let archiveReadingNow = false;
      let archiveWalkingNow = false;
      for (const c of this.crews) {
        const v = this.visuals.get(c.id);
        if (!v || !v.archiveVisit) continue;
        if (v.timer > 0) archiveReadingNow = true;
        else if (v.pulseWalk && v.waypoints && v.waypoints.length > 0) archiveWalkingNow = true;
      }
      this.archiveGhost.target = archiveReadingNow ? 1 : 0;
      if (archiveReadingNow || archiveWalkingNow) {
        this.archiveGhost.linger = Math.max(this.archiveGhost.linger || 0, 1.8);
      } else {
        this.archiveGhost.linger = Math.max(0, (this.archiveGhost.linger || 0) - dt);
      }
      this.archiveGhost.active = lerp(this.archiveGhost.active, this.archiveGhost.target, 1 - Math.exp(-7 * dt));
      const archiveRevTarget = (this.archiveGhost.target > 0 || this.archiveGhost.linger > 0) ? 1 : 0;
      this.archiveGhost.reveal = lerp(this.archiveGhost.reveal || 0, archiveRevTarget, 1 - Math.exp(-6.5 * dt));

      let localWanted = false, localActive = false, localLabel = this._tr("stage.local_ai", "LOCAL AI");
      let webWanted = false, webActive = false, webLabel = this._tr("stage.searching", "Searching");
      const activeLocalItems = [];
      for (const sl of (this._standaloneLocalAi || [])) {
        if (sl.zone === "working") {
          localWanted = true;
          localActive = true;
          activeLocalItems.push(sl);
        }
      }
      if (activeLocalItems.length === 1) {
        const sl0 = activeLocalItems[0];
        const rawN = String(sl0.full_name || sl0.name || "").trim();
        const single = rawN.replace(/^ComfyUI\s*[·-]\s*GPU$/i, "ComfyUI").replace(/^SD Forge\s*[·-]\s*GPU$/i, "SD Forge").trim();
        let suffix = "";
        if (typeof sl0.progress_pct === "number" && sl0.progress_pct > 0 && sl0.progress_pct <= 1) {
          suffix = ` ${Math.round(sl0.progress_pct * 100)}%`;
        } else {
          const mq = /\(\+\d+\s*q\)/i.exec(String(sl0.detail || ""));
          if (mq) suffix = ` ${mq[0]}`;
        }
        localLabel = (this.privacyMode === "minimal" || /^crew\s*#\d+$/i.test(single))
          ? this._tr("stage.local_ai", "LOCAL AI")
          : (`${trimLabel(single, 14)}${suffix}` || this._tr("stage.local_ai", "LOCAL AI"));
      } else if (activeLocalItems.length > 1) {
        if (this.privacyMode === "minimal") {
          localLabel = `${this._tr("stage.local_ai", "LOCAL AI")} (${activeLocalItems.length})`;
        } else {
          const brands = activeLocalItems.map((sl) => String(sl.full_name || sl.name || "").split(/\s*[·-]\s*/)[0].trim()).filter(Boolean);
          const uniq = Array.from(new Set(brands));
          localLabel = trimLabel(uniq.slice(0, 2).join(" + "), 18) || this._tr("stage.local_ai", "LOCAL AI");
        }
      }
      for (const c of this.crews) {
        if (c.zone !== "working") continue;
        const v = this.visuals.get(c.id);
        if (!v) continue;
        if (c.activity === "local_ai" && c.source !== "local_ai") {
          localWanted = true;
          if (activeLocalItems.length === 0) {
            if (this.privacyMode !== "minimal") {
              const d = String(c.detail || "").trim();
              const mWan = /\bwan\s*(2(?:\.\d)?)\b/i.exec(d);
              if (mWan) localLabel = `Wan ${mWan[1]}`;
              else if (/whisper/i.test(d)) localLabel = "Whisper";
              else if (/ollama/i.test(d)) localLabel = "Ollama";
              else if (/comfy/i.test(d)) localLabel = "ComfyUI";
              else if (c.source === "lmstudio") localLabel = c.model ? trimLabel(`LM · ${c.model}`, 16) : "LM Studio";
              else if (/lm\s?studio/i.test(d)) localLabel = "LM Studio";
              else if (!this._standaloneLocalAi.length && d && !/^running\s+local\s+gpu\s+ai$/i.test(d)) {
                const locD = global.IdleCrewsI18n ? global.IdleCrewsI18n.localizeDetail(this.lang || "en", d) : d;
                localLabel = trimLabel(String(locD).replace(/^[\p{Extended_Pictographic}\uFE0E\uFE0F\u200D\s]+/u, ""), 15);
              }
            }
          } else if (activeLocalItems.length === 1 && c.source === "lmstudio") {
            const a0 = activeLocalItems[0];
            const isSameLm = (a0.id === "local-lmstudio" || a0.tool === "lmstudio");
            const brand0 = String(a0.full_name || a0.name || "").split(/\s*[·-]\s*/)[0].trim();
            if (!isSameLm && brand0 && !/^lm/i.test(brand0)) {
              localLabel = this.privacyMode === "minimal"
                ? `${this._tr("stage.local_ai", "LOCAL AI")} (2)`
                : trimLabel(`${brand0} + LM`, 18);
            }
          }
          if (Math.hypot(v.x - this.localAiPos.x, v.z - this.localAiPos.z) < 1.75) {
            localActive = true;
          }
        } else if (c.activity === "web") {
          webWanted = true;
          const d = String(c.detail || "").replace(/^Web:\s*/i, "").trim();
          if (d && !/^(searching|browsing)\s+web$/i.test(d)) {
            const locW = global.IdleCrewsI18n ? global.IdleCrewsI18n.localizeDetail(this.lang || "en", d) : d;
            webLabel = trimLabel(String(locW).replace(/^[\p{Extended_Pictographic}\uFE0E\uFE0F\u200D\s]+/u, ""), 15);
          }
          if (Math.hypot(v.x - this.webPos.x, v.z - this.webPos.z) < 1.75) {
            webActive = true;
          }
        }
      }
      if (localWanted) this.localAiStation.linger = 2.2;
      else this.localAiStation.linger = Math.max(0, (this.localAiStation.linger || 0) - dt);
      this.localAiStation.reveal = lerp(this.localAiStation.reveal || 0, (localWanted || this.localAiStation.linger > 0) ? 1 : 0, 1 - Math.exp(-6.5 * dt));
      this.localAiStation.target = localActive ? 1 : 0;
      if (localWanted) this.localAiStation.label = localLabel;
      this.localAiStation.active = lerp(this.localAiStation.active, this.localAiStation.target, 1 - Math.exp(-6.5 * dt));

      if (webWanted) this.webStation.linger = 2.2;
      else this.webStation.linger = Math.max(0, (this.webStation.linger || 0) - dt);
      this.webStation.reveal = lerp(this.webStation.reveal || 0, (webWanted || this.webStation.linger > 0) ? 1 : 0, 1 - Math.exp(-6.5 * dt));
      this.webStation.target = webActive ? 1 : 0;
      if (webWanted) this.webStation.label = webLabel;
      this.webStation.active = lerp(this.webStation.active, this.webStation.target, 1 - Math.exp(-6.5 * dt));

      // 70ms hover dwell debounce: instant feel on pause, zero flicker on fast sweeps!
      if (this.hoveredId) {
        if (this.hoveredId === this._hoverCandidateId) {
          this._hoverDwellSec += dt;
          if (this._hoverDwellSec >= 0.07) {
            this.expandedId = this.hoveredId;
          }
        } else {
          this._hoverCandidateId = this.hoveredId;
          this._hoverDwellSec = 0;
        }
      } else {
        this._hoverCandidateId = null;
        this._hoverDwellSec = 0;
        this.expandedId = null;
      }
      this._expandT = lerp(this._expandT, this.expandedId ? 1 : 0, 1 - Math.exp(-16 * dt));

      for (let i = this.beams.length - 1; i >= 0; i--) {
        this.beams[i].life -= dt;
        if (this.beams[i].life <= 0) this.beams.splice(i, 1);
      }

      for (let i = this.pings.length - 1; i >= 0; i--) {
        const pg = this.pings[i];
        pg.t += dt;
        if (pg.t >= pg.dur) {
          const vo = this.visuals.get(pg.toId);
          if (vo) {
            vo.hopT = Math.max(vo.hopT, 0.38);
            if (vo.emoteTimer <= 0.15) {
              this._say(vo, "❗", "speech", 1.3);
            }
          }
          this.pings.splice(i, 1);
        }
      }

      for (const c of this.crews) {
        const v = this.visuals.get(c.id);
        if (!v) continue;
        v._lastDt = dt;
        const hs = this._getHuddleState(c);
        const inHuddle = Boolean(hs && hs.state === "huddle");
        v.spawnT = Math.min(1, v.spawnT + dt * 2.5);
        v.hopT = Math.max(0, v.hopT - dt * 2.6);
        v.emoteTimer = Math.max(0, v.emoteTimer - dt);
        const isExp = this.expandedId === c.id;
        // Hovering a chilling or snoozing HUB bean wakes it up with a warm quick wave!
        if (isExp && !v.wasHovered && !c.is_subagent && c.zone === "ready" && !inHuddle && !v.moving) {
          if ((v.waveTimer || 0) <= 0.1 && !(v.inLounge && v.idleState === "snooze")) {
            v.hopT = Math.max(v.hopT, v.inLounge ? 0.22 : 0.36);
            v.waveTimer = v.inLounge ? 1.4 : 1.9;
            v.idleState = "relax";
            v.idleLookId = null;
            this._say(
              v,
              v.inLounge ? this._tr("stage.hi_lounge", "😊 Hi~") : this._tr("stage.hi_hub", "👋 Hi!"),
              "speech",
              1.5
            );
          }
        }
        v.wasHovered = isExp;
        v.hoverT = lerp(v.hoverT || 0, isExp ? 1 : 0, 1 - Math.exp(-13 * dt));
        const hE = easeOut(v.hoverT);
        // Smooth bullet-time orbit slowdown while inspecting a crew so every ring glyph is easy to read!
        v.orbitPhase = (v.orbitPhase || 0) + dt * (1.15 - 0.62 * hE);
        v.ringPhase = (v.ringPhase || 0) + dt * (0.75 - 0.35 * hE);
        const atHomeWork = c.zone === "working" && !inHuddle && !v.moving && v.timer <= 0 && !v.carrying;
        v.auraAlpha = lerp(v.auraAlpha, atHomeWork ? 1 : 0, 1 - Math.exp(-7 * dt));
        v.blink -= dt;
        if (v.blink < -0.14) v.blink = 2.4 + Math.random() * 4;

        // Cozy zero-token post-completion lifecycle:
        // 1) Freshly done (0..50s) -> stands at Center HUB greeting you with unread badge
        // 2) Clicked OR after 50s -> trots smoothly to the dedicated Front Communal Lounge Zone to chill together!
        if (!c.is_subagent && c.zone === "ready" && !inHuddle && !v.moving && v.timer <= 0 && !v.pulseWalk && !v.visitingPeerId) {
          if (v.readySince === null || v.readySince === undefined) v.readySince = this.simTime;
          const idleAge = this.simTime - v.readySince;
          if (!v.inLounge && idleAge >= 50.0 && !v.carrying) {
            v.inLounge = true;
            this._ensureLoungeSlot(c, v);
            v.waveTimer = 0;
            const lh = this._getLoungeSpot(c);
            this._say(v, this._tr("stage.resting", "☕ Resting~"), "thought", 2.0);
            v.waypoints = this._buildLoungeApproachWaypoints(v, lh, c.id);
            v.onArrive = () => {
              v.targetFacing = lh.facing;
              v.hopT = 0.32;
              v.idleState = "relax";
              v.idleTimer = 1.8 + Math.random() * 2.2;
              v.idlePhase = 0;
              v.idleLookId = null;
            };
          } else if ((v.waveTimer || 0) > 0) {
            v.waveTimer = Math.max(0, v.waveTimer - dt);
          } else {
            v.idlePhase = (v.idlePhase || 0) + dt;
            v.idleTimer = (v.idleTimer || 0) - dt;
            if (v.idleTimer <= 0) {
              const prevMood = v.idleState || "relax";
              const allNeighbors = this.crews.filter((o) => {
                if (o.id === c.id || o.is_subagent) return false;
                const ov = this.visuals.get(o.id);
                return ov && Math.hypot(ov.x - v.x, ov.z - v.z) < 3.2;
              });
              const loungeBuddies = v.inLounge
                ? allNeighbors.filter((o) => { const ov = this.visuals.get(o.id); return ov && ov.inLounge && !ov.moving && (ov.sitT || 0) >= 0.7; })
                : [];
              const relaxLoungeBuddies = loungeBuddies.filter((o) => {
                const ov = this.visuals.get(o.id);
                return ov && (ov.idleState === "relax" || !ov.idleState);
              });
              // Restrict synchronized mug-clink toast to SAME-ROW ADJACENT lounge neighbors (< 1.45u, |dz| < 0.55)
              const toastLoungeBuddies = relaxLoungeBuddies.filter((o) => {
                const ov = this.visuals.get(o.id);
                return ov && Math.hypot(ov.x - v.x, ov.z - v.z) < 1.45 && Math.abs(ov.z - v.z) < 0.55;
              });
              const neighbors = loungeBuddies.length > 0 ? loungeBuddies : allNeighbors;
              const pool = [
                { s: "relax", w: v.inLounge ? 28 : 44, lo: 4.5, hi: 8.0 },
                { s: "stretch", w: prevMood === "stretch" ? 2 : 13, lo: 3.3, hi: 4.2 },
                { s: "sip", w: prevMood === "sip" ? 2 : (v.inLounge ? 20 : 16), lo: 4.2, hi: 5.5 },
              ];
              if (v.inLounge) {
                pool.push({ s: "vibe", w: prevMood === "vibe" ? 2 : 20, lo: 5.0, hi: 7.5 });
                pool.push({ s: "snack", w: prevMood === "snack" ? 2 : 18, lo: 4.4, hi: 5.8 });
              }
              if (toastLoungeBuddies.length > 0) {
                pool.push({ s: "toast", w: prevMood === "toast" ? 2 : 24, lo: 4.0, hi: 4.6 });
              }
              if (neighbors.length > 0) {
                pool.push({ s: "look_friend", w: prevMood === "look_friend" ? 3 : (loungeBuddies.length > 0 ? 22 : 16), lo: 4.0, hi: 5.8 });
              }
              if (v.inLounge || idleAge > 35.0) {
                pool.push({ s: "snooze", w: prevMood === "snooze" ? 5 : (v.inLounge ? 24 : 15), lo: 7.0, hi: 11.0 });
              }
              const totalW = pool.reduce((acc, it) => acc + it.w, 0);
              let pick = Math.random() * totalW, chosen = pool[0];
              for (const it of pool) {
                pick -= it.w;
                if (pick <= 0) { chosen = it; break; }
              }
              v.idleState = chosen.s;
              v.idleDur = chosen.lo + Math.random() * (chosen.hi - chosen.lo);
              v.idleTimer = v.idleDur;
              v.idlePhase = 0;
              if (chosen.s === "toast" && toastLoungeBuddies.length > 0) {
                const buddy = toastLoungeBuddies[Math.floor(Math.random() * toastLoungeBuddies.length)];
                const bv = this.visuals.get(buddy.id);
                v.idleLookId = buddy.id;
                // Lock toastSide ONCE on mood entry based on seat facing so mug NEVER teleports left<->right mid-clink!
                const myLh = this._getLoungeSpot(c);
                const myF = myLh ? myLh.facing : v.facing;
                if (bv) {
                  const localDxSelf = (bv.x - v.x) * Math.cos(myF) - (bv.z - v.z) * Math.sin(myF);
                  v.toastSide = localDxSelf < 0 ? -1 : 1;
                  const bLh = this._getLoungeSpot(buddy);
                  const bF = bLh ? bLh.facing : bv.facing;
                  const localDxBud = (v.x - bv.x) * Math.cos(bF) - (v.z - bv.z) * Math.sin(bF);
                  bv.toastSide = localDxBud < 0 ? -1 : 1;
                  bv.idleState = "toast";
                  bv.idleDur = v.idleDur;
                  bv.idleTimer = v.idleDur;
                  bv.idlePhase = 0;
                  bv.idleLookId = c.id;
                }
                this._say(v, this._tr("bub.toast", "🥂 Cheers!"), "speech", 2.1);
              } else if (chosen.s === "look_friend" && neighbors.length > 0) {
                const buddy = neighbors[Math.floor(Math.random() * neighbors.length)];
                v.idleLookId = buddy.id;
                const bv = this.visuals.get(buddy.id);
                if (v.inLounge && bv && bv.inLounge && !bv.moving && (bv.sitT || 0) >= 0.7 && (bv.idleState === "relax" || !bv.idleState)) {
                  // Invite resting lounge buddy into a true two-way cozy chat!
                  bv.idleState = "look_friend";
                  bv.idleDur = v.idleDur;
                  bv.idleTimer = v.idleDur;
                  bv.idlePhase = 0;
                  bv.idleLookId = c.id;
                  this._say(v, this._tr("bub.chat_lounge", "💬 Cozy chat~"), "speech", 1.9);
                } else {
                  this._say(v, "😊", "speech", 1.5);
                }
              } else {
                v.idleLookId = null;
                if (chosen.s === "stretch") this._say(v, this._tr("bub.stretch", "😌 Ahh~"), "thought", 1.8);
                else if (chosen.s === "sip") this._say(v, this._tr("bub.sip", "☕ Break"), "thought", 2.0);
                else if (chosen.s === "vibe") this._say(v, this._tr("bub.vibe", "🎵 Vibing~"), "thought", 2.0);
                else if (chosen.s === "snack") this._say(v, this._tr("bub.snack", "🍩 Snack time~"), "thought", 2.0);
              }
            }
          }
        } else if (c.zone !== "ready") {
          v.waveTimer = 0;
          v.readySince = null;
          v.inLounge = false;
          v.idleState = "relax";
          v.idleLookId = null;
        }

        // Smooth summon-on-demand 3D cushion & sitting transition (fast vanish on wake-up so crew never clips backrest!)
        const lhSpot = !c.is_subagent ? this._getLoungeSpot(c) : null;
        const atLounge = Boolean(lhSpot && Math.hypot(v.x - lhSpot.x, v.z - lhSpot.z) <= 0.35);
        const wantCushion = !c.is_subagent && c.zone === "ready" && Boolean(v.inLounge) && !inHuddle;
        const wantSit = wantCushion && !v.moving && v.timer <= 0 && atLounge;
        v.loungeReveal = lerp(v.loungeReveal || 0, wantCushion ? 1 : 0, 1 - Math.exp((wantCushion ? -7 : -18) * dt));
        v.sitT = lerp(v.sitT || 0, wantSit ? 1 : 0, 1 - Math.exp(-9 * dt));
        if (!v.inLounge && (v.loungeReveal || 0) <= 0.02) {
          v.loungeSlot = null;
        }

        // Subtle variation while politely waiting for a busy teammate
        if (hs && hs.state === "waiting" && !v.moving) {
          v.waitTimer = (v.waitTimer || 0) - dt;
          if (v.waitTimer <= 0) {
            const styles = ["glance", "relax", "tap"];
            v.waitStyle = styles[Math.floor(Math.random() * styles.length)];
            v.waitTimer = 3.0 + Math.random() * 2.5;
          }
        }

        // Periodic live work thought cloud during long continuous thinking/coding/running streaks (zero spam when crowded!)
        if (c.zone === "working" && !v.moving && !inHuddle && !(hs && hs.state === "waiting") && v.timer <= 0 && !v.carrying) {
          v.workBubbleTimer = (v.workBubbleTimer ?? 6.5) - dt;
          if (v.workBubbleTimer <= 0) {
            const workingCount = this.crews.filter((x) => x.zone === "working").length;
            if (v.emoteTimer <= 0.05 && (workingCount <= 5 || c.id === this.focusedId)) {
              this._say(v, this._workBubbleText(c, true), "thought", 2.7);
            }
            v.workBubbleTimer = 7.2 + Math.random() * 4.2;
          }
        }

        const atRimStation = Boolean(this._getRimStationTarget(c));
        const homeSpot = (!c.is_subagent && c.project && c.zone === "working" && !inHuddle && !atRimStation) ? this._getHome(c) : null;
        const onProjectIsland = Boolean(homeSpot && Math.hypot(v.x - homeSpot.x, v.z - homeSpot.z) < 0.48);
        const targetYFloor = onProjectIsland ? 0.085 : 0;
        v.yFloor = lerp(v.yFloor, targetYFloor, 1 - Math.exp(-10 * dt));

        if (v.waypoints.length > 0) {
          const wp = v.waypoints[0];
          const stepRes = this._stepWithAvoidance(c, v, wp, dt, hs);
          if (stepRes) {
            if (stepRes === true) {
              v.x = wp.x; v.z = wp.z;
            }
            v.waypoints.shift();
            v._avoidSide = 0;
            v.walkStall = 0;
            v._wpBestDist = null;
            if (v.waypoints.length === 0) {
              v.moving = false;
              v.squeezeT = 0;
              v._squeezeBubDone = false;
              const cb = v.onArrive; v.onArrive = null;
              if (cb) cb();
            }
          }
        } else {
          v.moving = false;
          v._avoidSide = 0;
          v.walkStall = 0;
          v._wpBestDist = null;
          v.squeezeT = lerp(v.squeezeT || 0, 0, 1 - Math.exp(-12 * dt));
          v._squeezeBubDone = false;
          // Face-to-face eye contact when huddling, friendly glance when resting at HUB/Lounge, or warm wave toward viewer!
          let desiredFacing = v.targetFacing;
          if (!c.is_subagent && c.zone === "ready" && v.timer <= 0) {
            const restBaseFacing = (v.inLounge && lhSpot) ? lhSpot.facing : this.camYaw;
            const clampToSofa = (ang) => {
              const delta = Math.atan2(Math.sin(ang - restBaseFacing), Math.cos(ang - restBaseFacing));
              return restBaseFacing + clamp(delta, -0.34, 0.34);
            };
            if (v.inLounge) {
              if ((v.waveTimer || 0) > 0) {
                // Seated hover-wave turns politely toward camera within sofa armrest bounds (zero backrest clipping!)
                desiredFacing = clampToSofa(this.camYaw);
              } else if ((v.idleState === "look_friend" || v.idleState === "toast") && v.idleLookId) {
                const fv = this.visuals.get(v.idleLookId);
                desiredFacing = fv ? clampToSofa(Math.atan2(fv.x - v.x, fv.z - v.z)) : restBaseFacing;
              } else if (v.idleState === "relax") {
                desiredFacing = restBaseFacing + Math.sin(this.simTime * 0.65 + v.seed) * 0.22;
              } else {
                desiredFacing = restBaseFacing;
              }
            } else if ((v.waveTimer || 0) <= 0 && v.idleState === "look_friend" && v.idleLookId) {
              const fv = this.visuals.get(v.idleLookId);
              desiredFacing = fv ? Math.atan2(fv.x - v.x, fv.z - v.z) : restBaseFacing;
            } else if ((v.waveTimer || 0) <= 0 && v.idleState === "relax") {
              desiredFacing = restBaseFacing + Math.sin(this.simTime * 0.65 + v.seed) * 0.22;
            } else {
              desiredFacing = this.camYaw;
            }
          }
          if (hs && hs.peer) {
            const pv = this.visuals.get(hs.peer.id);
            if (pv) desiredFacing = Math.atan2(pv.x - v.x, pv.z - v.z);
          } else if (v.visitingPeerId) {
            const pv = this.visuals.get(v.visitingPeerId);
            if (pv) desiredFacing = Math.atan2(pv.x - v.x, pv.z - v.z);
          } else {
            const visitor = this.crews.find((x) => {
              const xv = this.visuals.get(x.id);
              return xv && xv.visitingPeerId === c.id && Math.hypot(xv.x - v.x, xv.z - v.z) < 1.45;
            });
            const vv = visitor ? this.visuals.get(visitor.id) : null;
            if (vv) desiredFacing = Math.atan2(vv.x - v.x, vv.z - v.z);
          }
          v.facing = lerpAngle(v.facing, desiredFacing, 1 - Math.exp(-7 * dt));
          if (v.timer > 0) {
            v.timer -= dt;
            if (v.timer <= 0 && v.afterTimer) {
              const nx = v.afterTimer; v.afterTimer = null; nx();
            }
          }
        }
      }

      // Smooth summon-on-demand Communal Lounge Patio (shared rug, coffee table & floor lamp)
      let wantLoungeZone = false;
      for (const c of this.crews) {
        if (c.is_subagent) continue;
        const v = this.visuals.get(c.id);
        if (v && (v.inLounge || (v.loungeReveal || 0) > 0.04)) {
          wantLoungeZone = true;
          break;
        }
      }
      this.loungeZoneReveal = lerp(this.loungeZoneReveal || 0, wantLoungeZone ? 1 : 0, 1 - Math.exp(-6.5 * dt));
      if (wantLoungeZone) {
        const rt = this._computeLoungeRugTarget();
        const rugK = 1 - Math.exp(-7 * dt);
        this._loungeRugHalfW = lerp(this._loungeRugHalfW || rt.halfW, rt.halfW, rugK);
        this._loungeRugHalfZ = lerp(this._loungeRugHalfZ || rt.halfZ, rt.halfZ, rugK);
        this._loungeRugCenterZ = lerp(this._loungeRugCenterZ || rt.centerZ, rt.centerZ, rugK);
      }
    }

    _stepWithAvoidance(c, v, wp, dt, hs) {
      const maxR = Math.max(1.4, this.floorR - 0.16);
      let wpX = wp.x, wpZ = wp.z;
      const wpR = Math.hypot(wpX, wpZ);
      if (wpR > maxR) {
        wpX = (wpX / wpR) * maxR;
        wpZ = (wpZ / wpR) * maxR;
        wp.x = wpX;
        wp.z = wpZ;
      }
      const dx = wpX - v.x, dz = wpZ - v.z;
      const d = Math.hypot(dx, dz);
      const stall = v.walkStall || 0;
      if (d <= 0.055 || (d <= 0.16 && stall > 0.85)) return true;
      if (stall > 5.5) return "abort";

      const dirX = dx / d, dirZ = dz / d;
      const crewR = c.is_subagent ? 0.21 : 0.25;

      // Progressive Squeeze-Through state:
      // - Normal traffic (1..9 loungers): stall stays < 0.55s -> squeezeT = 0 (strict solid sofa routing!)
      // - ONLY activates when genuinely near a crowded armchair or teammate (NEVER when curving around Center HUB table!).
      // - Keeps tactile soft-chair resistance + cute slow shuffle all the way through tight gaps (zero ghost-gliding!).
      const baseChairR = 0.34 + crewR;
      let nearOtherChair = false;
      let nearOtherCrew = false;
      for (const oc of this.crews) {
        if (oc.id === c.id) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov) continue;
        if (Math.hypot(v.x - ov.x, v.z - ov.z) < 0.85) nearOtherCrew = true;
        if (!oc.is_subagent && (ov.loungeReveal || 0) > 0.22) {
          const olh = this._getLoungeSpot(oc);
          if (Math.hypot(v.x - olh.x, v.z - olh.z) < baseChairR + 0.26) {
            nearOtherChair = true;
          }
        }
      }
      const nearCrowd = nearOtherChair || nearOtherCrew;
      const prevSq = clamp(v.squeezeT || 0, 0, 1);
      let sq = prevSq;
      if (nearCrowd && stall > 0.45) {
        const targetSq = clamp((stall - 0.45) / 0.95, 0, 1);
        sq = Math.max(prevSq, targetSq);
      } else if (!nearCrowd && sq > 0) {
        sq = lerp(sq, 0, 1 - Math.exp(-7 * dt));
        if (sq < 0.03) {
          sq = 0;
          v._squeezeBubDone = false;
        }
      }
      v.squeezeT = sq;
      if (sq >= 0.36 && nearCrowd && !v._squeezeBubDone) {
        v._squeezeBubDone = true;
        this._say(v, this._tr("bub.squeeze", "😅 Excuse me~"), "speech", 2.1);
      }

      // 1. Collect solid furniture obstacles (HUB Table, Coffee Table & Rim Pedestals ALWAYS stay 100% hard;
      //    armchairs stay 100% hard normally and gently yield to tactile squeeze radius only when boxed in!)
      const solids = [
        { x: 0, z: 0, r: this.tableR + crewR, isChair: false },
      ];
      if ((this.loungeZoneReveal || 0) > 0.22 && this.loungeTablePos) {
        const tRad = 0.33 + crewR;
        if (Math.hypot(wp.x - this.loungeTablePos.x, wp.z - this.loungeTablePos.z) > tRad + 0.04) {
          solids.push({ x: this.loungeTablePos.x, z: this.loungeTablePos.z, r: tRad, isChair: false });
        }
      }
      const effChairR = lerp(baseChairR, 0.20, sq);
      for (const oc of this.crews) {
        if (oc.is_subagent) continue;
        // Avoid our OWN armchair while routing around to its front approach waypoint (only step inside on final seat waypoint!)
        if (oc.id === c.id && (!v.waypoints || v.waypoints.length <= 1)) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov || (ov.loungeReveal || 0) <= 0.22) continue;
        const lh = this._getLoungeSpot(oc);
        if (Math.hypot(wp.x - lh.x, wp.z - lh.z) > effChairR + 0.04) {
          solids.push({ x: lh.x, z: lh.z, r: effChairR, isChair: true });
        }
      }
      if (this.archiveGhost.reveal > 0.22) {
        const r = 0.36 + crewR;
        if (Math.hypot(wp.x - this.archivePos.x, wp.z - this.archivePos.z) > r + 0.15) {
          solids.push({ x: this.archivePos.x, z: this.archivePos.z, r, isChair: false });
        }
      }
      if (this.localAiStation.reveal > 0.22) {
        const r = 0.42 + crewR;
        if (Math.hypot(wp.x - this.localAiPos.x, wp.z - this.localAiPos.z) > r + 0.15) {
          solids.push({ x: this.localAiPos.x, z: this.localAiPos.z, r, isChair: false });
        }
      }
      if (this.webStation.reveal > 0.22) {
        const r = 0.36 + crewR;
        if (Math.hypot(wp.x - this.webPos.x, wp.z - this.webPos.z) > r + 0.15) {
          solids.push({ x: this.webPos.x, z: this.webPos.z, r, isChair: false });
        }
      }

      let steerX = dirX, steerZ = dirZ;
      const rightX = dirZ, rightZ = -dirX; // Right-hand normal of travel direction

      // 2. Smooth tangential look-ahead steering around solid furniture
      for (let i = 0; i < solids.length; i++) {
        const obs = solids[i];
        const toX = obs.x - v.x, toZ = obs.z - v.z;
        const obsDist = Math.hypot(toX, toZ);
        const along = toX * dirX + toZ * dirZ;
        const lookDist = Math.min(d + 0.15, obs.r + 1.25);
        if (along < -0.18 || along > lookDist) continue;
        const perp = toX * rightX + toZ * rightZ;
        const clearR = obs.r + 0.16;
        if (Math.abs(perp) >= clearR) continue;
        const obsRadFromCenter = Math.hypot(obs.x, obs.z);
        const isRimObstacle = obsRadFromCenter > 0.5 && (obsRadFromCenter + obs.r > maxR - 0.04);
        let side;
        if (isRimObstacle) {
          // Rim sofas & stations sit near the floating stage cliff -> always curve around the INWARD (center-side) hallway!
          const inDotRight = (-obs.x) * rightX + (-obs.z) * rightZ;
          side = inDotRight >= 0 ? 1 : -1;
        } else if (Math.abs(perp) < 0.08) {
          if (!v._avoidSide) v._avoidSide = (v.seed > 3.14 ? 1 : -1);
          side = v._avoidSide;
        } else if (obsDist < obs.r + 0.45 && v._avoidSide && Math.abs(perp) < 0.24) {
          side = v._avoidSide;
        } else {
          side = perp > 0 ? -1 : 1;
          if (obsDist < obs.r + 0.65) v._avoidSide = side;
        }
        const prox = clamp(1 - Math.max(0, obsDist - obs.r) / 1.25, 0, 1);
        const pen = clamp(1 - Math.abs(perp) / clearR, 0, 1);
        const chairYield = obs.isChair ? (1 - 0.72 * sq) : 1.0;
        const w = (0.75 + 1.85 * prox) * (0.45 + 0.85 * pen) * chairYield;
        steerX += rightX * side * w;
        steerZ += rightZ * side * w;
      }

      // 3. Polite soft crew-to-crew avoidance (curves around teammates; eases smoothly to cute shoulder-squeeze if boxed in!)
      const squeeze = Math.min(
        clamp(1 - Math.max(0, stall - 0.35) / 0.85, 0.08, 1.0),
        lerp(1.0, 0.08, sq)
      );
      const hudPeerId = hs && hs.peer ? hs.peer.id : null;
      for (const oc of this.crews) {
        if (oc.id === c.id) continue;
        const ov = this.visuals.get(oc.id);
        if (!ov) continue;
        const isPartner = (
          oc.id === hudPeerId
          || oc.id === v.visitingPeerId
          || oc.id === c.parent_id
          || c.id === oc.parent_id
        );
        // Never detour away from a partner we're stepping right up to greet
        if (isPartner && d < 0.65) continue;
        const softR = isPartner ? 0.42 : ((c.is_subagent || oc.is_subagent) ? 0.48 : 0.58);
        const toX = ov.x - v.x, toZ = ov.z - v.z;
        const obsDist = Math.hypot(toX, toZ);
        if (obsDist > softR + 1.15) continue;
        const along = toX * dirX + toZ * dirZ;
        if (along > -0.10 && along < Math.min(d + 0.15, softR + 1.05)) {
          const perp = toX * rightX + toZ * rightZ;
          const clearR = softR + 0.14;
          if (Math.abs(perp) < clearR) {
            // Right-hand rule (+1) on dead head-on encounters -> two oncoming crews pass cleanly on opposite sides!
            const side = Math.abs(perp) < 0.06 ? 1 : (perp > 0 ? -1 : 1);
            const prox = clamp(1 - Math.max(0, obsDist - softR) / 1.05, 0, 1);
            const pen = clamp(1 - Math.abs(perp) / clearR, 0, 1);
            const w = (0.45 + 1.15 * prox) * (0.40 + 0.75 * pen) * squeeze;
            steerX += rightX * side * w;
            steerZ += rightZ * side * w;
          }
        }
        if (obsDist < softR && obsDist > 0.001) {
          const push = ((softR - obsDist) / softR) * 1.25 * squeeze;
          steerX -= (toX / obsDist) * push;
          steerZ -= (toZ / obsDist) * push;
        }
      }

      const sLen = Math.hypot(steerX, steerZ);
      const vx = sLen > 0.001 ? steerX / sLen : dirX;
      const vz = sLen > 0.001 ? steerZ / sLen : dirZ;
      // Gently slow down into a cute careful shimmy-shuffle while squeezing through tight sofa/crowd gaps!
      const moveSpeed = lerp(3.1, 1.35, sq);
      const step = Math.min(d, dt * moveSpeed);
      const prevX = v.x, prevZ = v.z;
      v.x += vx * step;
      v.z += vz * step;

      // 4. Hard post-step resolution against solid furniture + floating stage cliff (2 passes so rim sofas & edge BOTH hold!)
      for (let pass = 0; pass < 2; pass++) {
        const sr0 = Math.hypot(v.x, v.z);
        if (sr0 > maxR) {
          v.x = (v.x / sr0) * maxR;
          v.z = (v.z / sr0) * maxR;
        }
        for (let i = 0; i < solids.length; i++) {
          const obs = solids[i];
          const rx = v.x - obs.x, rz = v.z - obs.z;
          const rd = Math.hypot(rx, rz);
          if (rd < obs.r) {
            const obsRad = Math.hypot(obs.x, obs.z);
            const pxOut = rd > 0.001 ? obs.x + (rx / rd) * obs.r : obs.x + dirX * obs.r;
            const pzOut = rd > 0.001 ? obs.z + (rz / rd) * obs.r : obs.z + dirZ * obs.r;
            if (obsRad > 0.5 && Math.hypot(pxOut, pzOut) > maxR) {
              // Radial push would cross stage cliff -> slide smoothly around nearest inward-tangent shoulder (zero teleport!)
              const outX = obs.x / obsRad, outZ = obs.z / obsRad;
              const tanX = -outZ, tanZ = outX;
              const tSign = (rx * tanX + rz * tanZ) >= 0 ? 1 : -1;
              v.x = obs.x + (tSign * tanX * 0.88 - outX * 0.475) * obs.r;
              v.z = obs.z + (tSign * tanZ * 0.88 - outZ * 0.475) * obs.r;
            } else {
              v.x = pxOut;
              v.z = pzOut;
            }
          }
        }
      }

      // Smooth facing along actual curved travel vector & anti-deadlock progress tracker
      const actDx = v.x - prevX, actDz = v.z - prevZ;
      const faceDx = Math.hypot(actDx, actDz) > 0.002 ? actDx : dx;
      const faceDz = Math.hypot(actDx, actDz) > 0.002 ? actDz : dz;
      v.facing = lerpAngle(v.facing, Math.atan2(faceDx, faceDz), 1 - Math.exp(-12 * dt));
      v.moving = true;

      const newD = Math.hypot(wp.x - v.x, wp.z - v.z);
      // Monotonic best-distance progress tracker: catches BOTH dead stops AND tight back-and-forth orbit loops!
      if (v._wpBestDist === null || v._wpBestDist === undefined || v._wpBestDist > d + 0.5) {
        v._wpBestDist = d;
      }
      const progEps = Math.min(0.025, Math.max(0.004, step * 0.55));
      if (newD < v._wpBestDist - progEps) {
        v._wpBestDist = newD;
        v.walkStall = Math.max(0, stall - dt * 1.5);
      } else {
        v.walkStall = stall + dt;
      }
      return newD <= 0.055;
    }

    render() {
      const ctx = this.ctx;
      const nextDpr = Math.min((typeof window !== "undefined" && window.devicePixelRatio) || 1, 2);
      if (this._sizeDirty || this._cachedW <= 0 || this._cachedH <= 0 || nextDpr !== this.dpr) {
        this.dpr = nextDpr;
        const rc = this.canvas.getBoundingClientRect ? this.canvas.getBoundingClientRect() : { width: this.width, height: this.height };
        if (rc.width > 0 && rc.height > 0) {
          this._cachedW = Math.max(120, Math.floor(rc.width));
          this._cachedH = Math.max(64, Math.floor(rc.height));
        } else if (this._cachedW <= 0) {
          this._cachedW = Math.max(120, this.width || 640);
          this._cachedH = Math.max(64, this.height || 360);
        }
        this._sizeDirty = false;
      }
      this.width = this._cachedW;
      this.height = this._cachedH;
      const pxW = Math.floor(this.width * this.dpr);
      const pxH = Math.floor(this.height * this.dpr);
      if (this.canvas.width !== pxW || this.canvas.height !== pxH) {
        this.canvas.width = pxW;
        this.canvas.height = pxH;
      }

      const t0 = performance.now();
      let bouncePushed = false;
      ctx.save();
      try {
        ctx.scale(this.dpr, this.dpr);
        ctx.clearRect(0, 0, this.width, this.height);
        const bounceActive = Math.abs(this._bounceSquash) > 0.0008 || Math.abs(this._bounceTilt) > 0.0008;
        if (bounceActive) {
          ctx.save();
          bouncePushed = true;
          const sq = Math.max(-0.09, Math.min(0.09, this._bounceSquash));
          const tilt = Math.max(-0.065, Math.min(0.065, this._bounceTilt));
          const mag = Math.min(1, Math.max(Math.abs(sq) / 0.09, Math.abs(tilt) / 0.065));
          const safePre = 1 - 0.06 * mag;
          const sx = (1 + sq) * safePre;
          const sy = (1 / (1 + sq)) * safePre;
          const bcx = this.width * 0.5;
          const bcy = this.height * 0.54;
          ctx.translate(bcx, bcy);
          ctx.rotate(tilt);
          ctx.scale(sx, sy);
          ctx.translate(-bcx, -bcy);
        }
        this._drawOpenFloor();
        this._drawHoloRimScenery();

        for (const c of this.crews) {
          if (!c.is_subagent || !c.parent_id) continue;
          const cv = this.visuals.get(c.id), pv = this.visuals.get(c.parent_id);
          if (!cv || !pv) continue;
          const p1 = this.project(pv.x, pv.yFloor + 0.03, pv.z), p2 = this.project(cv.x, 0.03, cv.z);
          ctx.save();
          ctx.strokeStyle = PALETTES[safeModIdx(c.color_index, PALETTES.length)].accent;
          ctx.globalAlpha = 0.30; ctx.lineWidth = 1.2; ctx.setLineDash([4, 5]); ctx.lineDashOffset = -this.simTime * 15;
          ctx.beginPath(); ctx.moveTo(p1.sx, p1.sy); ctx.lineTo(p2.sx, p2.sy); ctx.stroke();
          ctx.restore();
        }

        this.hitBoxes = [];
        this._hoverAnchors.clear();
        this._labelQueue = [];
        const list = [];
        this._buildCenterCore(list);
        this._buildLoungeCushions(list);
        this._buildArchiveTotem(list);
        this._buildLocalAiStation(list);
        this._buildWebStation(list);
        if (this._buildRegisteredProps) this._buildRegisteredProps(list);

        // Live Mutual Huddle spot glow + animated face-to-face chat bubble (zero HUB crowding!)
        for (const c of this.crews) {
          const hs = this._getHuddleState(c);
          if (!hs || hs.state !== "huddle" || hs.role !== "asker") continue;
          const va = this.visuals.get(c.id), vb = this.visuals.get(hs.peer.id);
          if (!va || !vb || va.moving || vb.moving) continue;
          if (Math.hypot(va.x - vb.x, va.z - vb.z) > 1.50) continue;
          const cx = (va.x + vb.x) * 0.5, cz = (va.z + vb.z) * 0.5;
          const pf = this.project(cx, 0.015, cz);
          const p1 = this.project(va.x, va.yFloor + 0.58, va.z);
          const p2 = this.project(vb.x, vb.yFloor + 0.58, vb.z);
          const mx = (p1.sx + p2.sx) * 0.5;
          const my = (p1.sy + p2.sy) * 0.5 - 3 + Math.sin(this.simTime * 4.2) * 1.8;
          const dotPhase = Math.floor(this.simTime * 3.0) % 4;
          const dots = ".".repeat(dotPhase === 0 ? 3 : dotPhase);
          list.push({
            depth: pf.depth + 2.1,
            draw: () => {
              const rr = 0.72 * pf.scale;
              ctx.save();
              if (!this.transparentBg) {
                const g = ctx.createRadialGradient(pf.sx, pf.sy, rr * 0.1, pf.sx, pf.sy, rr);
                g.addColorStop(0, "rgba(56,189,248,0.22)");
                g.addColorStop(1, "rgba(56,189,248,0)");
                ctx.fillStyle = g;
                ctx.beginPath(); ctx.ellipse(pf.sx, pf.sy, rr, rr * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.fill();
              }
              ctx.strokeStyle = "rgba(56,189,248,0.45)"; ctx.lineWidth = 1.1; ctx.setLineDash([4, 4]);
              ctx.beginPath(); ctx.ellipse(pf.sx, pf.sy, rr * 0.88, rr * 0.88 * Math.sin(this.camPitch), 0, 0, Math.PI * 2); ctx.stroke();
              ctx.setLineDash([]);
              ctx.restore();
            },
          });
          list.push({
            depth: Math.min(p1.depth, p2.depth) - 0.16,
            draw: () => {
              ctx.save();
              ctx.globalAlpha = 0.96;
              ctx.font = "700 9.5px ui-monospace, monospace";
              const txt = `💬${dots}`;
              const bw = Math.max(28, ctx.measureText(txt).width + 10);
              ctx.fillStyle = this.isDark ? "rgba(15,23,42,0.92)" : "rgba(255,255,255,0.96)";
              ctx.strokeStyle = "#38bdf8";
              ctx.lineWidth = 1.3;
              ctx.beginPath(); ctx.roundRect(mx - bw * 0.5, my - 8.5, bw, 17, 8.5); ctx.fill(); ctx.stroke();
              ctx.fillStyle = this.isDark ? "#e0f2fe" : "#0369a1";
              ctx.textAlign = "center"; ctx.textBaseline = "middle";
              ctx.fillText(txt, mx, my + 0.5);
              ctx.restore();
            },
          });
        }

        // Arcing glowing Call-Ping sparks (lightweight summon ONLY — teammates physically run to huddle!)
        for (const pg of this.pings) {
          const va = this.visuals.get(pg.fromId), vb = this.visuals.get(pg.toId);
          if (!va || !vb) continue;
          const u = clamp(pg.t / pg.dur, 0, 1);
          const ue = easeOut(u);
          const px = lerp(va.x, vb.x, ue), pz = lerp(va.z, vb.z, ue);
          const py = lerp(va.yFloor + 0.78, vb.yFloor + 0.78, ue) + Math.sin(u * Math.PI) * 0.78;
          const pHead = this.project(px, py, pz);
          const trail = [];
          for (let k = 1; k <= 4; k++) {
            const uk = clamp(u - k * 0.065, 0, 1);
            const uke = easeOut(uk);
            trail.push(this.project(lerp(va.x, vb.x, uke), lerp(va.yFloor + 0.78, vb.yFloor + 0.78, uke) + Math.sin(uk * Math.PI) * 0.78, lerp(va.z, vb.z, uke)));
          }
          list.push({
            depth: pHead.depth - 0.25,
            draw: () => {
              ctx.save();
              for (let k = trail.length - 1; k >= 0; k--) {
                const tp = trail[k];
                const a = (1 - (k + 1) / (trail.length + 1)) * 0.65;
                const r = Math.max(1.8, (4.8 - k * 0.9));
                ctx.fillStyle = `rgba(56,189,248,${a.toFixed(2)})`;
                ctx.beginPath(); ctx.arc(tp.sx, tp.sy, r, 0, Math.PI * 2); ctx.fill();
              }
              // Crisp glowing cyan-white call spark / mini paper-plane tip
              const prev = trail[0] || pHead;
              const ang = Math.atan2(pHead.sy - prev.sy, pHead.sx - prev.sx);
              ctx.translate(pHead.sx, pHead.sy);
              ctx.rotate(ang);
              ctx.fillStyle = "#e0f2fe";
              ctx.strokeStyle = "#38bdf8";
              ctx.lineWidth = 1.4;
              ctx.beginPath();
              ctx.moveTo(7.5, 0);
              ctx.lineTo(-5.5, -4.5);
              ctx.lineTo(-2.5, 0);
              ctx.lineTo(-5.5, 4.5);
              ctx.closePath();
              ctx.fill();
              ctx.stroke();
              ctx.restore();
            },
          });
        }

        for (const bm of this.beams) {
          const va = this.visuals.get(bm.from), vb = this.visuals.get(bm.to);
          if (!va || !vb) continue;
          const p1 = this.project(va.x, va.yFloor + 0.62, va.z), p2 = this.project(vb.x, vb.yFloor + 0.62, vb.z);
          list.push({ depth: (p1.depth + p2.depth) * 0.5 - 0.12, draw: () => { ctx.save(); ctx.strokeStyle = "#38bdf8"; ctx.globalAlpha = clamp(bm.life, 0, 1) * 0.85; ctx.lineWidth = 2.2; ctx.setLineDash([5, 4]); ctx.lineDashOffset = -this.simTime * 28; ctx.beginPath(); ctx.moveTo(p1.sx, p1.sy); ctx.lineTo(p2.sx, p2.sy); ctx.stroke(); ctx.setLineDash([]); ctx.restore(); } });
        }

        for (const c of this.crews) {
          const v = this.visuals.get(c.id);
          if (!v) continue;
          this._buildOrbitHalo(c, v, list);
          this._buildCrew(c, v, list);
        }

        list.sort((a, b) => b.depth - a.depth);
        for (let i = 0; i < list.length; i++) list[i].draw();
        if (bouncePushed) {
          ctx.restore();
          bouncePushed = false;
        }
        this.hitBoxes.sort((a, b) => (b.depth || 0) - (a.depth || 0));
        this._drawCompactLabels();

        // Run _hitTest AFTER _drawCompactLabels() expands collision-shifted pillBox bounds AND after depth-sorting hitBoxes!
        const hit = this._hitTest(this.pointer.x, this.pointer.y);
        const nh = hit ? hit.id : null;
        this.hoveredId = nh;
        this.canvas.style.cursor = this.dragging ? "grabbing" : nh ? "pointer" : "grab";

        this._drawExpandedHoverCard();
        this.lastPrims = list.length;
      } finally {
        if (bouncePushed) ctx.restore();
        ctx.restore();
      }

      this.drawMsEma = lerp(this.drawMsEma, performance.now() - t0, 0.15);
    }

    start() {
      if (this._running) return;
      this._running = true;
      this._lastTs = performance.now();
      const loop = (ts) => {
        if (!this._running) return;
        try {
          const elapsed = ts - this._lastTs;
          // Phase-friendly frame pacing: smooth 60fps on 60/120/144/165/240Hz AND honors any custom ?fps=15..60!
          const frameGap = Math.max(4, (1000 / Math.max(15, Math.min(60, this.targetFps || 30))) - 3.0);
          if (elapsed >= frameGap) {
            const realDt = Math.max(0.001, elapsed / 1000);
            const dt = Math.min(realDt, 0.05);
            this._lastTs = ts;
            this.fpsEma = lerp(this.fpsEma, clamp(1 / realDt, 0.5, 60), 0.12);
            this.update(dt);
            this.render();
          }
        } catch (_) {
          // Never allow a transient frame exception to permanently kill the 3D rAF loop!
        } finally {
          if (this._running) {
            this._rafId = requestAnimationFrame(loop);
          }
        }
      };
      this._rafId = requestAnimationFrame(loop);
    }

    stop() {
      this._running = false;
      cancelAnimationFrame(this._rafId);
      if (this._resizeObs) {
        try { this._resizeObs.disconnect(); } catch (_) {}
        this._resizeObs = null;
      }
      if (this._onWinResize && typeof window !== "undefined" && window.removeEventListener) {
        window.removeEventListener("resize", this._onWinResize);
        this._onWinResize = null;
      }
    }

    getDiskBounds() {
      return this.diskBounds;
    }

    getMetrics() {
      return {
        draw_ms: Number(this.drawMsEma.toFixed(2)),
        fps: Math.round(this.fpsEma),
        prims: this.lastPrims,
      };
    }
  }


  // Attach modular stage mixins onto IdleCrewsStage.prototype (zero runtime indirection overhead!)
  const mods = global.IdleCrewsStageModules || {};
  for (const key of ["worldScenery", "holoFx", "crewPoses", "crewRenderer", "labelsUi"]) {
    if (mods[key] && typeof mods[key] === "object") {
      Object.assign(IdleCrewsStage.prototype, mods[key]);
    }
  }

  global.IdleCrewsStage = IdleCrewsStage;
})(window);
