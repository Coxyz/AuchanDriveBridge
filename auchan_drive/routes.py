"""Transforme des captures réseau (JSONL) en catalogue de routes."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_NUM_SEGMENT_RE = re.compile(r"(?<=/)\d{2,}(?=/|$)")
_PRODUCT_RE = re.compile(r"/[^/]+/pr-C\d+")
_CATEGORY_RE = re.compile(r"/(ca|ep|s)-[A-Za-z0-9-]+")


def template_path(path: str) -> str:
    p = _PRODUCT_RE.sub("/{slug}/pr-{ref}", path)
    p = _UUID_RE.sub("{uuid}", p)
    p = _CATEGORY_RE.sub(lambda m: f"/{m.group(1)}-{{id}}", p)
    return _NUM_SEGMENT_RE.sub("{n}", p)


def _keys(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        if raw.lstrip()[:1] in ("{", "["):
            # JSON tronqué par la capture : ne SURTOUT pas le découper comme un formulaire
            # (des valeurs personnelles se retrouveraient dans le catalogue).
            return ["(JSON tronqué)"]
        if "=" not in raw or "<" in raw:
            return []
        return sorted({k for k, _ in parse_qsl(raw, keep_blank_values=True)})[:15]
    if isinstance(data, dict):
        # Les clés peuvent être des identifiants (ex. dict indexé par productId) : on les généralise.
        return sorted({"{uuid}" if _UUID_RE.fullmatch(k) else k for k in data.keys()})[:15]
    if isinstance(data, list):
        return ["[liste]"]
    return []


def load(files: list[Path]) -> list[dict]:
    records = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            records.extend(json.loads(line) for line in fh if line.strip())
    return records


def summarize(records: list[dict]) -> list[dict]:
    groups: dict[tuple, dict] = defaultdict(
        lambda: {"count": 0, "statuses": set(), "types": set(), "params": set(), "req_keys": set(), "resp_keys": set()}
    )
    for r in records:
        parts = urlsplit(r["url"])
        key = (r["method"], parts.hostname, template_path(parts.path))
        g = groups[key]
        g["count"] += 1
        g["statuses"].add(r["status"])
        g["types"].add((r.get("response_headers") or {}).get("content-type", "").split(";")[0] or "?")
        g["params"].update(k for k, _ in parse_qsl(parts.query, keep_blank_values=True))
        g["req_keys"].update(_keys(r.get("post_data")))
        g["resp_keys"].update(_keys(r.get("body")) if "json" in " ".join(g["types"]) else [])
    out = []
    for (method, host, path), g in sorted(groups.items(), key=lambda kv: (kv[0][1] or "", kv[0][2], kv[0][0])):
        out.append({"method": method, "host": host, "path": path, **{k: (sorted(v) if isinstance(v, set) else v) for k, v in g.items()}})
    return out


def to_markdown(stats: list[dict]) -> str:
    lines = [
        "| Méthode | Hôte | Route | Appels | Statuts | Type | Paramètres | Corps (clés) | Réponse (clés) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in stats:
        lines.append(
            "| {method} | {host} | `{path}` | {count} | {st} | {ty} | {pa} | {rq} | {rs} |".format(
                method=s["method"],
                host=s["host"],
                path=s["path"],
                count=s["count"],
                st=", ".join(map(str, s["statuses"])),
                ty=", ".join(s["types"]),
                pa=", ".join(s["params"][:10]),
                rq=", ".join(s["req_keys"][:10]),
                rs=", ".join(s["resp_keys"][:10]),
            )
        )
    return "\n".join(lines) + "\n"
