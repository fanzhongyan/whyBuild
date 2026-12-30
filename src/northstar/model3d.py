"""The project's 3D model (a .glb exported from Rhino) and its parts.

    POST /api/model              upload the model; it replaces the previous one
    GET  /api/model              the model file, for the 3D viewer
    POST /api/model/components   the viewer sends the names of the groups it found in the model

Each named group in the model becomes an `entity` node tagged "building-part" (the same tag the parts roll-up in
app.py uses), with the group name as an alias. So a note that mentions "Level 3" is matched to that part by name, and
the part shows what is open on everything linked to it. Groups are found by object name in the viewer: objects that
share a name are one group. Nothing is deleted when a group disappears from a newer model; the node stays in the record.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from store import Store

MAX_BYTES = 300 * 1024 * 1024
TAGS = ["building-part", "model"]


def folder(data: Path) -> Path:
    d = data / "model"
    d.mkdir(parents=True, exist_ok=True)
    return d


def info(data: Path) -> dict | None:
    meta = folder(data) / "model.json"
    if not (folder(data) / "model.glb").is_file():
        return None
    try:
        return json.loads(meta.read_text())
    except Exception:
        return {"name": "model.glb", "uploaded_at": None, "bytes": (folder(data) / "model.glb").stat().st_size}


def save(data: Path, filename: str, src, by: str) -> dict:
    if not filename.lower().endswith(".glb"):
        raise ValueError("Export the model from Rhino as .glb (File > Export > glTF Binary).")
    out, n = folder(data) / "model.uploading", 0
    with out.open("wb") as f:
        while chunk := src.read(1024 * 1024):
            n += len(chunk)
            if n > MAX_BYTES:
                f.close()
                out.unlink(missing_ok=True)
                raise ValueError("The model is larger than 300 MB. Simplify it or export fewer layers.")
            f.write(chunk)
    with out.open("rb") as f:
        if f.read(4) != b"glTF":
            out.unlink(missing_ok=True)
            raise ValueError("That file is not a glTF binary (.glb).")
    out.replace(folder(data) / "model.glb")
    meta = {"name": Path(filename).name, "bytes": n, "uploaded_at": time.time(), "by": by}
    (folder(data) / "model.json").write_text(json.dumps(meta))
    return meta


def pretty(name: str) -> str:
    """'L03_Slab' -> 'L03 Slab'; 'Building::Level 3' -> 'Building / Level 3'."""
    s = name.replace("::", " / ")
    s = re.sub(r"[_]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()[:90] or name[:90]


def aliases(name: str) -> list[str]:
    low = pretty(name).lower()
    out = {low, name.lower(), low.split(" / ")[-1]}
    return sorted(a for a in out if len(a) > 2)


def register(store: Store, names: list[str], by: str, embed=None) -> list[dict]:
    """Make sure every group name has its building-part node. Returns the nodes created."""
    have = {(n.get("data") or {}).get("part") for n in store.nodes() if "building-part" in (n.get("tags") or [])}
    todo = []
    for name in dict.fromkeys(x.strip() for x in names if isinstance(x, str) and x.strip()):
        if name[:200] not in have:
            todo.append(name[:200])
    if not todo:
        return []
    nodes = [dict(type="entity", title=pretty(nm), owner=None, tags=TAGS,
                  summary=f"Part of the 3D model: the “{pretty(nm)}” group.",
                  data={"part": nm, "aliases": aliases(nm), "source": "3D model"}) for nm in todo]
    vecs, model = [None] * len(nodes), None
    if embed:
        try:
            vecs, model = embed([f"{n['title']}. {n['summary']} Tags: {', '.join(TAGS)}" for n in nodes])
        except Exception:
            vecs, model = [None] * len(nodes), None
    created = []
    for n, v in zip(nodes, vecs):
        nid = store.put_node(n, vector=v, vector_model=model if v else None, created_by=by or "system")
        created.append({"id": nid, "title": n["title"], "part": n["data"]["part"]})
    store.log(by or "system", "model.parts", f"{len(created)} part{'s' if len(created) != 1 else ''} of the 3D model added to the record",
              payload={"parts": [c["title"] for c in created][:50]})
    return created
