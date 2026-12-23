#!/usr/bin/env python3
"""Account enrichment: list + ICP-derived fields -> CSV and one-box HTML page.

Commands (stdlib only):
  inputs    normalize and dedupe an account CSV into inputs.json
  batch     print one batch of inputs, ready to paste into the Sumble call
  plan      validate fields.json, print the entities to request and the cost
  base-sql  print the SQL for the basic fields (location, employees, stack)
  check     coverage and spread per field, on a sample or the full run
  build     write enrichment.csv, enrichment.json and enrichment.html
"""

from __future__ import annotations

import argparse
import ast
import csv
import datetime as dt
import json
import operator
import re
import sys
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "enrichment-template.html"
PLACEHOLDER = "/*__ENRICH_DATA__*/null"
MIN_POSTS = 30  # below this many posts in 12 months, a zero is not evidence
GROUPS = ("fit", "timing", "disqualifier")
FORMATS = ("int", "pct", "growth", "flag", "text")
STACK_CATEGORIES = [
    "cloud-vendor", "cloud-data-warehouse", "crm", "enterprise-resource-planning",
    "erp-and-business-management-software", "ci-cd", "coding-agents",
    "it-service-management-tools", "logging-observability-monitoring",
]  # fmt: skip


def load(path: str | Path) -> Any:
    """Read JSON, including MCP results saved as [{"type": "text", "text": "..."}]."""
    data = json.loads(Path(path).read_text())
    if isinstance(data, list) and data and isinstance(data[0], dict) and "text" in data[0]:
        return json.loads(data[0]["text"])
    return data


def domain(url: str) -> str:
    u = re.sub(r"^https?://", "", (url or "").strip().lower())
    u = re.sub(r"^www\d?\.", "", re.split(r"[/?#]", u)[0]).rstrip(".")
    return u if "." in u and " " not in u else ""


# ---------- inputs ----------


def find_col(header: list[str], given: str | None, words: tuple[str, ...]) -> str | None:
    if given:
        if given not in header:
            sys.exit(f"column '{given}' not found. Columns: {header}")
        return given
    for w in words:
        for h in header:
            if w in h.lower():
                return h
    return None


