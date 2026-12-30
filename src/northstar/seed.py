"""Starting data for a project. Empty on purpose: add your own case study here later.

    PROJECT   id and name shown in the page
    PEOPLE    who works on the project (names and roles fill the "who" menu)
    NODES     example nodes, loaded by the "example" template (see project_setup.py)
    EDGES     links between those nodes, by ref: (from_ref, to_ref, edge_type, reason)

A node looks like:
    dict(ref="site", type="entity", title="Site", owner="Project architect", tags=["site"],
         summary="One or two sentences about it.", data={"aliases": ["the site", "plot"]})
Node types are in store.NODE_TYPES and edge types in store.EDGE_TYPES.
Tag a node "building-part" to make it a part of the building: everything linked to it rolls up to it.
"""
from __future__ import annotations

PROJECT = {"id": "whybuild", "name": "whyBuild project"}
PEOPLE = [{"name": "Client", "role": "client"},
          {"name": "Project manager", "role": "project manager"},
          {"name": "Project architect", "role": "designer"},
          {"name": "Consultant", "role": "consultant"}]

NODES: list[dict] = []
EDGES: list[tuple[str, str, str, str]] = []


def card_text(n: dict) -> str:
    return f"{n['title']}. {n.get('summary', '')} Tags: {', '.join(n.get('tags', []))}"


# ---------------------------------------------------------------- other projects
# NORTHSTAR_PROJECT picks another project from projects.json. Its seed file replaces the tables above, so every
# place that reads seed.NODES, seed.PROJECT and so on gets the chosen project without knowing about it.
def _load_project() -> None:
    import importlib.util
    import os

    import projects
    pid = os.environ.get("NORTHSTAR_PROJECT", "").strip()
    if not pid or pid == PROJECT["id"]:
        return
    p = projects.entry(pid)
    if not p:
        raise SystemExit(f"NORTHSTAR_PROJECT={pid} is not in projects.json")
    path = projects.seed_path(p)
    if not path.is_file():
        raise SystemExit(f"Project '{pid}' needs its seed file, which is not on disk: {path}")
    spec = importlib.util.spec_from_file_location("project_seed", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    g = globals()
    for k in ("PROJECT", "PEOPLE", "NODES", "EDGES"):
        g[k] = getattr(m, k)


_load_project()
