"""Starting a project: wipe the graph and its history, then load a template.

    empty     no nodes
    example   the nodes and links in seed.py (only offered when seed.py has some)

POST /api/project/new?template=... and POST /api/reset use this. The template a project was last started
from is remembered in the data folder, so a reset starts it again the same way.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pipeline
import seed
from store import Store


def templates() -> dict[str, str]:
    out = {"empty": "Empty project"}
    if seed.NODES:
        out["example"] = f"Example: the {len(seed.NODES)} nodes in seed.py"
    return out


class ProjectSetup:
    def __init__(self, store: Store, data: Path, notify):
        self.store, self.notify = store, notify
        self.state_file = data / "project_state.json"
        self.lock = threading.Lock()
        try:
            st = json.loads(self.state_file.read_text())
        except Exception:
            st = None
        self.fresh = st is None                      # first run with this data folder: the caller sets the project up
        self.template: str = (st or {}).get("template", "empty")
        self.warning: str | None = None

    def start_project(self, template: str) -> dict:
        """Wipe the project and start it again from a template."""
        if template not in templates():
            raise ValueError(f"template must be one of {list(templates())}")
        with self.lock:
            self.store.reset()
            self.warning, self.template = None, template
            if template == "example":
                self.warning = pipeline.seed_graph(self.store)
            else:
                self.store.log("system", "project.created", f"Project “{seed.PROJECT['name']}” created")
            self.state_file.write_text(json.dumps({"template": template}))
            self.notify({"type": "graph", "reset": True})
            return self.status()

    def status(self) -> dict:
        return {"template": self.template, "templates": [{"id": k, "label": v} for k, v in templates().items()],
                "warning": self.warning}