def cmd_inputs(a: argparse.Namespace) -> None:
    with open(a.csv, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        sys.exit("the CSV has no rows")
    header = list(rows[0])
    url_col = find_col(header, a.url_col, ("website", "domain", "url"))
    name_col = find_col(header, a.name_col, ("account name", "company name", "company", "name"))
    loc_col = find_col(header, a.country_col, ("country",))
    unique: dict[str, dict] = {}
    keys = []
    for r in rows:
        d = domain(r.get(url_col) or "") if url_col else ""
        name = (r.get(name_col) or "").strip() if name_col else ""
        loc = (r.get(loc_col) or "").strip() if loc_col else ""
        key = d or f"{name}|{loc}".lower()
        keys.append(key)
        if key.strip("|") and key not in unique:
            # Send all three: a website alone misses about a third of a messy CRM list.
            item = {k: v for k, v in (("url", d), ("name", name), ("location", loc)) if v}
            unique[key] = item
    out = {
        "header": header, "url_col": url_col, "name_col": name_col, "country_col": loc_col,
        "rows": rows, "keys": keys, "unique": unique,
    }  # fmt: skip
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False))
    print(json.dumps({
        "rows": len(rows), "unique_accounts": len(unique),
        "no_website": sum(1 for v in unique.values() if "url" not in v),
        "columns": {"website": url_col, "name": name_col, "country": loc_col},
        "batches_of_200": -(-len(unique) // 200),
    }))  # fmt: skip


def cmd_batch(a: argparse.Namespace) -> None:
    items = list(load(a.inputs)["unique"].values())
    if a.sample:
        step = max(1, len(items) // a.sample)
        items = items[::step][: a.sample]
    else:
        items = items[(a.n - 1) * a.size : a.n * a.size]
    print(json.dumps(items, ensure_ascii=False, separators=(",", ":")))


# ---------- fields ----------


def input_key(i: dict) -> tuple:
    return (i["type"], i["term"], i.get("since"), i.get("granularity"))


def validate_fields(spec: dict) -> list[str]:
    """The gate: no enrichment without an ICP, and no field without a line of it."""
    errs = []
    icp = spec.get("icp") or {}
    sources = icp.get("sources") or []
    if not icp.get("summary"):
        errs.append("icp.summary is empty: pull the ICP first (Step 1)")
    if len(sources) < 2 or any(not s.get("label") for s in sources):
        errs.append("icp.sources needs at least 2 labelled sources")
    site = domain(spec.get("website") or "")
    if not site or not any(site in domain(s.get("url") or "") for s in sources):
        errs.append("icp.sources must include a page from the company's own website")
    fields = spec.get("fields") or []
    if len(fields) != 10:
        errs.append(f"need exactly 10 fields, found {len(fields)}")
    if len({f.get("key") for f in fields}) != len(fields):
        errs.append("field keys must be unique")
    for f in fields:
        k = f.get("key") or "?"
        for req in ("key", "label", "why", "icp_line", "value", "format", "strong_label"):
            if not f.get(req):
                errs.append(f"{k}: '{req}' is missing")
        if f.get("group") not in GROUPS:
            errs.append(f"{k}: group must be one of {GROUPS}")
        if f.get("format") not in FORMATS:
            errs.append(f"{k}: format must be one of {FORMATS}")
        if f.get("group") == "disqualifier":
            if not f.get("fail") or not f.get("fail_label"):
                errs.append(f"{k}: a disqualifier needs 'fail' and 'fail_label'")
        elif not f.get("strong"):
            errs.append(f"{k}: 'strong' (the expression that counts as a match) is missing")
        for i in (f.get("inputs") or {}).values():
            if not all(i.get(x) for x in ("type", "term", "metric")):
                errs.append(f"{k}: every input needs type, term and metric")
    if sum(f.get("group") == "disqualifier" for f in fields) < 2:
        errs.append("need at least 2 disqualifier fields")
    if sum(bool(f.get("generic")) for f in fields) > 2:
        errs.append("more than 2 fields are marked generic: replace them with ICP ones")
    return errs


def entities_for(spec: dict) -> list[dict]:
    merged: dict[tuple, dict] = {}
    for f in spec["fields"]:
        for i in (f.get("inputs") or {}).values():
            e = merged.setdefault(input_key(i), {"type": i["type"], "term": i["term"], "metrics": []})
            for opt in ("since", "granularity"):
                if i.get(opt):
                    e[opt] = i[opt]
            if i["metric"] not in e["metrics"]:
                e["metrics"].append(i["metric"])
    return list(merged.values())


def cmd_plan(a: argparse.Namespace) -> None:
    spec = load(a.fields)
    errs = validate_fields(spec)
    if errs:
        sys.exit("fields.json is not ready:\n- " + "\n- ".join(errs))
    ents = entities_for(spec)
    metrics = sum(len(e["metrics"]) for e in ents)
    n = a.accounts
    if a.inputs:
        n = len(load(a.inputs)["unique"])
    per = metrics + 1  # one credit for the match
    basics = 3
    print(json.dumps({
        "entities": ents, "credits_per_account": per + basics,
        "accounts": n, "estimated_credits": n * (per + basics) if n else None,
        "calls_of_200": -(-n // 200) if n else None,
        "credits_per_full_call": per * 200,
    }, indent=1))  # fmt: skip


# ---------- raw results ----------


def read_raw(paths: list[str]) -> tuple[dict[int, dict], dict[str, int], list[dict]]:
    """Return orgs by id, input key -> id, and the inputs that matched nothing."""
    orgs: dict[int, dict] = {}
    by_key: dict[str, int] = {}
    misses = []
    for p in paths:
        for o in load(p).get("organizations") or []:
            at, inp = o.get("attributes") or {}, o.get("input") or {}
            key = domain(inp.get("url") or "") or (
                f"{inp.get('name') or ''}|{inp.get('location') or ''}".lower()
            )
            if not at.get("id"):
                misses.append(inp)
                continue
            by_key[key] = at["id"]
            orgs.setdefault(at["id"], o)
    return orgs, by_key, misses


def cmd_base_sql(a: argparse.Namespace) -> None:
    orgs, _, _ = read_raw(a.raw)
    ids = sorted(orgs)[(a.n - 1) * a.size : a.n * a.size]
    if not ids:
        sys.exit("no ids in this batch")
    lst = ",".join(map(str, ids))
    cats = ",".join(f"'{c}'" for c in (a.categories.split(",") if a.categories else STACK_CATEGORIES))
    print(
        "WITH j AS (SELECT id,organization_id oid FROM denormalized_jobs WHERE organization_id IN "
        f"({lst}) AND datetime_pulled>=current_date-INTERVAL 12 MONTH),"
        "p AS (SELECT oid,count(*) n FROM j GROUP BY 1),"
        f"c AS (SELECT DISTINCT tech_slug,tech_name FROM technology_categories WHERE slug IN ({cats})),"
        "s AS (SELECT j.oid,c.tech_name t,count(DISTINCT j.id) n FROM j JOIN job_technologies jt ON "
        "jt.id=j.id JOIN technologies_by_slug b ON b.id=jt.technology_id JOIN c ON c.tech_slug=b.slug "
        "GROUP BY 1,2),"
        "r AS (SELECT oid,string_agg(t,', ' ORDER BY n DESC) st FROM (SELECT * FROM s QUALIFY "
        "row_number() OVER (PARTITION BY oid ORDER BY n DESC)<=6) GROUP BY 1) "
        "SELECT o.id,o.slug s,left(regexp_replace(o.headquarters_location,'\\s+',' ','g'),60) h,"
        "o.headquarters_country c,o.total_employees e,o.total_employees_basis b,o.industry i,"
        "round(coalesce(o.revenue_usd,o.revenue_estimate_usd)/1e6) r,"
        "list_filter(o.tags,lambda x: x IN ('it_services','professional_services',"
        "'org_type_recruitment_agency','closed','acquired_and_absorbed')) g,o.is_staffing_org f,"
        "p.n p,r.st t FROM organizations o LEFT JOIN p ON p.oid=o.id LEFT JOIN r ON r.oid=o.id "
        f"WHERE o.id IN ({lst})"
    )


def read_base(paths: list[str]) -> dict[int, dict]:
    return {r["id"]: r for p in paths for r in load(p).get("data") or []}


# ---------- expressions ----------

OPS: dict[type, Any] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: lambda x, y: x / y if y else None, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne,
}  # fmt: skip
FUNCS = {"min": min, "max": max, "round": round}


def evaluate(expr: str, env: dict[str, Any]) -> Any:
    """Arithmetic, comparisons, and/or/not, x if y else z, in. None propagates."""

    def ev(n: ast.AST) -> Any:
        if isinstance(n, ast.Constant):
            return n.value
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(x) for x in n.elts]
        if isinstance(n, ast.Name):
            if n.id not in env:
                raise ValueError(f"unknown name '{n.id}' in: {expr}")
            return env[n.id]
        if isinstance(n, ast.BinOp):
            x, y = ev(n.left), ev(n.right)
            return None if x is None or y is None else OPS[type(n.op)](x, y)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.Not):
                return not v
            return None if v is None else -v
        if isinstance(n, ast.BoolOp):
            vals = (ev(v) for v in n.values)
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.IfExp):
            return ev(n.body) if ev(n.test) else ev(n.orelse)
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            x, y = ev(n.left), ev(n.comparators[0])
            if isinstance(n.ops[0], ast.In):
                return x in (y or [])
            if isinstance(n.ops[0], ast.NotIn):
                return x not in (y or [])
            if isinstance(n.ops[0], ast.Is):
                return x is y
            return False if x is None or y is None else OPS[type(n.ops[0])](x, y)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS:
            args = [ev(x) for x in n.args]
            return None if None in args else FUNCS[n.func.id](*args)
        raise ValueError(f"not allowed in an expression: {expr}")

    return ev(ast.parse(expr, mode="eval").body)


