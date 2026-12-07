/**
 * IdleCrews Crew Style Resolver & Pose Kinematics Module
 *
 * - `_resolveCrewStyle(c)`: 0-token archetype/topic/wardrobe resolver + `IdleCrewsRegistry.styleHooks`
 * - `_computeCrewPose(c, v, t, sitT, isReady, isBrief)`: 2-segment limb base poses + micro-motion deltas (*D)
 */
(function (global) {
  "use strict";

  const P = global.IdleCrewsPrimitives;
  const R = global.IdleCrewsRegistry;
  const { clamp, lerp, hashStr, TOPIC_RULES, REDACTED_BUCKET_RE } = P;

  const CrewPosesModule = {
    _resolveCrewStyle(c) {
      const theme = this.avatarTheme || "smart_mix";
      const baseKey = String(c.id || c.name || "crew");
      const h0 = hashStr(theme === "classic" && this.wardrobeSeed === 0 ? baseKey : `${baseKey}:${this.wardrobeSeed}`);
      const h1 = hashStr(`${baseKey}:o:${this.wardrobeSeed}`);
      const h2 = hashStr(`${baseKey}:b:${this.wardrobeSeed}`);

      // Privacy safeguard: NEVER peek at titles/projects in Privacy: Minimal mode,
      // and NEVER classify Privacy: Safe redacted buckets (Private/Finance/Health/Personal #N) or leak via project fallback!
      let topic = "none";
      if (this.outfitMode === "topic" && this.privacyMode !== "minimal" && !c.is_subagent) {
        const nameHay = String(c.name || "");
        const projHay = String(c.project || "");
        const isSafeRedacted = (this.privacyMode === "safe" && REDACTED_BUCKET_RE.test(nameHay.trim()));
        if (!isSafeRedacted) {
          for (const rule of TOPIC_RULES) {
            if (rule.re.test(nameHay)) {
              topic = rule.topic;
              break;
            }
          }
          if (topic === "none" && projHay && !(this.privacyMode === "safe" && REDACTED_BUCKET_RE.test(projHay.trim()))) {
            for (const rule of TOPIC_RULES) {
              if (rule.re.test(projHay)) {
                topic = rule.topic;
                break;
              }
            }
          }
        }
      }

      // 1. Resolve Base Archetype (explorer | critter | astro | classic)
      let archetype = theme;
      if (theme === "smart_mix") {
        if (c.is_subagent || c.role === "gpu") {
          archetype = "astro";
        } else if (topic === "data") {
          archetype = "astro";
        } else if (topic === "life" || topic === "art") {
          archetype = (h0 % 3 === 0) ? "explorer" : "critter";
        } else if (topic === "dev") {
          archetype = (h0 % 3 === 0) ? "critter" : "explorer";
        } else {
          archetype = (h0 % 2 === 0) ? "explorer" : "critter";
        }
      } else if (theme === "random_mix") {
        archetype = ["explorer", "critter", "astro"][h0 % 3];
      }

      // 2. Resolve 3-Slot Silhouette Budget (Head Slot + Outfit Slot + Back Slot)
      const isReady = !c.is_subagent && c.zone === "ready";
      const role = c.role || "captain";
      let headItem = "none";
      let glasses = false;
      let outfit = "explorer_suit";
      let backItem = "backpack";

      if (archetype === "classic") {
        outfit = "classic_plain";
        backItem = "none";
        if (role === "browser") headItem = "headset";
        else if (role === "artist" || (!isReady && c.activity === "generating")) headItem = "beret";
        else if (role === "research") headItem = "explorer_cap";
        else if (role === "clone") headItem = "helmet";
        else if (!c.is_subagent) {
          const cf = h0 % 5;
          if (cf === 0) headItem = "ahoge";
          else if (cf === 1) headItem = "sprout";
          else if (cf === 2) headItem = "cat";
          else if (cf === 3) { outfit = "knit_sweater"; backItem = "none"; }
          else if (cf === 4) glasses = true;
        }
      } else {
        // Role headgear takes priority for subagents & active art generation
        const hasRoleHead = (
          role === "browser" || role === "artist" || role === "research" || role === "clone"
          || (!isReady && c.activity === "generating")
        );
        if (role === "browser") headItem = "headset";
        else if (role === "artist" || (!isReady && c.activity === "generating")) headItem = "beret";
        else if (role === "research") headItem = "explorer_cap";
        else if (role === "clone") headItem = "helmet";

        if (archetype === "astro") {
          outfit = "astro_core";
          backItem = "thruster";
          if (!hasRoleHead) {
            const ah = h0 % 4;
            headItem = ah === 0 ? "antenna" : (ah === 1 ? "cat" : (ah === 2 ? "antenna" : "bunny"));
          }
        } else if (archetype === "critter") {
          outfit = (topic === "study" || topic === "life") && (h1 % 2 === 0)
            ? "knit_sweater"
            : (topic === "dev" && (h1 % 3 === 0) ? "overalls" : "plush_tummy");
          if (!hasRoleHead) {
            if (topic === "art") headItem = (h0 % 2 === 0) ? "beret" : "cat";
            else if (topic === "study") { headItem = (h0 % 2 === 0) ? "bear" : "sprout"; glasses = true; }
            else if (topic === "life") headItem = ["bunny", "sprout", "bear"][h0 % 3];
            else if (topic === "dev") { headItem = ["cat", "beanie", "bear"][h0 % 3]; glasses = (h1 % 3 === 0); }
            else {
              headItem = ["bunny", "cat", "bear", "sprout", "ahoge"][h0 % 5];
              glasses = (h1 % 4 === 0);
            }
          }
          backItem = (headItem === "cat") ? "tail_cat" : ((h2 % 4 === 0 && outfit === "knit_sweater") ? "backpack" : "tail_pom");
        } else {
          // Explorer archetype
          if (topic === "art") {
            outfit = (h1 % 2 === 0) ? "knit_sweater" : "explorer_suit";
            if (!hasRoleHead) headItem = (h0 % 2 === 0) ? "beret" : "cat";
            backItem = (h2 % 2 === 0) ? "cape" : "backpack";
          } else if (topic === "study") {
            outfit = "knit_sweater";
            if (!hasRoleHead) headItem = ["explorer_cap", "bear", "sprout"][h0 % 3];
            glasses = true;
            backItem = "backpack";
          } else if (topic === "life") {
            outfit = (h1 % 2 === 0) ? "knit_sweater" : "explorer_suit";
            if (!hasRoleHead) headItem = ["sprout", "beanie", "bunny"][h0 % 3];
            backItem = (h2 % 3 === 0) ? "cape" : "backpack";
          } else if (topic === "dev") {
            outfit = (h1 % 3 === 0) ? "overalls" : "explorer_suit";
            if (!hasRoleHead) headItem = ["beanie", "cat", "ahoge"][h0 % 3];
            glasses = (h1 % 3 === 1);
            backItem = "backpack";
          } else {
            outfit = ["explorer_suit", "explorer_suit", "knit_sweater", "overalls"][h1 % 4];
            if (!hasRoleHead) headItem = ["cat", "beanie", "bunny", "bear", "sprout", "explorer_cap"][h0 % 6];
            glasses = (h1 % 4 === 2);
            backItem = (h2 % 4 === 0) ? "cape" : "backpack";
          }
        }
      }

      let resolved = { archetype, headItem, glasses, outfit, backItem, topic, handProp: null };
      // Run optional future style hooks (e.g. sponsor shirts / event hats) without modifying core logic
      if (R && R.styleHooks && R.styleHooks.length > 0) {
        for (let i = 0; i < R.styleHooks.length; i++) {
          try {
            const next = R.styleHooks[i](resolved, c, this);
            if (next && typeof next === "object") resolved = next;
          } catch (_) {}
        }
      }
      return resolved;
    },

    _computeCrewPose(c, v, t, sitT, isReady, isBrief) {
      // Macro limb poses (lEl/lHa/rEl/rHa) include walk swings, stretches, and cup/snack lifts so 3D depth sorting
      // tracks true limb position with ZERO torso/head/elbow pop-outs; fast micro-motion deltas (*D) animate typing/bobbing smoothly!
      let lean = 0, htx = 0, lLeg = 0, rLeg = 0, lLift = 0, rLift = 0;
      let lEl = [-0.28, 0.43, 0.03], lHa = [-0.30, 0.32, 0.08], rEl = [0.28, 0.43, 0.03], rHa = [0.30, 0.32, 0.08];
      let lElD = [0, 0, 0], lHaD = [0, 0, 0], rElD = [0, 0, 0], rHaD = [0, 0, 0];
      const hs = this._getHuddleState(c);
      const inHuddle = Boolean(hs && hs.state === "huddle");
      const waitingOnPeer = Boolean(hs && hs.state === "waiting");
      const isWaving = isReady && !inHuddle && !v.moving && (v.waveTimer || 0) > 0;
      const idleMood = (isReady && !inHuddle && !v.moving && !isWaving) ? (v.idleState || "relax") : null;
      let sippingNow = false;
      let toastPeak = false;
      let toastSide = (v.toastSide === -1 || v.toastSide === 1) ? v.toastSide : 1;
      let munchNow = false;

      if (v.moving) {
        lLeg = Math.sin(t * 15) * 0.14; rLeg = -lLeg;
        lLift = Math.max(0, lLeg) * 0.24; rLift = Math.max(0, rLeg) * 0.24;
        htx = Math.sin(t * 15) * 0.032;
        if (v.carrying) {
          lean = 0.04;
          lEl = [-0.25, 0.47, 0.12]; lHa = [-0.14, 0.48, 0.26];
          rEl = [0.25, 0.47, 0.12]; rHa = [0.14, 0.48, 0.26];
        } else {
          // Include full macro Z-swing + natural pendulum Y-arc in base pose so rear-swinging arms tuck behind torso cleanly!
          const lArcY = Math.abs(lLeg) * 0.14, rArcY = Math.abs(rLeg) * 0.14;
          lEl = [-0.29, 0.45 + lArcY * 0.45, -lLeg * 0.42]; lHa = [-0.31, 0.35 + lArcY, 0.04 - lLeg * 1.00];
          rEl = [0.29, 0.45 + rArcY * 0.45, -rLeg * 0.42];  rHa = [0.31, 0.35 + rArcY, 0.04 - rLeg * 1.00];
        }
      } else if (inHuddle) {
        htx = Math.sin(t * 2.6 + v.seed) * 0.045;
        const g1 = Math.sin(t * 5.2 + v.seed) * 0.045, g2 = Math.cos(t * 4.4 + v.seed) * 0.045;
        lEl = [-0.26, 0.48, 0.11]; lHa = [-0.16, 0.53, 0.24]; lHaD = [0, g1, 0];
        rEl = [0.26, 0.49, 0.12]; rHa = [0.16, 0.55, 0.24]; rHaD = [0, g2, 0];
      } else if (isWaving) {
        const wAng = Math.sin(t * 7);
        lean = -0.04 * sitT;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.29, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        rEl = [0.30, 0.55, 0.11];
        rHa = [0.34, 0.70, 0.18];
        rHaD = [wAng * 0.055, Math.cos(t * 7) * 0.02, 0];
      } else if (idleMood === "stretch") {
        const u = clamp((v.idlePhase || 0) / Math.max(0.6, v.idleDur || 3.6), 0, 1);
        const s = Math.sin(u * Math.PI);
        lean = -0.04 * Math.max(s, sitT);
        htx = Math.sin(t * 1.6) * 0.022 * s;
        const a1 = lerp(lerp(-1.05, -0.35, sitT), 1.02, s);
        const a2 = a1 + lerp(0.12, 0.32, s);
        const elX = 0.22 + Math.cos(a1) * 0.125, elY = 0.51 + Math.sin(a1) * 0.125;
        const haX = elX + Math.cos(a2) * 0.125, haY = elY + Math.sin(a2) * 0.125;
        const elZ = 0.06 + 0.03 * sitT + 0.02 * s, haZ = 0.12 + 0.04 * sitT + 0.05 * s;
        // Feed full stretch arc into base pose so raised arms sort cleanly in front of cheeks (0°/90°) & behind head (180°)!
        lEl = [-elX, elY, elZ]; lHa = [-haX, haY, haZ];
        rEl = [elX,  elY, elZ]; rHa = [haX,  haY, haZ];
      } else if (idleMood === "sip") {
        const u = clamp((v.idlePhase || 0) / Math.max(0.8, v.idleDur || 4.6), 0, 1);
        const sipLift = Math.sin(clamp((u - 0.18) / 0.64, 0, 1) * Math.PI);
        sippingNow = sipLift > 0.55;
        lean = -0.04 * sitT;
        htx = -0.02 * sipLift;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.28, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.19, sitT)];
        rEl = [0.245, 0.48 + 0.03 * sipLift, 0.155];
        rHa = [0.155 - 0.02 * sipLift, 0.54 + 0.055 * sipLift, 0.27];
      } else if (idleMood === "toast") {
        const u = clamp((v.idlePhase || 0) / Math.max(0.8, v.idleDur || 4.2), 0, 1);
        const toastLift = Math.sin(clamp((u - 0.10) / 0.78, 0, 1) * Math.PI);
        sippingNow = toastLift > 0.38;
        toastPeak = toastLift > 0.52;
        lean = -0.025 * sitT;
        htx = Math.sin(t * 4.2) * 0.03 * toastLift;
        // Use toastSide locked once on toast entry (fallback computes once and caches so mug never swaps hands mid-toast!)
        if (v.toastSide !== -1 && v.toastSide !== 1) {
          if (v.idleLookId && this.visuals && this.visuals.has(v.idleLookId)) {
            const pv = this.visuals.get(v.idleLookId);
            const cfF = Math.cos(v.facing), sfF = Math.sin(v.facing);
            const localDx = (pv.x - v.x) * cfF - (pv.z - v.z) * sfF;
            toastSide = localDx < 0 ? -1 : 1;
          }
          v.toastSide = toastSide;
        }
        const bob = Math.sin(t * 8.5) * 0.012 * toastLift;
        if (toastSide < 0) {
          lEl = [-0.255, 0.495 + 0.025 * toastLift, 0.16];
          lHa = [-0.20, 0.585 + 0.05 * toastLift, 0.27]; lHaD = [0, bob, 0];
          rEl = [lerp(0.28, 0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
          rHa = [lerp(0.28, 0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.19, sitT)];
        } else {
          lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
          lHa = [lerp(-0.28, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.19, sitT)];
          rEl = [0.255, 0.495 + 0.025 * toastLift, 0.16];
          rHa = [0.20, 0.585 + 0.05 * toastLift, 0.27]; rHaD = [0, bob, 0];
        }
      } else if (idleMood === "snack") {
        const u = clamp((v.idlePhase || 0) / Math.max(0.8, v.idleDur || 4.8), 0, 1);
        const biteLift = Math.sin(clamp((u - 0.14) / 0.70, 0, 1) * Math.PI);
        const munch = Math.sin(t * 10.5) * 0.014 * biteLift;
        sippingNow = biteLift > 0.45;
        munchNow = biteLift > 0.45;
        lean = -0.035 * sitT;
        htx = Math.sin(t * 5.2) * 0.025 * biteLift;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.28, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.19, sitT)];
        rEl = [0.245, 0.48 + 0.025 * biteLift, 0.155];
        rHa = [0.155 - 0.015 * biteLift, 0.54 + 0.05 * biteLift, 0.27]; rHaD = [0, munch, 0];
      } else if (idleMood === "vibe") {
        const beat = Math.sin(t * 3.8);
        lean = -0.04 * sitT + Math.abs(beat) * 0.012;
        htx = beat * 0.068;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.29, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        rEl = [lerp(0.28, 0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        rHa = [lerp(0.29, 0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        lHaD = [0, Math.max(0, Math.sin(t * 7.6)) * 0.032, 0];
        rHaD = [0, Math.max(0, Math.cos(t * 7.6)) * 0.032, 0];
      } else if (idleMood === "look_friend") {
        lean = -0.03 * sitT;
        htx = Math.sin(t * 2.2) * 0.035;
        const nod = Math.sin(t * 3.6) * 0.025;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.29, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        rEl = [0.28, 0.47, 0.09]; rHa = [0.25, 0.44, 0.18]; rHaD = [0, nod, 0];
      } else if (idleMood === "snooze") {
        // Clamp seated back-lean to -0.045 & keep elbows tucked at z=0.045 so snoozing upper arms never pop ahead of torso!
        lean = lerp(0.045, -0.045, sitT);
        htx = (sitT > 0.4 ? 0.065 : 0.05) + Math.sin(t * 1.15) * 0.02;
        lEl = [-0.28, 0.43, 0.045]; lHa = [-0.14, 0.36, 0.19];
        rEl = [0.28, 0.43, 0.045]; rHa = [0.14, 0.36, 0.19];
      } else if (isReady) {
        const br = Math.sin(t * 2.1) * 0.012;
        lean = -0.045 * sitT;
        htx = Math.sin(t * 0.9) * 0.035;
        lEl = [lerp(-0.28, -0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        lHa = [lerp(-0.29, -0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        rEl = [lerp(0.28, 0.32, sitT), 0.44, lerp(0.03, 0.045, sitT)];
        rHa = [lerp(0.29, 0.37, sitT), lerp(0.32, 0.39, sitT), lerp(0.09, 0.18, sitT)];
        lElD = [0, br, 0]; lHaD = [0, br, 0]; rElD = [0, br, 0]; rHaD = [0, br, 0];
      } else if (waitingOnPeer && !v.moving) {
        const ws = v.waitStyle || "glance";
        if (ws === "tap") {
          htx = Math.sin(t * 1.6) * 0.03;
          const tap = Math.abs(Math.sin(t * 3.6)) * 0.025;
          lEl = [-0.26, 0.44, 0.08]; lHa = [-0.15, 0.40, 0.20];
          rEl = [0.26, 0.44, 0.08]; rHa = [0.15, 0.42, 0.20]; rHaD = [0, tap, 0];
        } else if (ws === "relax") {
          htx = Math.sin(t * 1.1) * 0.04;
          lEl = [-0.28, 0.43, 0.03]; lHa = [-0.28, 0.32, 0.09];
          rEl = [0.28, 0.44, 0.05]; rHa = [0.26, 0.35, 0.12];
        } else {
          htx = Math.sin(t * 1.4) * 0.04;
          lEl = [-0.27, 0.44, 0.08]; lHa = [-0.19, 0.38, 0.17];
          rEl = [0.25, 0.49, 0.14]; rHa = [0.16, 0.54, 0.23];
        }
      } else if (isBrief) {
        lEl = [-0.26, 0.48, 0.11]; lHa = [-0.16, 0.52, 0.24];
        rEl = [0.26, 0.50, 0.12]; rHa = [0.16, 0.56, 0.24];
      } else if (c.activity === "local_ai") {
        lean = 0.03; const pw = Math.sin(t * 7.5) * 0.038;
        lEl = [-0.27, 0.52, 0.14]; lHa = [-0.20, 0.60, 0.25]; lHaD = [0, pw, 0];
        rEl = [0.27, 0.52, 0.14]; rHa = [0.20, 0.60, 0.25]; rHaD = [0, -pw, 0];
      } else if (c.activity === "coding" || c.activity === "terminal") {
        lean = 0.04; const typ = Math.sin(t * 17) * 0.034;
        htx = Math.sin(t * 2.8) * 0.025;
        lEl = [-0.26, 0.46, 0.11]; lHa = [-0.14, 0.47, 0.26]; lHaD = [0, typ, 0];
        rEl = [0.26, 0.46, 0.11]; rHa = [0.14, 0.47, 0.26]; rHaD = [0, -typ, 0];
      } else if (c.activity === "reading" || c.activity === "visual_qa" || c.activity === "planning") {
        lean = 0.035;
        htx = Math.sin(t * 2.4) * 0.052;
        const pageBob = Math.sin(t * 3.2) * 0.014;
        lEl = [-0.26, 0.47, 0.12]; lHa = [-0.15, 0.50, 0.26]; lHaD = [0, pageBob, 0];
        rEl = [0.26, 0.47, 0.12]; rHa = [0.15, 0.50, 0.26]; rHaD = [0, -pageBob, 0];
      } else if (c.activity === "generating") {
        lean = 0.03;
        htx = Math.sin(t * 2.3) * 0.04;
        const brush = Math.sin(t * 6.5) * 0.045;
        lEl = [-0.26, 0.46, 0.12]; lHa = [-0.15, 0.48, 0.26];
        rEl = [0.25, 0.50, 0.14]; rHa = [0.15, 0.53, 0.27]; rHaD = [brush * 0.6, brush, 0];
      } else if (c.activity === "thinking") {
        // Compact chin-tap forearm (natural plush chibi proportion; clears chin cleanly at 0° & tucks behind head at 180°!)
        htx = Math.sin(t * 2.1) * 0.058;
        const chinTap = Math.sin(t * 4.8) * 0.024;
        const lSway = Math.sin(t * 2.9) * 0.022;
        lEl = [-0.27, 0.44, 0.04]; lHa = [-0.20, 0.35, 0.13]; lElD = [0, lSway * 0.5, 0]; lHaD = [0, lSway, 0];
        rEl = [0.23, 0.515, 0.165]; rHa = [0.11, 0.605, 0.26]; rElD = [0, chinTap * 0.4, 0]; rHaD = [0, chinTap, 0];
      } else if (c.activity === "waiting") {
        htx = Math.sin(t * 2.2) * 0.055;
        rLift = Math.abs(Math.sin(t * 5.0)) * 0.028;
        lEl = [-0.26, 0.44, 0.08]; lHa = [-0.17, 0.40, 0.19];
        rEl = [0.26, 0.48, 0.12]; rHa = [0.17, 0.52, 0.22]; rHaD = [0, Math.sin(t * 4.0) * 0.025, 0];
      } else {
        lean = 0.035; const sw = Math.sin(t * 4.6) * 0.045;
        htx = Math.sin(t * 2.2) * 0.04;
        lEl = [-0.26, 0.48, 0.11]; lHa = [-0.16, 0.52, 0.24]; lHaD = [0, sw, 0];
        rEl = [0.26, 0.48, 0.11]; rHa = [0.16, 0.52, 0.24]; rHaD = [0, -sw, 0];
      }

      // Exponential pose damping across state switches (including micro-deltas *D so even switch-frame twitches vanish!)
      if (!v._pose) {
        v._pose = {
          lean, htx, lLeg, rLeg, lLift, rLift,
          lEl: lEl.slice(), lHa: lHa.slice(), rEl: rEl.slice(), rHa: rHa.slice(),
          lElD: lElD.slice(), lHaD: lHaD.slice(), rElD: rElD.slice(), rHaD: rHaD.slice(),
          simTime: this.simTime,
        };
      } else if (v._pose.simTime !== this.simTime) {
        const dtP = clamp(v._lastDt || 0.033, 0.001, 0.05);
        const kArm = 1 - Math.exp(-16 * dtP);
        const kLeg = 1 - Math.exp(-28 * dtP);
        const kMic = 1 - Math.exp(-24 * dtP);
        const sp = v._pose;
        sp.lean = lerp(sp.lean, lean, kArm);
        sp.htx = lerp(sp.htx, htx, kArm);
        sp.lLeg = lerp(sp.lLeg, lLeg, kLeg);
        sp.rLeg = lerp(sp.rLeg, rLeg, kLeg);
        sp.lLift = lerp(sp.lLift, lLift, kLeg);
        sp.rLift = lerp(sp.rLift, rLift, kLeg);
        for (let i = 0; i < 3; i++) {
          sp.lEl[i] = lerp(sp.lEl[i], lEl[i], kArm);
          sp.lHa[i] = lerp(sp.lHa[i], lHa[i], kArm);
          sp.rEl[i] = lerp(sp.rEl[i], rEl[i], kArm);
          sp.rHa[i] = lerp(sp.rHa[i], rHa[i], kArm);
          sp.lElD[i] = lerp(sp.lElD[i], lElD[i], kMic);
          sp.lHaD[i] = lerp(sp.lHaD[i], lHaD[i], kMic);
          sp.rElD[i] = lerp(sp.rElD[i], rElD[i], kMic);
          sp.rHaD[i] = lerp(sp.rHaD[i], rHaD[i], kMic);
        }
        sp.simTime = this.simTime;
      }
      const sp = v._pose;

      return {
        lean: sp.lean, htx: sp.htx,
        lLeg: sp.lLeg, rLeg: sp.rLeg, lLift: sp.lLift, rLift: sp.rLift,
        lEl: sp.lEl, lHa: sp.lHa, rEl: sp.rEl, rHa: sp.rHa,
        lElD: sp.lElD, lHaD: sp.lHaD, rElD: sp.rElD, rHaD: sp.rHaD,
        inHuddle, waitingOnPeer, isWaving, idleMood, sippingNow, toastPeak, toastSide, munchNow,
      };
    },
  };

  global.IdleCrewsStageModules = global.IdleCrewsStageModules || {};
  global.IdleCrewsStageModules.crewPoses = CrewPosesModule;
})(window);
