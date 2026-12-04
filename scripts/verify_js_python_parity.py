#!/usr/bin/env python3
"""Verify < 1% solver parity between Python `propagator.py` and client-side `web/app.js`."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from unbreak_anymolecule.db import DEFAULT_DB_PATH
from unbreak_anymolecule.export.bundle import CANONICAL_HISTORICAL_SCENARIOS
from unbreak_anymolecule.graph import ShockRequest, compile_graph, propagate_shock

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    graph = compile_graph(DEFAULT_DB_PATH)
    bundle_path = ROOT / "web" / "data" / "graph_bundle.json"
    app_js_path = ROOT / "web" / "app.js"

    cases = [
        {
            "case_id": sc.case_id,
            "facilityIds": list(sc.disrupted_facility_ids),
            "countries": list(sc.disrupted_countries),
            "regions": [list(r) for r in sc.disrupted_regions],
            "casShocks": dict(sc.disrupted_cas_shocks),
            "purity": sc.required_purity_grade or "",
        }
        for sc in CANONICAL_HISTORICAL_SCENARIOS
    ]
    cases.append(
        {
            "case_id": "DIRECT-ACETIC-ACID-100PCT",
            "facilityIds": [],
            "countries": [],
            "regions": [],
            "casShocks": {"64-19-7": 1.0},
            "purity": "",
        }
    )

    js_harness = f"""
const fs = require("fs");
require({json.dumps(str(app_js_path))});
const bundle = JSON.parse(fs.readFileSync({json.dumps(str(bundle_path))}, "utf8"));
globalThis.__UNBREAK_ENGINE__.loadBundle(bundle);
const cases = {json.dumps(cases)};
const out = {{}};
for (const c of cases) {{
  const res = globalThis.__UNBREAK_ENGINE__.propagateShockLocal(c);
  out[c.case_id] = {{
    cbi: res.cbiScore,
    maxHops: res.maxHopsReached,
    hops: Object.fromEntries(res.hops.map(h => [h.cas, {{hop: h.hop, share: Math.round(h.share * 10000) / 10000}}]))
  }};
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(["node", "-e", js_harness], capture_output=True, text=True, check=True)
    js_results = json.loads(proc.stdout)

    failures = 0
    for c in cases:
        cid = c["case_id"]
        py_res = propagate_shock(
            graph,
            ShockRequest(
                disrupted_facility_ids=tuple(c["facilityIds"]),
                disrupted_countries=tuple(c["countries"]),
                disrupted_regions=tuple((r[0], r[1]) for r in c["regions"]),
                disrupted_cas_shocks=dict(c["casShocks"]),
                required_purity_grade=c["purity"] or None,
            ),
        )
        js_res = js_results[cid]
        cbi_diff = abs(py_res.cbi_underwriting_score - js_res["cbi"])
        py_shares = {h.cas_number: h.affected_capacity_share for h in py_res.hops}
        js_shares = {k: v["share"] for k, v in js_res["hops"].items()}
        common = set(py_shares) & set(js_shares)
        max_share_diff = max((abs(py_shares[k] - js_shares[k]) for k in common), default=0.0)
        ok = cbi_diff <= 1.0 and max_share_diff <= 0.01 and set(py_shares) == set(js_shares)
        mark = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1
        print(
            f"[{mark}] {cid}: PY_CBI={py_res.cbi_underwriting_score:.2f} JS_CBI={js_res['cbi']:.2f} "
            f"(Δ={cbi_diff:.2f}) | hops PY={py_res.max_hops_reached} JS={js_res['maxHops']} | "
            f"mols PY={len(py_shares)} JS={len(js_shares)} | max_share_diff={max_share_diff:.4f}"
        )

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
