#!/usr/bin/env python3
"""Live probe for NIH PubChem PUG REST & PUG View APIs."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
SAMPLES_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {"User-Agent": "UnbreakAnyMolecule-Recon/1.0"}


def fetch_json(url: str, timeout: int = 20):
    t0 = time.time()
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return {
            "status": resp.status,
            "elapsed_ms": round((time.time() - t0) * 1000, 1),
            "throttling": resp.headers.get("X-Throttling-Control"),
            "content_type": resp.headers.get("Content-Type"),
            "data": data,
        }


def main():
    test_cas = [
        ("7664-39-3", "Hydrogen fluoride"),
        ("872-50-4", "N-Methyl-2-pyrrolidone"),
        ("10025-78-2", "Trichlorosilane"),
        ("101-68-8", "MDI"),
        ("75980-60-8", "TPO photoinitiator"),
    ]
    results = {"cas_to_cid": {}, "properties_batch": None, "synonyms_sample": None, "pug_view_ghs": None, "pug_view_mfg": None}
    cids = []

    for cas, label in test_cas:
        url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{urllib.parse.quote(cas)}/cids/JSON"
        try:
            r = fetch_json(url)
            cid_list = r["data"].get("IdentifierList", {}).get("CID", [])
            results["cas_to_cid"][cas] = {
                "label": label,
                "url": url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "throttling": r["throttling"],
                "cids": cid_list[:5],
            }
            if cid_list:
                cids.append(str(cid_list[0]))
        except Exception as e:
            results["cas_to_cid"][cas] = {"error": str(e), "url": url}
        time.sleep(0.25)

    # Test batch property lookup - note exact property names supported by PubChem
    props = "MolecularFormula,MolecularWeight,CanonicalSMILES,IsomericSMILES,ConnectivitySMILES,SMILES,InChIKey,IUPACName"
    if cids:
        prop_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{','.join(cids)}/property/{props}/JSON"
        try:
            r = fetch_json(prop_url)
            results["properties_batch"] = {
                "url": prop_url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "throttling": r["throttling"],
                "returned_keys": list(r["data"]["PropertyTable"]["Properties"][0].keys()),
                "properties": r["data"]["PropertyTable"]["Properties"],
            }
        except Exception as e:
            # Try fallback property set if CanonicalSMILES/IsomericSMILES deprecated
            props2 = "MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,InChIKey,IUPACName"
            prop_url2 = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{','.join(cids)}/property/{props2}/JSON"
            try:
                r2 = fetch_json(prop_url2)
                results["properties_batch"] = {
                    "first_error": str(e),
                    "fallback_url": prop_url2,
                    "status": r2["status"],
                    "elapsed_ms": r2["elapsed_ms"],
                    "throttling": r2["throttling"],
                    "returned_keys": list(r2["data"]["PropertyTable"]["Properties"][0].keys()),
                    "properties": r2["data"]["PropertyTable"]["Properties"],
                }
            except Exception as e2:
                results["properties_batch"] = {"error": str(e), "fallback_error": str(e2)}
        time.sleep(0.25)

        # Synonyms for first CID (HF)
        syn_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cids[0]}/synonyms/JSON"
        try:
            r = fetch_json(syn_url)
            syns = r["data"]["InformationList"]["Information"][0]["Synonym"]
            results["synonyms_sample"] = {
                "url": syn_url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "throttling": r["throttling"],
                "total_synonyms": len(syns),
                "first_15": syns[:15],
            }
        except Exception as e:
            results["synonyms_sample"] = {"error": str(e), "url": syn_url}
        time.sleep(0.25)

        # PUG View GHS Classification
        ghs_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/data/compound/{cids[0]}/JSON?heading=GHS+Classification"
        try:
            r = fetch_json(ghs_url)
            rec = r["data"].get("Record", {})
            refs = rec.get("Reference", [])
            secs = rec.get("Section", [])
            results["pug_view_ghs"] = {
                "url": ghs_url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "throttling": r["throttling"],
                "record_title": rec.get("RecordTitle"),
                "top_sections": [s.get("TOCHeading") for s in secs],
                "reference_count": len(refs),
            }
            (SAMPLES_DIR / "pubchem_pug_view_ghs_hf.json").write_text(
                json.dumps(r["data"], indent=2)[:15000]
            )
        except Exception as e:
            results["pug_view_ghs"] = {"error": str(e), "url": ghs_url}
        time.sleep(0.25)

        # PUG View Use and Manufacturing (for industrial synthesis pathways / methods of manufacturing!)
        mfg_url = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug_view/data/compound/{cids[0]}/JSON?heading=Methods+of+Manufacturing"
        try:
            r = fetch_json(mfg_url)
            rec = r["data"].get("Record", {})
            results["pug_view_mfg"] = {
                "url": mfg_url,
                "status": r["status"],
                "elapsed_ms": r["elapsed_ms"],
                "throttling": r["throttling"],
                "record_title": rec.get("RecordTitle"),
                "top_sections": [s.get("TOCHeading") for s in rec.get("Section", [])],
            }
            (SAMPLES_DIR / "pubchem_pug_view_mfg_hf.json").write_text(
                json.dumps(r["data"], indent=2)[:15000]
            )
        except Exception as e:
            results["pug_view_mfg"] = {"error": str(e), "url": mfg_url}

    out = SAMPLES_DIR / "pubchem_probe_result.json"
    out.write_text(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