def evaluate_account(spec: dict, org: dict, base: dict) -> list[dict]:
    index = {
        (e["type"], e["term"], e.get("granularity")): [] for e in org.get("entities") or []
    }
    for e in org.get("entities") or []:
        index[(e["type"], e["term"], e.get("granularity"))].append(e)
    # Results come back in request order without `since`, so pair them by position.
    order: dict[tuple, dict] = {}
    seen: dict[tuple, int] = {}
    for q in entities_for(spec):
        short = (q["type"], q["term"], q.get("granularity"))
        pos = seen.get(short, 0)
        seen[short] = pos + 1
        got = index.get(short) or []
        order[input_key(q)] = got[pos] if pos < len(got) else {}
    tags = base.get("g") or []
    env0 = {
        "employees": base.get("e"), "revenue_musd": base.get("r"), "posts": base.get("p") or 0,
        "country": base.get("c"), "industry": base.get("i"), "tags": tags,
        "is_services": any(t in tags for t in ("it_services", "org_type_recruitment_agency"))
        or bool(base.get("f")),
        "org": (org.get("attributes") or {}).get("name"),
        "org_domain": domain((org.get("attributes") or {}).get("url") or ""),
    }  # fmt: skip
    cells = []
    for f in spec["fields"]:
        env, url, from_posts = dict(env0), None, False
        for name, i in (f.get("inputs") or {}).items():
            e = order.get(input_key(i)) or {}
            v = e.get(i["metric"])
            if v is None and i["metric"].endswith("_count"):
                v = 0
            env[name] = v
            url = url or e.get(i["metric"] + "_url") or next(
                (e[u] for u in ("people_count_url", "job_post_count_url") if e.get(u)), None
            )
            from_posts |= "job_post" in i["metric"]
        val = evaluate(f["value"], env)
        env["value"] = val
        verdict = ""
        if f.get("fail") and evaluate(f["fail"], env):
            verdict = "fail"
        elif f.get("strong") and evaluate(f["strong"], env):
            verdict = "strong"
        elif val is None or (from_posts and not val and env0["posts"] < MIN_POSTS):
            verdict = "unknown"
        # Say what is missing, so a gap never reads as a "no".
        gap = ""
        if verdict == "unknown":
            n = env0["posts"]
            if from_posts and n < MIN_POSTS:
                gap = f"Only {n} job post{'s' if n != 1 else ''} seen" if n else "No job posts seen"
            else:
                gap = "Too few posts to compare" if from_posts else "Not in Sumble"
        cells.append({
            "v": round(val, 4) if isinstance(val, float) else val, "s": verdict, "u": url, "g": gap,
        })  # fmt: skip
    return cells


