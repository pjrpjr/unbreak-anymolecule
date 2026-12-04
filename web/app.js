/* Unbreak-AnyMolecule Zero-Upload Client-Side Cascade Engine & Observatory (Gen 2).
 * Strict zero-upload invariant: READ-ONLY GET of local static JSON + optional
 * read-only GET to https://rekor.sigstore.dev for independent transparency verification.
 * ZERO mutating network requests, ZERO form submissions, ZERO inline styles, ZERO third-party scripts.
 */

(function () {
  "use strict";

  const PURITY_COMPAT = {
    electronic_99_999: new Set(["electronic_99_999"]),
    pharma_gmp: new Set(["pharma_gmp"]),
    battery_grade: new Set(["battery_grade", "electronic_99_999"]),
    industrial: new Set(["industrial", "battery_grade", "pharma_gmp", "electronic_99_999"]),
  };

  const ROLE_MULT = {
    reactant: 1.0,
    reagent: 0.85,
    catalyst: 0.75,
    solvent: 0.55,
  };

  const US_STATE_TO_ABBR = {
    alabama: "AL", alaska: "AK", arizona: "AZ", arkansas: "AR",
    california: "CA", colorado: "CO", connecticut: "CT", delaware: "DE",
    florida: "FL", georgia: "GA", hawaii: "HI", idaho: "ID",
    illinois: "IL", indiana: "IN", iowa: "IA", kansas: "KS",
    kentucky: "KY", louisiana: "LA", maine: "ME", maryland: "MD",
    massachusetts: "MA", michigan: "MI", minnesota: "MN", mississippi: "MS",
    missouri: "MO", montana: "MT", nebraska: "NE", nevada: "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", ohio: "OH", oklahoma: "OK",
    oregon: "OR", pennsylvania: "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", tennessee: "TN", texas: "TX", utah: "UT",
    vermont: "VT", virginia: "VA", washington: "WA", "west virginia": "WV",
    wisconsin: "WI", wyoming: "WY", "district of columbia": "DC", "puerto rico": "PR",
  };
  const US_VALID_ABBRS = new Set(Object.values(US_STATE_TO_ABBR));

  const REGION_PRESETS = [
    { key: "US:TX|US:LA", label: "US Gulf Coast Corridor — TX + LA (2021 Winter Storm Uri)" },
    { key: "US:NC", label: "US North Carolina — Spruce Pine Quartz Corridor" },
    { key: "US:LA", label: "US Louisiana — Mississippi River Chemical Corridor" },
    { key: "US:TX", label: "US Texas — Houston / Beaumont Petrochemical Corridor" },
    { key: "DE:NRW", label: "Germany — North Rhine-Westphalia (Marl / Dormagen / Leverkusen)" },
    { key: "JP:OSAKA", label: "Japan — Osaka Electronic-Grade Fluorochemical Hub" },
  ];

  const PRESETS = {
    semi: [
      "14808-60-7, electronic_99_999",
      "7664-39-3, electronic_99_999",
      "7440-01-9, electronic_99_999",
      "10025-78-2, electronic_99_999",
      "872-50-4, electronic_99_999",
      "7440-55-3, electronic_99_999",
      "7440-56-4, electronic_99_999",
    ].join("\n"),
    battery: [
      "21324-40-3, battery_grade",
      "7664-39-3, battery_grade",
      "872-50-4, battery_grade",
      "554-13-2, battery_grade",
      "1310-65-2, battery_grade",
      "96-49-1, battery_grade",
    ].join("\n"),
    auto: [
      "25038-74-8, industrial",
      "4904-61-4, industrial",
      "101-68-8, industrial",
      "106-89-8, industrial",
      "80-05-7, industrial",
      "75980-60-8, industrial",
    ].join("\n"),
    pharma: [
      "103-90-2, pharma_gmp",
      "15687-27-1, pharma_gmp",
      "50-78-2, pharma_gmp",
      "26787-78-0, pharma_gmp",
      "657-24-9, pharma_gmp",
    ].join("\n"),
  };

  let GRAPH = null;
  let CHOKEPOINTS = null;
  let REPLAYS = null;
  let DOWNSTREAM_INDEX = {};
  let ROUTES_BY_TARGET = {};
  let LAST_DOSSIER = null;

  function escHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function resolveCasAlias(rawCas) {
    const clean = String(rawCas || "").trim();
    if (!GRAPH) return clean;
    if (GRAPH.molecules[clean]) return clean;
    const aliases = GRAPH.cas_aliases || {};
    if (aliases[clean] && GRAPH.molecules[aliases[clean]]) return aliases[clean];
    return clean;
  }

  function canonicalizeRegion(country, region) {
    if (!region) return "";
    const norm = String(region).trim().toLowerCase().replace(/\s+/g, " ");
    if (String(country || "").toUpperCase() === "US") {
      if (US_VALID_ABBRS.has(norm.toUpperCase())) return norm.toUpperCase();
      if (US_STATE_TO_ABBR[norm]) return US_STATE_TO_ABBR[norm];
    }
    return norm;
  }

  function isPurityCompat(avail, req) {
    if (!req) return true;
    const set = PURITY_COMPAT[req];
    return set ? set.has(avail) : avail === req;
  }

  function computeHhi(weightsMap) {
    const vals = Object.values(weightsMap).filter((w) => w > 0);
    const total = vals.reduce((a, b) => a + b, 0);
    if (total <= 0) return 10000;
    let sum = 0;
    for (const w of vals) {
      const s = (w / total) * 100;
      sum += s * s;
    }
    return Math.round(sum * 100) / 100;
  }

  function scorePill(score) {
    let cls = "score-low";
    if (score >= 80) cls = "score-crit";
    else if (score >= 60) cls = "score-high";
    else if (score >= 35) cls = "score-med";
    return `<span class="score-pill ${cls}">${Number(score).toFixed(1)}</span>`;
  }

  function statusBadge(status) {
    const map = {
      active_thermal: ["badge-ok", "ACTIVE THERMAL"],
      low_thermal: ["badge-warn", "LOW THERMAL"],
      thermally_dark: ["badge-danger", "THERMALLY DARK"],
      baseline_building: ["badge-muted", "BASELINE BUILDING"],
      non_thermal_facility: ["badge-accent", "NON-THERMAL SITE"],
    };
    const [cls, lbl] = map[status] || ["badge-muted", status || "UNKNOWN"];
    return `<span class="badge ${cls}">${escHtml(lbl)}</span>`;
  }

  function getProducers(cas, purity) {
    const resolved = resolveCasAlias(cas);
    const mol = GRAPH.molecules[resolved];
    if (!mol) return [];
    return (mol.producers || []).filter((p) => {
      const fac = GRAPH.facilities[p.fid];
      if (fac && fac.status && fac.status !== "active") return false;
      return isPurityCompat(p.purity, purity);
    });
  }

  function computeConcentration(cas, excludedFids, purity) {
    const producers = getProducers(cas, purity);
    const facW = {};
    const ctryW = {};
    const parentW = {};
    for (const p of producers) {
      if (excludedFids && excludedFids.has(p.fid)) continue;
      const fac = GRAPH.facilities[p.fid];
      if (!fac) continue;
      facW[p.fid] = (facW[p.fid] || 0) + p.w;
      ctryW[fac.country] = (ctryW[fac.country] || 0) + p.w;
      const pk = (fac.parent || p.fid).trim().toUpperCase();
      parentW[pk] = (parentW[pk] || 0) + p.w;
    }
    return {
      count: Object.keys(facW).length,
      totalWeight: Object.values(facW).reduce((a, b) => a + b, 0),
      facilityHhi: computeHhi(facW),
      countryHhi: computeHhi(ctryW),
      parentHhi: computeHhi(parentW),
    };
  }

  function bufferDays(storageClass, share) {
    const table = (GRAPH && GRAPH.storage_buffer_days) || {};
    const range = table[storageClass] || [30, 50, 90];
    const clamped = Math.max(0.05, Math.min(1.0, share));
    const factor = 1.0 + (1.0 - clamped) * 0.5;
    return [
      Math.max(1, Math.round(range[0] * factor)),
      Math.max(2, Math.round(range[2] * factor)),
    ];
  }

  function evaluateRouteAlternatives(targetCas, knownShocks, disruptedFids, purity) {
    const allRoutes = ROUTES_BY_TARGET[targetCas] || [];
    const routes = allRoutes.filter((r) => isPurityCompat(r.purity, purity));
    if (routes.length === 0) {
      return { hasAlt: false, minAltQual: null, effectiveShock: 0.0 };
    }

    const exposures = [];
    const unaffectedAlts = [];

    for (const rxn of routes) {
      let maxInputExp = 0.0;
      const inputs = rxn.inputs || [];
      for (const inp of inputs) {
        if (knownShocks[inp.cas] != null) {
          const mult = ROLE_MULT[inp.role] || 0.7;
          const exp = knownShocks[inp.cas] * mult;
          if (exp > maxInputExp) maxInputExp = exp;
        }
      }
      exposures.push(maxInputExp);

      if (maxInputExp < 0.05) {
        const reactants = inputs.filter((i) => i.role === "reactant").map((i) => i.cas);
        let allAvail = true;
        for (const rCas of reactants) {
          const prods = getProducers(rCas, "");
          if (prods.length > 0 && !prods.some((p) => !disruptedFids.has(p.fid))) {
            allAvail = false;
            break;
          }
        }
        if (allAvail) unaffectedAlts.push(rxn);
      }
    }

    const worstPrimary = Math.max(...exposures);
    if (unaffectedAlts.length > 0) {
      const minQual = Math.min(...unaffectedAlts.map((r) => r.qual_days || 90));
      const switchFriction = Math.min(0.85, 0.25 + (minQual / 365.0) * 0.65);
      return {
        hasAlt: true,
        minAltQual: minQual,
        effectiveShock: Math.min(1.0, worstPrimary * switchFriction),
      };
    }

    const minExp = Math.min(...exposures);
    return {
      hasAlt: false,
      minAltQual: null,
      effectiveShock: Math.min(1.0, minExp > 0 ? minExp : worstPrimary),
    };
  }

  function identifyUpstreamDirectRoots(directShocks, purity) {
    const roots = new Set();
    for (const cas of Object.keys(directShocks)) {
      const routes = (ROUTES_BY_TARGET[cas] || []).filter((r) => isPurityCompat(r.purity, purity));
      let hasShockedUpstream = false;
      for (const rxn of routes) {
        for (const inp of rxn.inputs || []) {
          if (
            (inp.role === "reactant" || inp.role === "reagent") &&
            inp.cas !== cas &&
            directShocks[inp.cas] != null &&
            directShocks[inp.cas] >= 0.15
          ) {
            hasShockedUpstream = true;
            break;
          }
        }
        if (hasShockedUpstream) break;
      }
      if (!hasShockedUpstream) roots.add(cas);
    }
    return roots;
  }

  function propagateShockLocal({
    facilityIds = [],
    countries = [],
    regions = [],
    casShocks = {},
    purity = "",
    maxHops = 6,
    outageDurationDays = null,
  }) {
    const disruptedFids = new Set(facilityIds);
    const ctrySet = new Set(countries.map((c) => String(c).toUpperCase()));
    const regPairs = regions.map(([c, r]) => [String(c).toUpperCase(), canonicalizeRegion(c, r)]);

    for (const [fid, fac] of Object.entries(GRAPH.facilities)) {
      const fCtry = (fac.country || "").toUpperCase();
      if (ctrySet.has(fCtry)) {
        disruptedFids.add(fid);
        continue;
      }
      const fReg = canonicalizeRegion(fCtry, fac.region);
      if (fReg && regPairs.some(([c, r]) => c === fCtry && r === fReg)) {
        disruptedFids.add(fid);
      }
    }

    const direct = {};
    for (const cas of Object.keys(GRAPH.molecules)) {
      const prods = getProducers(cas, purity);
      const tot = prods.reduce((a, p) => a + p.w, 0);
      if (tot > 0) {
        const lost = prods.filter((p) => disruptedFids.has(p.fid)).reduce((a, p) => a + p.w, 0);
        const share = lost / tot;
        if (share >= 0.05) direct[cas] = Math.min(1.0, share);
      }
    }
    for (const [rawCas, sh] of Object.entries(casShocks)) {
      const cas = resolveCasAlias(rawCas);
      if (GRAPH.molecules[cas] && sh >= 0.05) {
        direct[cas] = Math.max(direct[cas] || 0, Math.min(1.0, sh));
      }
    }

    const best = {};
    const queue = [];
    const knownShocks = { ...direct };

    function seedHop0(casList) {
      for (const cas of Array.from(casList).sort()) {
        if (best[cas]) continue;
        const share = direct[cas];
        const mol = GRAPH.molecules[cas];
        const [minD, maxD] = bufferDays(mol.storage_class, share);
        best[cas] = { cas, hop: 0, minD, maxD, share, viaRoute: null, upstream: null };
        queue.push(best[cas]);
      }
    }

    function drainQueue() {
      while (queue.length > 0) {
        queue.sort((a, b) => a.hop - b.hop || a.minD - b.minD || b.share - a.share || a.cas.localeCompare(b.cas));
        const cur = queue.shift();
        const prevCur = best[cur.cas];
        if (prevCur && (cur.hop > prevCur.hop || (cur.hop === prevCur.hop && cur.share < prevCur.share - 1e-9))) {
          continue;
        }
        if (cur.hop >= maxHops) continue;

        const byTarget = {};
        for (const { rxn, role } of DOWNSTREAM_INDEX[cur.cas] || []) {
          if (!isPurityCompat(rxn.purity, purity)) continue;
          const mult = ROLE_MULT[role] || 0.7;
          (byTarget[rxn.target_cas] = byTarget[rxn.target_cas] || []).push({ rxn, raw: cur.share * mult });
        }

        for (const target of Object.keys(byTarget).sort()) {
          const existing = best[target];
          if (existing && existing.hop <= cur.hop) continue;

          const hits = byTarget[target].sort((a, b) => b.raw - a.raw || a.rxn.id.localeCompare(b.rxn.id));
          const trigger = hits[0];
          const alt = evaluateRouteAlternatives(target, knownShocks, disruptedFids, purity);
          const propShare = alt.effectiveShock > 0 ? Math.max(alt.effectiveShock, trigger.raw * 0.5) : 0.0;
          const nextShare = Math.min(1.0, Math.max(propShare, direct[target] || 0.0));
          if (nextShare < 0.05) continue;

          const tmol = GRAPH.molecules[target];
          const [addMin, addMax] = bufferDays(tmol ? tmol.storage_class : "bulk_polymer_precursor", nextShare);
          const nextMin = cur.minD + Math.max(2, Math.round(addMin * 0.5));
          const nextMax = cur.maxD + Math.max(5, Math.round(addMax * 0.5));
          const nextHop = cur.hop + 1;

          if (!existing || nextHop < existing.hop || (nextHop === existing.hop && nextShare > existing.share + 1e-9)) {
            best[target] = {
              cas: target,
              hop: nextHop,
              minD: nextMin,
              maxD: nextMax,
              share: nextShare,
              viaRoute: trigger.rxn.name,
              upstream: cur.cas,
            };
            knownShocks[target] = Math.max(knownShocks[target] || 0, nextShare);
            queue.push(best[target]);
          }
        }
      }
    }

    seedHop0(identifyUpstreamDirectRoots(direct, purity));
    drainQueue();
    while (true) {
      const unreached = Object.keys(direct).filter((c) => !best[c]);
      if (unreached.length === 0) break;
      unreached.sort((a, b) => direct[b] - direct[a] || a.localeCompare(b));
      seedHop0([unreached[0]]);
      drainQueue();
    }

    const hops = Object.values(best)
      .map((h) => {
        const mol = GRAPH.molecules[h.cas] || {
          name: h.cas,
          storage_class: "bulk_polymer_precursor",
          sectors: [],
          excluded_non_synthesis: 0,
        };
        const before = computeConcentration(h.cas, null, purity);
        const after = computeConcentration(h.cas, disruptedFids, purity);
        const alt = evaluateRouteAlternatives(h.cas, knownShocks, disruptedFids, purity);
        const directOnlyFull = disruptedFids.size === 0 && h.share >= 0.99;
        return {
          ...h,
          name: mol.name,
          storageClass: mol.storage_class,
          sectors: mol.sectors || [],
          excludedNonSynth: mol.excluded_non_synthesis || 0,
          facHhiBefore: before.facilityHhi,
          facHhiAfter: directOnlyFull ? 10000 : after.facilityHhi,
          ctryHhiBefore: before.countryHhi,
          ctryHhiAfter: directOnlyFull ? 10000 : after.countryHhi,
          parentHhiBefore: before.parentHhi,
          parentHhiAfter: directOnlyFull ? 10000 : after.parentHhi,
          altAvailable: alt.hasAlt,
          minAltQual: alt.minAltQual,
          bufferAbsorbs: outageDurationDays != null && outageDurationDays < h.minD,
        };
      })
      .sort((a, b) => a.hop - b.hop || b.share - a.share || a.cas.localeCompare(b.cas));

    let cbi = 0;
    if (hops.length > 0) {
      const maxLoss = Math.max(...hops.map((h) => h.share));
      const maxHhi = Math.max(...hops.map((h) => Math.max(h.facHhiAfter, h.ctryHhiAfter, h.parentHhiAfter)));
      const maxHop = Math.max(...hops.map((h) => h.hop));
      const minDays = Math.min(...hops.map((h) => h.minD));
      const capComp = Math.round(35 * Math.pow(maxLoss, 0.65) * 100) / 100;
      const concComp = Math.round(25 * Math.min(1, maxHhi / 10000) * 100) / 100;
      const breadthComp = Math.round(
        20 * Math.min(1, (maxHop / 4) * 0.55 + (Math.min(hops.length, 10) / 10) * 0.45) * 100
      ) / 100;
      let urgNorm = Math.max(0.1, Math.min(1, 1 - (minDays - 3) / 100));
      if (outageDurationDays != null && outageDurationDays < minDays) {
        urgNorm *= Math.max(0.1, outageDurationDays / Math.max(1, minDays));
      }
      const urgComp = Math.round(10 * urgNorm * 100) / 100;
      const highFric =
        purity === "electronic_99_999" ||
        purity === "pharma_gmp" ||
        hops.some((h) => h.sectors.includes("semiconductor") || h.sectors.includes("pharma")) ||
        hops.some((h) => (!h.altAvailable || (h.minAltQual || 0) >= 120) && (h.minAltQual || 180) >= 120);
      const noAltRatio = hops.filter((h) => !h.altAvailable).length / hops.length;
      const purComp = Math.round(10 * Math.min(1, (highFric ? 0.5 : 0.2) + 0.5 * noAltRatio) * 100) / 100;
      cbi = Math.round(Math.min(100, capComp + concComp + breadthComp + urgComp + purComp) * 100) / 100;
    }

    return {
      disruptedFids: Array.from(disruptedFids),
      hops,
      cbiScore: cbi,
      maxHopsReached: hops.length ? Math.max(...hops.map((h) => h.hop)) : 0,
      minStockoutDays: hops.length ? Math.min(...hops.map((h) => h.minD)) : null,
      maxLossPct: hops.length ? Math.round(Math.max(...hops.map((h) => h.share)) * 1000) / 10 : 0,
    };
  }

  function traceUpstreamChokepoints(targetCas, purity, maxDepth = 3) {
    const startCas = resolveCasAlias(targetCas);
    const visited = new Set([startCas]);
    const queue = [{ cas: startCas, depth: 0 }];
    const chokepoints = [];

    while (queue.length > 0) {
      const { cas, depth } = queue.shift();
      if (depth >= maxDepth) continue;
      const allRoutes = ROUTES_BY_TARGET[cas] || [];
      const compat = allRoutes.filter((r) => isPurityCompat(r.purity, purity));
      const routes = compat.length > 0 ? compat : allRoutes;

      for (const rxn of routes) {
        for (const inp of rxn.inputs || []) {
          if (inp.role !== "reactant" && inp.role !== "reagent") continue;
          if (visited.has(inp.cas)) continue;
          visited.add(inp.cas);

          const conc = computeConcentration(inp.cas, null, "");
          const prods = getProducers(inp.cas, "");
          const top = prods[0] || null;
          const topFac = top ? GRAPH.facilities[top.fid] : null;
          const topShare = conc.totalWeight > 0 && top ? Math.round((top.w / conc.totalWeight) * 1000) / 10 : 0;
          const upMol = GRAPH.molecules[inp.cas];

          if (conc.facilityHhi >= 2500 || conc.count <= 3) {
            chokepoints.push({
              upstreamCas: inp.cas,
              upstreamName: upMol ? upMol.name : inp.cas,
              hopsUpstream: depth + 1,
              facilityHhi: conc.facilityHhi,
              countryHhi: conc.countryHhi,
              producerCount: conc.count,
              topPlantName: topFac ? `${topFac.name} (${topFac.country})` : "Unmapped",
              topPlantSharePct: topShare,
            });
          }
          queue.push({ cas: inp.cas, depth: depth + 1 });
        }
      }
    }

    return chokepoints
      .sort((a, b) => b.facilityHhi - a.facilityHhi || a.hopsUpstream - b.hopsUpstream)
      .slice(0, 6);
  }

  function rankSubstitutesLocal(cas, disruptedFids, purity) {
    const dSet = new Set(disruptedFids);
    const dCountries = new Set(Array.from(dSet).map((id) => (GRAPH.facilities[id] || {}).country).filter(Boolean));
    const dParents = new Set(
      Array.from(dSet)
        .map((id) => ((GRAPH.facilities[id] || {}).parent || "").trim().toUpperCase())
        .filter(Boolean)
    );
    const prods = getProducers(cas, purity).filter((p) => !dSet.has(p.fid));
    const maxW = Math.max(1, ...prods.map((p) => p.w));

    return prods
      .map((p) => {
        const fac = GRAPH.facilities[p.fid];
        if (!fac) return null;
        const warnings = [];
        let score = 25 * (p.w / maxW) + (p.merchant ? 10 : 2);
        const geoDiv = dCountries.size === 0 || !dCountries.has(fac.country);
        const parentNorm = (fac.parent || "").trim().toUpperCase();
        const corpDiv = !parentNorm || !dParents.has(parentNorm);
        score += (geoDiv ? 12 : 3) + (corpDiv ? 8 : 2);

        const comp = (fac.compliance || "").toLowerCase();
        if (comp.includes("high priority") || comp.includes("significant") || comp.includes("snc")) {
          score += 2;
          warnings.push("compliance_flag");
        } else if (comp.includes("violation")) {
          score += 6;
        } else {
          score += fac.compliance ? 15 : 10;
        }

        if (!fac.thermal_expected) score += 10;
        else if (fac.thermal_status === "active_thermal") score += 15;
        else if (fac.thermal_status === "thermally_dark") {
          score += 0;
          warnings.push("viirs_thermally_dark");
        } else if (fac.thermal_status === "low_thermal") score += 6;
        else score += 9;

        score += 15 * (p.conf || 0.8);

        // Gen-2 F-03: Incident risk penalty parity with Python substitutes.py
        const incCount = Number(fac.incident_count || 0);
        if (incCount > 0) {
          let pen = Math.min(15, 4 * incCount);
          if (fac.has_severe_incident) pen += 6;
          score -= pen;
          warnings.push(`incidents:${incCount}`);
        }

        return {
          fid: p.fid,
          name: fac.name,
          country: fac.country,
          region: fac.region || "",
          purity: p.purity,
          merchant: p.merchant,
          thermalStatus: fac.thermal_status,
          incidentCount: incCount,
          warnings,
          score: Math.round(Math.max(0, Math.min(100, score)) * 10) / 10,
        };
      })
      .filter(Boolean)
      .sort((a, b) => b.score - a.score)
      .slice(0, 6);
  }

  function runBomScan() {
    if (!GRAPH) return;
    const rawLines = document.getElementById("bom-input").value.split(/\r?\n/);
    const items = [];
    for (const line of rawLines) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      const parts = trimmed.split(/[,\t;]+/).map((x) => x.trim());
      const cas = parts[0];
      const purity = parts[1] || "";
      if (cas) items.push({ cas, purity });
    }
    if (items.length === 0) return;

    const results = items.map(({ cas: rawCas, purity }) => {
      const cas = resolveCasAlias(rawCas);
      const mol = GRAPH.molecules[cas];
      if (!mol) {
        return { cas: rawCas, purity, found: false, name: rawCas, cbi: 0, upstreamChokepoints: [] };
      }
      const conc = computeConcentration(cas, null, purity);
      const prods = getProducers(cas, purity);
      const spof = prods[0] || null;
      const spofFac = spof ? GRAPH.facilities[spof.fid] : null;
      const shock = spofFac
        ? propagateShockLocal({ facilityIds: [spofFac.fid], purity })
        : propagateShockLocal({ casShocks: { [cas]: 1.0 }, purity });
      const hop0 = shock.hops.find((h) => h.cas === cas) || shock.hops[0];
      const subs = spofFac ? rankSubstitutesLocal(cas, [spofFac.fid], purity) : [];
      const routes = (ROUTES_BY_TARGET[cas] || []).slice(0, 4);
      const upstreamChokepoints = traceUpstreamChokepoints(cas, purity, 3);
      return {
        cas,
        inputCas: rawCas,
        purity,
        found: true,
        name: mol.name,
        storageClass: mol.storage_class,
        verifiedProducers: conc.count,
        excludedNonSynth: mol.excluded_non_synthesis || 0,
        facilityHhi: conc.facilityHhi,
        countryHhi: conc.countryHhi,
        parentHhi: conc.parentHhi,
        spofId: spofFac ? spofFac.fid : null,
        spofName: spofFac ? `${spofFac.name} (${spofFac.country})` : "Unmapped at purity",
        spofSharePct: conc.totalWeight > 0 && spof ? Math.round((spof.w / conc.totalWeight) * 1000) / 10 : 0,
        minDays: hop0 ? hop0.minD : null,
        maxDays: hop0 ? hop0.maxD : null,
        cbi: shock.cbiScore,
        downstreamCount: Math.max(0, shock.hops.length - 1),
        upstreamChokepoints,
        subs,
        routes,
      };
    });

    const matched = results.filter((r) => r.found).sort((a, b) => b.cbi - a.cbi);
    const portfolioCbi = matched.length
      ? Math.round((0.7 * matched[0].cbi + 0.3 * (matched.reduce((a, r) => a + r.cbi, 0) / matched.length)) * 10) / 10
      : 0;

    LAST_DOSSIER = {
      generated_at_utc: new Date().toISOString(),
      zero_upload_verified: true,
      portfolio_cbi_score: portfolioCbi,
      items: results,
    };

    document.getElementById("bom-summary-body").innerHTML = `
      <div class="cbi-hero-row">
        <div class="cbi-hero-score">${portfolioCbi.toFixed(1)} / 100</div>
        <div>
          <div><strong>Portfolio CBI Underwriting Risk Score</strong></div>
          <div class="muted">Evaluated ${results.length} BOM CAS lines (${matched.length} matched in compiled graph) in browser RAM.</div>
        </div>
      </div>
      ${
        matched.length
          ? `<div class="muted">Highest-Risk Bottleneck: <code>${escHtml(matched[0].cas)}</code> (${escHtml(matched[0].name)}) — Primary SPOF: <strong>${escHtml(matched[0].spofName)}</strong> (${matched[0].spofSharePct}% share, Facility HHI ${matched[0].facilityHhi.toFixed(0)}).</div>`
          : ""
      }
    `;

    const tbody = document.querySelector("#bom-results-table tbody");
    tbody.innerHTML = results
      .map(
        (r, idx) => `
      <tr>
        <td><code>${escHtml(r.cas)}</code></td>
        <td>${escHtml(r.name)}${r.purity ? `<br><span class="muted">${escHtml(r.purity)}</span>` : ""}</td>
        <td>${r.found ? r.verifiedProducers : "—"}</td>
        <td>${r.found ? r.excludedNonSynth : "—"}</td>
        <td>${r.found ? r.facilityHhi.toFixed(0) : "—"}</td>
        <td>${r.found ? r.countryHhi.toFixed(0) : "—"}</td>
        <td>${r.found ? `${escHtml(r.spofName)} (${r.spofSharePct}%)` : "Not in graph"}</td>
        <td>${r.minDays != null ? `${r.minDays}–${r.maxDays}d` : "—"}</td>
        <td>${r.found ? scorePill(r.cbi) : "—"}</td>
        <td>${r.found ? `<button class="btn btn-sm" data-detail-idx="${idx}">Substitutes &amp; Upstream</button>` : ""}</td>
      </tr>`
      )
      .join("");

    tbody.querySelectorAll("button[data-detail-idx]").forEach((btn) => {
      btn.addEventListener("click", () => showBomDetail(results[Number(btn.dataset.detailIdx)]));
    });

    document.getElementById("bom-results-card").hidden = false;
    document.getElementById("bom-detail-drawer").hidden = true;
    document.getElementById("btn-download-md").disabled = false;
    document.getElementById("btn-download-json").disabled = false;
  }

  function showBomDetail(item) {
    const drawer = document.getElementById("bom-detail-drawer");
    const subsHtml = item.subs.length
      ? item.subs
          .map(
            (s) =>
              `<li><strong>${escHtml(s.name)}</strong> (<code>${escHtml(s.country)}</code>, <code>${escHtml(s.purity)}</code>) — Score <strong>${s.score}/100</strong> • ${statusBadge(s.thermalStatus)} ${s.merchant ? "• Merchant" : "• Captive"}${s.incidentCount > 0 ? `<span class="warn-tag">⚠ ${s.incidentCount} safety incident(s)</span>` : ""}</li>`
          )
          .join("")
      : "<li class='muted'>No verified unaffected drop-in synthesis plants at this purity grade.</li>";
    const routesHtml = item.routes.length
      ? item.routes
          .map(
            (rt) =>
              `<li><strong>${escHtml(rt.name)}</strong> (<code>${escHtml(rt.family)}</code>, <code>${escHtml(rt.purity)}</code>) — Qual lead: <strong>${rt.qual_days}d</strong>, CapEx: <code>${escHtml(rt.capex)}</code>, Ref: <code>${escHtml(rt.source_ref)}</code></li>`
          )
          .join("")
      : "<li class='muted'>No alternative synthesis routes mapped for this CAS.</li>";
    const upstreamHtml = (item.upstreamChokepoints || []).length
      ? item.upstreamChokepoints
          .map(
            (u) =>
              `<li><strong>Hop -${u.hopsUpstream}</strong>: <code>${escHtml(u.upstreamCas)}</code> (${escHtml(u.upstreamName)}) — Facility HHI <strong>${u.facilityHhi.toFixed(0)}</strong>, Country HHI <strong>${u.countryHhi.toFixed(0)}</strong>, Top Plant: ${escHtml(u.topPlantName)} (${u.topPlantSharePct}%)</li>`
          )
          .join("")
      : "<li class='muted'>No concentrated Tier-3/4 upstream precursor chokepoints detected within 3 hops.</li>";

    drawer.innerHTML = `
      <h4>${escHtml(item.cas)} — ${escHtml(item.name)} (Excluded ${item.excludedNonSynth} non-synthesis blenders/consumers)</h4>
      <div class="split-2">
        <div><strong>Ranked Unaffected Verified Synthesis Substitute Plants</strong><ul>${subsHtml}</ul></div>
        <div><strong>Stoichiometric Synthesis Pathways &amp; Qualification Friction</strong><ul>${routesHtml}</ul></div>
      </div>
      <div class="upstream-box">
        <strong>Hidden Tier-3/4 Reverse Upstream Precursor Chokepoints (Up to 3 Hops Upstream)</strong>
        <ul>${upstreamHtml}</ul>
      </div>
    `;
    drawer.hidden = false;
  }

  function downloadBlob(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function renderMarkdownFromDossier(dos) {
    const lines = [
      "# Confidential CAS-BOM Cascade Stress-Test Dossier (Zero-Upload Local Export)",
      "",
      `- Generated (UTC): \`${dos.generated_at_utc}\``,
      `- Portfolio CBI Underwriting Score: **${dos.portfolio_cbi_score} / 100**`,
      "",
      "| CAS | Molecule | Verified Synthesis Plants | Excluded Blenders/Fabs | Facility HHI | Country HHI | Primary SPOF | Stockout (d) | CBI |",
      "| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: |",
    ];
    for (const it of dos.items) {
      lines.push(
        `| \`${it.cas}\` | ${it.name} | ${it.found ? it.verifiedProducers : 0} | ${it.found ? it.excludedNonSynth : 0} | ${it.found ? it.facilityHhi.toFixed(0) : 0} | ${it.found ? it.countryHhi.toFixed(0) : 0} | ${it.spofName || "Unmapped"} | ${it.minDays != null ? `${it.minDays}-${it.maxDays}d` : "N/A"} | ${it.cbi.toFixed(1)} |`
      );
    }
    return lines.join("\n") + "\n";
  }

  function populateShockTargets() {
    if (!GRAPH) return;
    const mode = document.getElementById("shock-mode").value;
    const sel = document.getElementById("shock-target");
    if (mode === "facility") {
      const facs = Object.values(GRAPH.facilities)
        .filter((f) => f.chokepoint && (!f.status || f.status === "active"))
        .sort((a, b) => a.name.localeCompare(b.name));
      sel.innerHTML = facs
        .map(
          (f) =>
            `<option value="${escHtml(f.fid)}">${escHtml(f.name)} (${escHtml(f.country)}${f.region ? "/" + escHtml(f.region) : ""})</option>`
        )
        .join("");
    } else if (mode === "region") {
      sel.innerHTML = REGION_PRESETS.map(
        (r) => `<option value="${escHtml(r.key)}">${escHtml(r.label)}</option>`
      ).join("");
    } else if (mode === "country") {
      const countries = Array.from(new Set(Object.values(GRAPH.facilities).map((f) => f.country))).sort();
      sel.innerHTML = countries.map((c) => `<option value="${escHtml(c)}">${escHtml(c)}</option>`).join("");
    } else {
      const mols = Object.values(GRAPH.molecules).sort((a, b) => a.tier - b.tier || a.name.localeCompare(b.name));
      sel.innerHTML = mols
        .slice(0, 250)
        .map((m) => `<option value="${escHtml(m.cas)}">${escHtml(m.cas)} — ${escHtml(m.name)}</option>`)
        .join("");
    }
  }

  function runShockSim() {
    const mode = document.getElementById("shock-mode").value;
    const target = document.getElementById("shock-target").value;
    const purity = document.getElementById("shock-purity").value;
    let res;
    if (mode === "facility") {
      res = propagateShockLocal({ facilityIds: [target], purity });
    } else if (mode === "region") {
      const regions = target.split("|").map((pair) => pair.split(":"));
      res = propagateShockLocal({ regions, purity });
    } else if (mode === "country") {
      res = propagateShockLocal({ countries: [target], purity });
    } else {
      res = propagateShockLocal({ casShocks: { [target]: 1.0 }, purity });
    }

    const out = document.getElementById("shock-output");
    out.hidden = false;
    if (res.hops.length === 0) {
      out.innerHTML = `<p class="muted">No verified synthesis capacity disrupted at the selected target &amp; purity filter.</p>`;
      return;
    }

    out.innerHTML = `
      <h3>Shock Propagation Result — CBI Risk Score: ${scorePill(res.cbiScore)} (${res.hops.length} molecules affected across ${res.maxHopsReached} hops, min stockout ${res.minStockoutDays}d)</h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Hop</th>
              <th>CAS</th>
              <th>Molecule</th>
              <th>Capacity Shock %</th>
              <th>Facility HHI (Pre -&gt; Post)</th>
              <th>Country HHI (Pre -&gt; Post)</th>
              <th>Stockout Window</th>
              <th>Via Stoichiometric Route</th>
            </tr>
          </thead>
          <tbody>
            ${res.hops
              .map(
                (h) => `
              <tr>
                <td><strong>Hop ${h.hop}</strong></td>
                <td><code>${escHtml(h.cas)}</code></td>
                <td>${escHtml(h.name)}</td>
                <td><strong>${(h.share * 100).toFixed(1)}%</strong></td>
                <td>${h.facHhiBefore.toFixed(0)} -&gt; <strong>${h.facHhiAfter.toFixed(0)}</strong></td>
                <td>${h.ctryHhiBefore.toFixed(0)} -&gt; <strong>${h.ctryHhiAfter.toFixed(0)}</strong></td>
                <td>${h.minD}–${h.maxD} days</td>
                <td>${h.viaRoute ? escHtml(h.viaRoute) : "<span class='muted'>Direct disruption</span>"}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  function renderReplayBacktest(runLiveParity) {
    const sumEl = document.getElementById("replay-summary");
    const tbody = document.querySelector("#replay-table tbody");
    if (!REPLAYS || !Array.isArray(REPLAYS.cases)) {
      sumEl.textContent = "Historical replay dataset unavailable.";
      return;
    }

    sumEl.innerHTML = `
      <strong>${REPLAYS.passed_cases} / ${REPLAYS.total_cases}</strong> documented real historical physical chemical cascades passed
      (Mean CAS Recall: <strong>${(REPLAYS.mean_cas_recall * 100).toFixed(1)}%</strong> • Lag Window Overlap: <strong>${(REPLAYS.lag_overlap_rate * 100).toFixed(1)}%</strong>).
    `;

    tbody.innerHTML = REPLAYS.cases
      .map((c) => {
        let jsCbiHtml = "<span class='muted'>Click Verify Parity</span>";
        if (runLiveParity && GRAPH && c.trigger) {
          const jsRes = propagateShockLocal({
            facilityIds: c.trigger.facility_ids || [],
            countries: c.trigger.countries || [],
            regions: c.trigger.regions || [],
            purity: c.trigger.purity || "",
          });
          const diff = Math.abs(jsRes.cbiScore - c.cbi_underwriting_score);
          const matchBadge = diff <= 1.0 ? "badge-ok" : "badge-warn";
          jsCbiHtml = `${scorePill(jsRes.cbiScore)} <span class="badge ${matchBadge}">Δ${diff.toFixed(2)}</span>`;
        }
        return `
          <tr>
            <td><code>${escHtml(c.case_id)}</code></td>
            <td><strong>${escHtml(c.title)}</strong><br><span class="muted">${escHtml(c.disruption_date)}</span></td>
            <td><strong>${(c.cas_recall * 100).toFixed(0)}%</strong> (${c.matched_expected_cas.length}/${c.expected_cas_count})</td>
            <td>${c.max_hops_reached} (min ${c.expected_min_hops})</td>
            <td>${c.predicted_lag_min_days}–${c.predicted_lag_max_days}d vs ${c.observed_lag_min_days}–${c.observed_lag_max_days}d</td>
            <td>${scorePill(c.cbi_underwriting_score)}</td>
            <td>${jsCbiHtml}</td>
            <td>${c.passed ? `<span class="badge badge-ok">PASS</span>` : `<span class="badge badge-danger">FAIL</span>`}</td>
          </tr>`;
      })
      .join("");
  }

  function renderObservatory() {
    if (!CHOKEPOINTS) return;
    const q = document.getElementById("obs-search").value.trim().toLowerCase();
    const ctry = document.getElementById("obs-country").value;
    const status = document.getElementById("obs-status").value;

    const filtered = (CHOKEPOINTS.chokepoints || []).filter((c) => {
      if (ctry && c.country !== ctry) return false;
      const st = c.latest_thermal
        ? c.latest_thermal.baseline_status
        : c.thermal_signature_expected
        ? "baseline_building"
        : "non_thermal_facility";
      if (status && st !== status) return false;
      if (q) {
        const hay = `${c.name} ${c.parent_company || ""} ${c.country} ${c.state_region || ""} ${(c.produced_molecules || []).map((m) => m.cas + " " + m.name).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    document.getElementById("obs-count-label").textContent = `Showing ${filtered.length} of ${CHOKEPOINTS.monitored_complexes_count} tracked Tier-3 complexes`;
    const tbody = document.querySelector("#obs-table tbody");
    tbody.innerHTML = filtered
      .map((c) => {
        const t = c.latest_thermal;
        const st = t
          ? t.baseline_status
          : c.thermal_signature_expected
          ? "baseline_building"
          : "non_thermal_facility";
        const hits = t ? `${t.detections_count} hits / ${t.max_frp_mw != null ? t.max_frp_mw + " MW" : "—"}` : "—";
        const mols = (c.produced_molecules || [])
          .slice(0, 4)
          .map((m) => `<code>${escHtml(m.cas)}</code> ${escHtml(m.name)}`)
          .join("<br>");
        return `
          <tr>
            <td><strong>${escHtml(c.name)}</strong><br><span class="muted">${escHtml(c.parent_company || c.facility_type)}</span></td>
            <td><code>${escHtml(c.country)}</code> ${escHtml(c.state_region || "")}</td>
            <td><code>${c.latitude.toFixed(3)}, ${c.longitude.toFixed(3)}</code></td>
            <td>${statusBadge(st)}</td>
            <td>${escHtml(hits)}</td>
            <td>${mols || "<span class='muted'>—</span>"}</td>
            <td><button class="btn btn-sm" data-sim-fid="${escHtml(c.facility_id)}">Simulate Outage</button></td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll("button[data-sim-fid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchTab("shock");
        document.getElementById("shock-mode").value = "facility";
        populateShockTargets();
        document.getElementById("shock-target").value = btn.dataset.simFid;
        runShockSim();
      });
    });
  }

  function renderProofsAndIncidents() {
    if (!CHOKEPOINTS) return;
    const rekorEl = document.getElementById("rekor-list");
    const proofs = CHOKEPOINTS.rekor_proofs || [];
    if (proofs.length === 0) {
      rekorEl.innerHTML = `<p class="muted">No Rekor proofs exported yet.</p>`;
    } else {
      rekorEl.innerHTML = proofs
        .map(
          (p) => `
        <div class="proof-item">
          <div><strong>${escHtml(p.artifact_type)}</strong> — Log Index <code>#${p.rekor_log_index}</code> ${p.verified_online ? `<span class="badge badge-ok">VERIFIED ONLINE</span>` : ""}</div>
          <div class="muted">SHA-256: <code>${escHtml(p.artifact_sha256)}</code></div>
          <div class="action-row">
            <a href="${escHtml(p.rekor_url)}" target="_blank" rel="noopener noreferrer" class="btn btn-sm">Inspect Public Rekor Entry</a>
            <button class="btn btn-sm" data-rekor-idx="${p.rekor_log_index}" data-rekor-sha="${escHtml(p.artifact_sha256)}">Verify Live in Browser (GET)</button>
            <span class="muted" id="rekor-v-${p.rekor_log_index}"></span>
          </div>
        </div>`
        )
        .join("");

      rekorEl.querySelectorAll("button[data-rekor-idx]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const idx = btn.dataset.rekorIdx;
          const expected = btn.dataset.rekorSha;
          const out = document.getElementById(`rekor-v-${idx}`);
          out.textContent = "Querying rekor.sigstore.dev...";
          try {
            const resp = await fetch(`https://rekor.sigstore.dev/api/v1/log/entries?logIndex=${encodeURIComponent(idx)}`);
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const payload = await resp.json();
            const entry = Object.values(payload)[0];
            const body = JSON.parse(atob(entry.body));
            const hash = body.spec.data.hash.value;
            out.innerHTML =
              hash === expected
                ? `<span class="badge badge-ok">LIVE HASH MATCH (Tree Index #${entry.logIndex})</span>`
                : `<span class="badge badge-danger">HASH MISMATCH</span>`;
          } catch (err) {
            out.textContent = `Check failed: ${err.message}`;
          }
        });
      });
    }

    const incEl = document.getElementById("incidents-list");
    const incs = (CHOKEPOINTS.incidents || []).slice(0, 40);
    incEl.innerHTML = incs
      .map(
        (inc) => `
      <div class="inc-item">
        <div><strong>${escHtml(inc.facility_name)}</strong> (<code>${escHtml(inc.incident_date)}</code> • <code>${escHtml(inc.source_system.toUpperCase())}</code>)</div>
        <div class="muted">${escHtml(inc.summary)}</div>
        <div><a href="${escHtml(inc.source_url)}" target="_blank" rel="noopener noreferrer">Source Provenance</a></div>
      </div>`
      )
      .join("");
  }

  function switchTab(tabId) {
    document.querySelectorAll(".tab").forEach((t) => {
      const active = t.dataset.tab === tabId;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabId}`);
    });
  }

  async function init() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.getElementById("preset-semi").addEventListener("click", () => {
      document.getElementById("bom-input").value = PRESETS.semi;
      runBomScan();
    });
    document.getElementById("preset-battery").addEventListener("click", () => {
      document.getElementById("bom-input").value = PRESETS.battery;
      runBomScan();
    });
    document.getElementById("preset-auto").addEventListener("click", () => {
      document.getElementById("bom-input").value = PRESETS.auto;
      runBomScan();
    });
    document.getElementById("preset-pharma").addEventListener("click", () => {
      document.getElementById("bom-input").value = PRESETS.pharma;
      runBomScan();
    });
    document.getElementById("btn-run-bom").addEventListener("click", runBomScan);
    document.getElementById("btn-download-md").addEventListener("click", () => {
      if (LAST_DOSSIER) downloadBlob("unbreak-bom-dossier.md", renderMarkdownFromDossier(LAST_DOSSIER), "text/markdown");
    });
    document.getElementById("btn-download-json").addEventListener("click", () => {
      if (LAST_DOSSIER) downloadBlob("unbreak-bom-dossier.json", JSON.stringify(LAST_DOSSIER, null, 2), "application/json");
    });
    document.getElementById("shock-mode").addEventListener("change", populateShockTargets);
    document.getElementById("btn-run-shock").addEventListener("click", runShockSim);
    document.getElementById("btn-run-replay-parity").addEventListener("click", () => renderReplayBacktest(true));
    document.getElementById("obs-search").addEventListener("input", renderObservatory);
    document.getElementById("obs-country").addEventListener("change", renderObservatory);
    document.getElementById("obs-status").addEventListener("change", renderObservatory);

    const [gResp, cResp, rResp] = await Promise.all([
      fetch("./data/graph_bundle.json"),
      fetch("./data/chokepoints_live.json"),
      fetch("./data/replay_results.json"),
    ]);
    GRAPH = await gResp.json();
    CHOKEPOINTS = await cResp.json();
    REPLAYS = rResp.ok ? await rResp.json() : null;

    DOWNSTREAM_INDEX = {};
    ROUTES_BY_TARGET = {};
    for (const rxn of GRAPH.reactions || []) {
      (ROUTES_BY_TARGET[rxn.target_cas] = ROUTES_BY_TARGET[rxn.target_cas] || []).push(rxn);
      for (const inp of rxn.inputs || []) {
        if (inp.cas !== rxn.target_cas) {
          (DOWNSTREAM_INDEX[inp.cas] = DOWNSTREAM_INDEX[inp.cas] || []).push({ rxn, role: inp.role });
        }
      }
    }

    document.getElementById("kpi-molecules").textContent = Number(GRAPH.summary.molecules || 0).toLocaleString();
    document.getElementById("kpi-facilities").textContent = Number(GRAPH.summary.facilities || 0).toLocaleString();
    document.getElementById("kpi-excluded").textContent = Number(GRAPH.summary.excluded_non_synthesis_edges || 0).toLocaleString();
    document.getElementById("kpi-reactions").textContent = Number(GRAPH.summary.reactions || 0).toLocaleString();
    document.getElementById("kpi-chokepoints").textContent = Number(CHOKEPOINTS.monitored_complexes_count || 0).toLocaleString();
    document.getElementById("badge-updated").textContent = `Updated ${GRAPH.generated_at_utc}`;
    document.getElementById("badge-rekor").textContent = `REKOR PROOFS: ${Number(CHOKEPOINTS.rekor_proofs_count || 0).toLocaleString()}`;

    const countries = Array.from(new Set((CHOKEPOINTS.chokepoints || []).map((c) => c.country))).sort();
    const cSel = document.getElementById("obs-country");
    countries.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c;
      opt.textContent = c;
      cSel.appendChild(opt);
    });

    populateShockTargets();
    renderObservatory();
    renderReplayBacktest(true);
    renderProofsAndIncidents();
    document.getElementById("bom-input").value = PRESETS.semi;
  }

  if (typeof window === "undefined" && typeof globalThis !== "undefined") {
    globalThis.__UNBREAK_ENGINE__ = {
      loadBundle(bundle) {
        GRAPH = bundle;
        DOWNSTREAM_INDEX = {};
        ROUTES_BY_TARGET = {};
        for (const rxn of GRAPH.reactions || []) {
          (ROUTES_BY_TARGET[rxn.target_cas] = ROUTES_BY_TARGET[rxn.target_cas] || []).push(rxn);
          for (const inp of rxn.inputs || []) {
            if (inp.cas !== rxn.target_cas) {
              (DOWNSTREAM_INDEX[inp.cas] = DOWNSTREAM_INDEX[inp.cas] || []).push({ rxn, role: inp.role });
            }
          }
        }
      },
      propagateShockLocal,
      evaluateRouteAlternatives,
      traceUpstreamChokepoints,
      rankSubstitutesLocal,
    };
  } else {
    init().catch((err) => {
      document.getElementById("badge-updated").textContent = `Bundle load error: ${err.message}`;
    });
  }
})();
