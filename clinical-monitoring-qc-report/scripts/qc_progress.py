"""Vaccination progress by site, enrolled group and dose."""
import hashlib
import json
from collections import defaultdict

from qc_normalize import dose


def dropout_evidence(records):
    people = defaultdict(lambda: {"dropout": [], "vaccination": []})
    for role in ("dropout", "vaccination"):
        for row in records[role]:
            if role == "dropout" and "脱落" not in row["kind"]:
                continue
            people[row["site"], row["subject"]][role].append(row)
    reviews = []
    for (site, subject), rows in sorted(people.items()):
        if not rows["dropout"]:
            continue
        content = {role: sorted(json.dumps(r["progress_source"], ensure_ascii=False, sort_keys=True)
                                for r in items) for role, items in rows.items()}
        digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()
        reviews.append({
            "site": site, "subject": subject, "evidence_sha256": digest,
            "first_missed_dose": None, "reason": "",
            "records": rows,
        })
    return reviews


def add_progress(result, records, audit, settings, blocked, issues):
    def notice(reason, refs=()):
        issues.append(dict(metric="vaccination_progress", reason=reason, refs=list(refs), blocks=False))

    groups = {(r["site"], r["subject"]): r["group"] for r in audit["subject_groups"]}
    enrolled = defaultdict(set)
    for key, group in groups.items():
        enrolled[key[0], group].add(key)
    seen, actual = defaultdict(set), defaultdict(set)
    by_person = defaultdict(set)
    bad_sites = set()
    for row in records["vaccination"]:
        key = row["site"], row["subject"]
        d = dose(row["dose"])
        group = groups.get(key)
        if not group or not d:
            bad_sites.add(key[0])
            notice(f"{key[0]}接种记录无法匹配入组组别或识别剂次", row["refs"])
            continue
        bucket = key[0], group, int(d)
        seen[bucket].add(key)
        if row["done"] == "是":
            actual[bucket].add(key)
            by_person[key].add(int(d))

    reviews = {}
    for row in settings.get("dropout_dose_reviews", []):
        key = row["site"], row["subject"]
        if key in reviews:
            raise ValueError("脱落剂次核对重复受试者")
        reviews[key] = row

    approved, unresolved = {}, set()
    unknown_dropout_sites = set()
    current = dropout_evidence(records)
    for row in current:
        key = row["site"], row["subject"]
        review = reviews.get(key, {})
        first = review.get("first_missed_dose")
        refs = [ref for record in row["records"]["dropout"] for ref in record["refs"]]
        if key not in groups:
            unknown_dropout_sites.add(key[0])
            notice(f"{key[0]}脱落记录无法匹配入组组别", refs)
        elif (row["evidence_sha256"] == review.get("evidence_sha256")
              and type(first) is int and first >= 1 and str(review.get("reason") or "").strip()
              and all(d < first for d in by_person[key])):
            approved[key] = first
        else:
            unresolved.add(key)
            notice(f"{key[0]} {key[1]} 脱落影响剂次缺少有效核对或与接种记录冲突", refs)

    result["vaccination_progress"] = []
    result["vaccination_progress_omissions"] = []
    audit["vaccination_progress_exclusions"] = {}
    for (site, group, d) in sorted(seen):
        key = site, group, d
        members = enrolled[site, group]
        reason = None
        if {"enrolled", "enrollment_groups", "vaccinations"} & blocked or site in bad_sites or "" in bad_sites:
            reason = "入组或接种来源不完整"
        elif d > 1 and ("dropouts" in blocked or site in unknown_dropout_sites
                        or "" in unknown_dropout_sites or members & unresolved):
            reason = "脱落资料或影响剂次未核实"
        excluded = {k for k in members if d > 1 and approved.get(k, d + 1) <= d}
        expected = members - excluded
        if reason is None and (not expected or not actual[key] <= expected):
            reason = "无应接种人员或已接种名单与应接种名单冲突"
        if reason:
            result["vaccination_progress_omissions"].append(dict(site=site, group=group, dose=d, reason=reason))
            continue
        n, N = len(actual[key]), len(expected)
        result["vaccination_progress"].append(dict(site=site, group=group, dose=d, n=n, N=N,
                                                  remaining=N-n, pct=100*n/N))
        audit["vaccination_progress_exclusions"]["|".join((site, group, str(d)))] = sorted(k[1] for k in excluded)