def cmd_check(a: argparse.Namespace) -> None:
    spec = load(a.fields)
    orgs, _, misses = read_raw(a.raw)
    base = read_base(a.base or [])
    table = [evaluate_account(spec, o, base.get(i, {})) for i, o in orgs.items()]
    n = len(table) or 1
    print(f"{len(table)} accounts, {len(misses)} not matched, basics for {len(base)}")
    for k, f in enumerate(spec["fields"]):
        col = [r[k] for r in table]
        share = {s: sum(c["s"] == s for c in col) / n for s in ("strong", "fail", "unknown")}
        filled = sum(c["v"] not in (None, 0, False, "") for c in col) / n
        note = ""
        if f["group"] == "disqualifier":
            if share["fail"] > 0.5:
                note = "  <- rules out most of the list: re-read the ICP or loosen it"
            elif share["fail"] == 0:
                note = "  <- rules nobody out"
        elif share["strong"] > 0.8:
            note = "  <- nearly everyone matches: raise the bar"
        elif share["strong"] < 0.03:
            note = "  <- almost nobody matches: broaden or replace"
        print(
            f"{f['key']:<24} filled {filled:4.0%}  match {share['strong']:4.0%}  "
            f"ruled out {share['fail']:4.0%}  not enough data {share['unknown']:4.0%}{note}"
        )


# ---------- build ----------


def match_note(given: str, got: str) -> str:
    """Flag rows where the matched company's website is not the one in the list."""
    if not given:
        return "Matched by name: check"
    if given == got or given.endswith("." + got) or got.endswith("." + given):
        return "OK"
    return "Different website: check"


def show(v: Any, fmt: str) -> str:
    if v is None:
        return ""
    if fmt == "pct":
        return f"{v * 100:.1f}%"
    if fmt == "growth":
        return f"{v:+.1f}%"
    if fmt == "flag":
        return "Yes" if v else "No"
    return str(v)


def cmd_build(a: argparse.Namespace) -> None:
    spec = load(a.fields)
    errs = validate_fields(spec)
    if errs:
        sys.exit("fields.json is not ready:\n- " + "\n- ".join(errs))
    orgs, by_key, misses = read_raw(a.raw)
    base = read_base(a.base)
    fields = spec["fields"]
    accounts = {}
    for i, o in orgs.items():
        b, at = base.get(i, {}), o["attributes"]
        cells = evaluate_account(spec, o, b)
        fails = [f["fail_label"] for f, c in zip(fields, cells) if c["s"] == "fail"]
        accounts[i] = {
            "id": i, "n": at["name"], "d": at.get("url"),
            "u": at.get("sumble_url") or f"https://sumble.com/orgs/{at.get('slug')}",
            "h": b.get("h") or "", "c": b.get("c") or "", "e": b.get("e"), "eb": b.get("b"),
            "i": b.get("i") or "", "r": b.get("r"), "t": b.get("t") or "", "p": b.get("p") or 0,
            "m": sum(c["s"] == "strong" for c in cells), "x": fails,
            "f": [[c["v"], c["s"], c["u"], c["g"]] for c in cells],
        }  # fmt: skip
    ranked = sorted(accounts.values(), key=lambda x: (bool(x["x"]), -x["m"], -(x["e"] or 0)))
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # CSV: the user's own rows and columns first, so it can go straight back into a CRM.
    if a.inputs:
        inp = load(a.inputs)
        source = [(r, by_key.get(k)) for r, k in zip(inp["rows"], inp["keys"])]
        header = inp["header"]
        name_col = inp["name_col"]
        unmatched = [r.get(name_col) or "" for r, i in source if i is None]
    else:
        source = [({}, x["id"]) for x in ranked]
        header, unmatched = [], [m.get("name") or m.get("url") or "" for m in misses]
    basics = ["Matched company", "Matched website", "Match check", "Sumble URL", "HQ location", "HQ country", "Employees",
              "Industry", "Revenue (USD M)", "Tech stack", "ICP fields met", "Ruled out because"]  # fmt: skip
    with (out / "enrichment.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([*header, *basics, *(f["label"] for f in fields)])
        for r, i in source:
            row = [r.get(h, "") for h in header]
            x = accounts.get(i) if i else None
            if not x:
                w.writerow([*row, "No match", *[""] * (len(basics) - 1 + len(fields))])
                continue
            given = domain(r.get(inp["url_col"]) or "") if a.inputs and inp.get("url_col") else ""
            row += [x["n"], x["d"], match_note(given, x["d"] or ""), x["u"], x["h"], x["c"], x["e"], x["i"], x["r"], x["t"], x["m"], "; ".join(x["x"])]
            row += [
                g if s == "unknown" else show(v, f["format"])
                for f, (v, s, _, g) in zip(fields, x["f"])
            ]
            w.writerow(row)

    data = {
        "company": spec["company"], "website": spec["website"], "icp": spec["icp"],
        "list": a.list_name or spec.get("list_name") or "", "date": a.today,
        "summary": f"{len(ranked):,} accounts enriched with 10 fields built from the {spec['company']} ICP. "
        f"{sum(bool(x['x']) for x in ranked):,} ruled out.",
        "rows_in": len(source), "unmatched": unmatched, "min_posts": MIN_POSTS,
        "fields": [{k: f.get(k) for k in ("key", "label", "group", "why", "icp_line", "icp_url",
                    "format", "strong_label", "fail_label", "how")} for f in fields],
        "accounts": ranked,
    }  # fmt: skip
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    (out / "enrichment.json").write_text(text)
    html = TEMPLATE.read_text()
    assert PLACEHOLDER in html, "template is missing the data placeholder"
    title = "Sumble" if spec["company"].lower() == "sumble" else f"Sumble × {spec['company']}"
    html = html.replace("<title>Account enrichment</title>", f"<title>{title}</title>", 1)
    html = html.replace(PLACEHOLDER, text.replace("</", "<\\/").replace("<!--", "<\\u0021--"), 1)
    (out / "enrichment.html").write_text(html)
    print(json.dumps({
        "html": str(out / "enrichment.html"), "csv": str(out / "enrichment.csv"),
        "rows_in": len(source), "companies": len(ranked), "unmatched_rows": len(unmatched),
        "ruled_out": sum(bool(x["x"]) for x in ranked), "no_basics": len(set(orgs) - set(base)),
        "summary": data["summary"], "bytes": len(html),
    }, ensure_ascii=False))  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("inputs")
    s.add_argument("--csv", required=True)
    s.add_argument("--url-col")
    s.add_argument("--name-col")
    s.add_argument("--country-col")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_inputs)
    s = sub.add_parser("batch")
    s.add_argument("--inputs", required=True)
    s.add_argument("--n", type=int, default=1)
    s.add_argument("--size", type=int, default=200)
    s.add_argument("--sample", type=int, default=0, help="spread N accounts across the list")
    s.set_defaults(fn=cmd_batch)
    s = sub.add_parser("plan")
    s.add_argument("--fields", required=True)
    s.add_argument("--inputs")
    s.add_argument("--accounts", type=int, default=0)
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("base-sql")
    s.add_argument("--raw", required=True, nargs="+")
    s.add_argument("--n", type=int, default=1)
    s.add_argument("--size", type=int, default=250)
    s.add_argument("--categories", help="comma list of technology category slugs for the stack")
    s.set_defaults(fn=cmd_base_sql)
    s = sub.add_parser("check")
    s.add_argument("--fields", required=True)
    s.add_argument("--raw", required=True, nargs="+")
    s.add_argument("--base", nargs="+")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("build")
    s.add_argument("--fields", required=True)
    s.add_argument("--raw", required=True, nargs="+")
    s.add_argument("--base", required=True, nargs="+")
    s.add_argument("--inputs")
    s.add_argument("--list-name")
    s.add_argument("--out-dir", required=True)
    s.add_argument("--today", default=dt.date.today().isoformat())
    s.set_defaults(fn=cmd_build)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
