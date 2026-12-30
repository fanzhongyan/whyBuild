"""North star MVP: add something -> the system proposes where it goes -> explore the effects -> approve.

Run:  uvicorn app:app --port 8100      (from src/northstar, with .env at the top of the repository filled in)
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel

import analysis
import effects
import folders
import brief
import links
import model3d
import ordered
import relink
import pipeline
import projects
import qa
import seed
from project_setup import ProjectSetup
from store import EDGE_TYPES, IMPORTANCE, NODE_TYPES, Store, new_id, now

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("NORTHSTAR_DATA", HERE / "data"))
UPLOADS, PACKAGES = DATA / "uploads", DATA / "packages"
for d in (UPLOADS, PACKAGES):
    d.mkdir(parents=True, exist_ok=True)

store = Store(os.environ.get("DATABASE_URL", "postgresql://whybuild:whybuild@localhost:5433/whybuild"), seed.PROJECT)
app = FastAPI(title="North star intake")
setup: ProjectSetup = None  # type: ignore  (created at startup, once notify works)
_subscribers: list[asyncio.Queue] = []
_loop: asyncio.AbstractEventLoop | None = None
_seed_warning: str | None = None


def notify(msg: dict) -> None:
    """Thread-safe push to every open browser (server-sent events)."""
    if _loop is None:
        return
    for q in list(_subscribers):
        _loop.call_soon_threadsafe(q.put_nowait, msg)


@app.on_event("startup")
async def _startup() -> None:
    global _loop, _seed_warning, setup
    _loop = asyncio.get_running_loop()
    setup = ProjectSetup(store, DATA, notify)
    if store.empty() and setup.fresh:                      # first start: set the project up from its template
        await asyncio.to_thread(setup.start_project, os.environ.get("NORTHSTAR_TEMPLATE", "empty"))
    _seed_warning = setup.warning
    await asyncio.to_thread(store.sweep)
    await asyncio.to_thread(analysis.load_active, store)   # approved rules from earlier analysis runs
    threading.Thread(target=pipeline.warm_up, args=(DATA / "warmup",), daemon=True).start()
    threading.Thread(target=pipeline.index_missing, args=(store, PACKAGES, notify), daemon=True).start()
    for it in store.items():  # anything interrupted by a restart
        if it["status"] in ("processing", "refining"):
            it.update(status="failed", error="interrupted by a restart; add it again")
            store.put_item(it)


_RANK = {"blocked": 3, "at_risk": 3, "reopened": 2, "open": 1}


def parts_rollup(nodes: list[dict], edges: list[dict]) -> list[dict]:
    """Each building part with the state of everything linked to it. A part has no status of its own: it is red
    when something about it is blocked or at risk, amber when a decision about it is re-opened or there is an
    open finding or blocker about it. This is what lets a picture of the building light up from the graph."""
    by_id = {n["id"]: n for n in nodes}
    out = []
    for p in nodes:
        if "building-part" not in (p.get("tags") or []):
            continue
        linked, seen = [], set()
        for e in edges:
            other = e["src"] if e["dst"] == p["id"] else e["dst"] if e["src"] == p["id"] else None
            n = by_id.get(other) if other else None
            if not n or n["id"] in seen or e["type"] == "part_of":
                continue
            seen.add(n["id"])
            status = n["status"]
            open_finding = n["type"] in ("discovery", "blocker") and n.get("state") in ("new", "open", "waiting")
            rank = _RANK.get(status, 0) or (1 if open_finding else 0)
            linked.append({"id": n["id"], "title": n["title"], "type": n["type"], "status": status, "link": e["type"],
                           "reason": e.get("reason") or "", "rank": rank})
        own = _RANK.get(p["status"], 0)
        worst = max([own] + [l["rank"] for l in linked])
        linked.sort(key=lambda l: (-l["rank"], l["title"]))
        out.append({"id": p["id"], "ref": p.get("ref"), "part": (p.get("data") or {}).get("part"), "title": p["title"],
                    "summary": p["summary"], "level": "red" if worst >= 3 else "amber" if worst >= 1 else "none",
                    "open": sum(1 for l in linked if l["rank"]), "linked": linked})
    return out


@app.get("/api/parts")
def parts() -> dict:
    """Building parts, each with a level (red / amber / none) rolled up from the nodes linked to it."""
    return {"parts": parts_rollup(store.nodes(), store.edges())}


def _public_item(it: dict) -> dict:
    it = dict(it)
    if it.get("proposal"):
        it["proposal"] = {k: v for k, v in it["proposal"].items() if k != "vector"}
        if it.get("node_id"):
            it["proposal"]["node_id"] = it["node_id"]
    if it.get("source"):
        it["source"] = {k: v for k, v in it["source"].items() if k != "path"}
    return it


@app.get("/api/state")
def state() -> dict:
    nodes, edges = store.nodes(), store.edges()
    return {"project": seed.PROJECT, "people": seed.PEOPLE, "node_types": NODE_TYPES, "edge_types": EDGE_TYPES,
            "nodes": nodes, "edges": edges, "parts": parts_rollup(nodes, edges), "items": [_public_item(i) for i in store.items()],
            "events": store.events(), "setup": setup.status(),
            "config": {**pipeline.available(), "seed_warning": _seed_warning, "folders": folders.available(), "folder_max": folders.max_files()},
            "rules": store.rules(), "model": model3d.info(DATA),
            "analysis": {"model": analysis.model(), "running": _analysis_running.is_set()},
            "linking": _relinking.is_set()}


# ---------------------------------------------------------------- analysis loop: only when a person asks
_analysis_running = threading.Event()


class RuleAction(BaseModel):
    by: str = "someone"
    reason: str = ""


@app.get("/api/rules")
def rules_list() -> dict:
    return {"rules": store.rules(), "model": analysis.model(), "running": _analysis_running.is_set()}


@app.post("/api/rules/suggest")
async def rules_suggest(a: RuleAction) -> dict:
    """Run the analysis loop once over this project's graph and history. Proposes rules; changes nothing else."""
    if _analysis_running.is_set():
        raise HTTPException(409, "An analysis run is already in progress")
    _analysis_running.set()
    notify({"type": "analysis", "status": "running", "by": a.by})
    try:
        out = await asyncio.to_thread(analysis.suggest, store, a.by)
    except Exception as e:
        notify({"type": "analysis", "status": "failed"})
        raise HTTPException(502, f"Analysis failed: {e}")
    finally:
        _analysis_running.clear()
    notify({"type": "graph", "seq": out["revision"]})
    return out


def _rule_status(rule_id: str, status: str, a: RuleAction) -> dict:
    try:
        seq = store.set_rule_status(rule_id, status, a.by, a.reason)
    except KeyError:
        raise HTTPException(404, "No such rule")
    active = analysis.load_active(store)
    notify({"type": "graph", "seq": seq})
    return {"revision": seq, "active_rules": active}


@app.post("/api/rules/{rule_id}/approve")
def rule_approve(rule_id: str, a: RuleAction) -> dict:
    """Make a proposed rule live: from now on it joins the effects checks for every approval."""
    return _rule_status(rule_id, "active", a)


@app.post("/api/rules/{rule_id}/dismiss")
def rule_dismiss(rule_id: str, a: RuleAction) -> dict:
    """Dismiss a proposal, or retire an active rule."""
    return _rule_status(rule_id, "retired", a)


@app.get("/api/events")
async def events() -> StreamingResponse:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.append(q)

    async def gen():
        try:
            yield "retry: 2000\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            if q in _subscribers:
                _subscribers.remove(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/intake")
async def intake(text: str = Form(""), author: str = Form("someone"), modified: str = Form(""),
                 files: list[UploadFile] = File(default=[])) -> dict:
    """A drop, a paste or a chat message. Each file becomes one item; text alone becomes one item;
    text sent with files is attached to them as the user's note."""
    text = text.strip()
    created = []
    real = [f for f in files if f.filename]
    if not real and not text:
        raise HTTPException(400, "Nothing to add: send text, files, or both")
    dates = [ordered.to_ts(x) for x in modified.split(",")] if modified else []     # each file's own date, from the page
    for n, f in enumerate(real):
        item_id = new_id("it")
        dest = UPLOADS / f"{item_id}_{Path(f.filename).name}"
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)
        it = {"id": item_id, "status": "processing", "label": f.filename, "author": author,
              "source": {"kind": "file", "filename": f.filename, "path": str(dest), "note": text,
                         "created_ts": dates[n] if n < len(dates) else None}, "created_at": now()}
        store.put_item(it)
        created.append(item_id)
    if not real:
        created.append(_new_text_item(text, author))
    for item_id in created:
        if real and ordered.enabled():
            notify({"type": "item", "id": item_id, "status": "processing"})
            lane.add(item_id)          # files that arrive together are added one at a time, oldest first (ordered.py)
        else:
            _start_processing(item_id)
    return {"items": created}


def _new_text_item(text: str, author: str) -> str:
    item_id = new_id("it")
    store.put_item({"id": item_id, "status": "processing", "label": text.splitlines()[0][:70], "author": author,
                    "source": {"kind": "text", "text": text}, "created_at": now()})
    return item_id


_reading = threading.BoundedSemaphore(int(os.environ.get("INTAKE_PARALLEL", "4")))   # a folder can bring dozens of files


def _start_processing(item_id: str) -> None:
    notify({"type": "item", "id": item_id, "status": "processing"})

    def run() -> None:
        with _reading:
            pipeline.process(item_id, store, PACKAGES, notify)
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------- a whole folder (Minh's linked folders, into this intake)
def _add_file_from_path(path: Path, filename: str, note: str, author: str, extra: dict) -> str:
    item_id = new_id("it")
    dest = UPLOADS / f"{item_id}_{Path(filename).name}"
    shutil.copyfile(path, dest)
    store.put_item({"id": item_id, "status": "processing", "label": filename, "author": author,
                    "source": {"kind": "file", "filename": filename, "path": str(dest), "note": note, **extra,
                               "created_ts": ordered.to_ts(extra.get("modified_at"))},
                    "created_at": now()})
    if ordered.enabled():
        notify({"type": "item", "id": item_id, "status": "processing"})
        lane.add(item_id, from_folder=True)
    else:
        _start_processing(item_id)
    return item_id


@app.post("/api/intake/folder")
async def intake_folder(source: str = Form(...), author: str = Form("someone"), text: str = Form("")) -> dict:
    """A Google Drive folder link, or the path of a folder on this machine: every file inside becomes its own item."""
    try:
        return folders.start(source, author, text, _add_file_from_path).public()
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/intake/folder/{job_id}")
async def intake_folder_status(job_id: str) -> dict:
    job = folders.JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "No such folder")
    return job.public()


@app.post("/api/intake/folder/{job_id}/stop")
async def intake_folder_stop(job_id: str) -> dict:
    job = folders.stop(job_id)
    if not job:
        raise HTTPException(404, "No such folder")
    return job.public()


class Link(BaseModel):
    target: str
    type: str
    reason: str = ""
    confidence: float = 1.0
    origin: str = "user"


class Placement(BaseModel):
    type: str
    title: str | None = None
    links: list[Link] = []
    by: str = "someone"
    reason: str = ""


def _ready_item(item_id: str) -> dict:
    it = store.item(item_id)
    if not it:
        raise HTTPException(404, "No such item")
    if it["status"] not in ("ready", "refining"):
        raise HTTPException(409, f"Item is {it['status']}, not open for review")
    return it


def _checked(p: Placement) -> list[dict]:
    if p.type not in NODE_TYPES:
        raise HTTPException(400, f"type must be one of {NODE_TYPES}")
    ids = {n["id"] for n in store.nodes()}
    links = [l.model_dump() for l in p.links]
    for l in links:
        if l["target"] not in ids or l["type"] not in EDGE_TYPES:
            raise HTTPException(400, f"bad link: {l}")
    return links


@app.post("/api/items/{item_id}/preview")
def preview(item_id: str, p: Placement) -> dict:
    """Dry run of the effects for an edited placement. Saves nothing."""
    it = _ready_item(item_id)
    return effects.compute(p.type, p.title or it["proposal"]["title"], _checked(p), store.nodes(), store.edges(), store.caused())


def _approve(it: dict, type_: str, title: str, links: list[dict], by: str, reason: str, quiet: bool = False) -> dict:
    """Turn a reviewed proposal into a node, edges, an approval, an event and attention flags."""
    prop, src, item_id = it["proposal"], it["source"], it["id"]
    fx = effects.compute(type_, title, links, store.nodes(), store.edges(), store.caused())
    edited = type_ != prop["type"] or {(l["target"], l["type"]) for l in links} != {(l["target"], l["type"]) for l in prop["links"]}
    node = {"type": type_, "title": title, "summary": prop["summary"], "owner": it.get("author"), "tags": prop["tags"],
            "importance": IMPORTANCE.get(prop["importance"]), "text": src.get("text") or src.get("note") or prop["summary"],
            "metadata": {"package_id": prop.get("package_id"), "kind": prop.get("kind")},
            "data": {"item_id": item_id, "package_id": prop.get("package_id"), "source": src.get("filename") or "message",
                     "added_by": it.get("author")}}
    node_id, seq = store.approve_placement(it, node, links, fx, by, reason, edited)
    threading.Thread(target=pipeline.index_node, args=(store, node_id, PACKAGES, None if quiet else notify), daemon=True).start()
    if not quiet:
        notify({"type": "graph", "seq": seq, "node_id": node_id})
    return {"node_id": node_id, "effects": fx, "revision": seq}


class AnswerIn(BaseModel):
    answer: str
    by: str = "someone"


@app.post("/api/items/{item_id}/answer")
def answer_item(item_id: str, a: AnswerIn) -> dict:
    """Answer the question Jev asked about a proposal. The answer is kept with the item, and the item is read
    again with it, so the type, links and effects can change. Nothing is added to the graph by this."""
    it = _ready_item(item_id)
    if it["status"] != "ready":
        raise HTTPException(409, "Still being read; answer when it's ready")
    text = a.answer.strip()
    if not text:
        raise HTTPException(400, "Type an answer")
    store.add_answer(item_id, {"q": (it.get("proposal") or {}).get("missing_details") or "", "a": text[:1500], "by": a.by, "at": now()})
    _start_processing(item_id)
    return {"rereading": True}


# One lane for incoming files: a single file waits for review; a batch is added in order of creation (ordered.py).
lane = ordered.Lane(store, lambda item_id: pipeline.process(item_id, store, PACKAGES, notify), _approve, _start_processing, notify)
_relinking = threading.Event()
_link_seen: dict[str, int] = {}          # node id -> how many earlier nodes it was last compared with
_link_timer: threading.Timer | None = None


def _find_connections(by: str = "Jev") -> bool:
    """Link the loose nodes, oldest first, in the background. False when a pass is already running."""
    if _relinking.is_set():
        return False

    def work() -> None:
        try:
            notify({"type": "linking"})
            out = relink.run(store, by or "Jev", notify, seen=_link_seen)
            notify({"type": "relinked", "links": out["links"], "looked_at": out["looked_at"]})
        except Exception:
            notify({"type": "relinked", "links": 0, "looked_at": 0, "failed": True})
            raise
        finally:
            _relinking.clear()
    _relinking.set()
    threading.Thread(target=work, daemon=True).start()
    return True


def _find_connections_soon(by: str = "Jev", delay: float = 3.0) -> None:
    """After something is approved without any links (its proposal was written before the rest of the graph
    existed): wait for a pause in the approvals, then look for its connections once."""
    global _link_timer
    if _link_timer:
        _link_timer.cancel()

    def go() -> None:
        if not _find_connections(by):
            _find_connections_soon(by, 5.0)             # a pass is running; go again after it
    _link_timer = threading.Timer(delay, go)
    _link_timer.daemon = True
    _link_timer.start()


class RelinkIn(BaseModel):
    by: str = "Jev"


@app.post("/api/relink")
def relink_now(d: RelinkIn) -> dict:
    """Link the nodes already in the project, oldest first, with Jev at each step (relink.py). Runs in the
    background; the graph updates as links are added."""
    _link_seen.clear()                                  # asked for by hand: look at every loose node again
    if not _find_connections(d.by):
        raise HTTPException(409, "Already linking")
    return {"started": True, "nodes": len(store.nodes())}


@app.post("/api/items/{item_id}/approve")
def approve(item_id: str, p: Placement) -> dict:
    it = _ready_item(item_id)
    if it["status"] != "ready":
        raise HTTPException(409, "Still being read; approve when it's ready")
    title, links = p.title or it["proposal"]["title"], _checked(p)
    out = _approve(it, p.type, title, links, p.by, p.reason)
    if not links and len(store.nodes()) > 1:  # went in loose: find its connections against the graph as it is now
        _find_connections_soon()
    return out


@app.post("/api/project/new")
async def project_new(template: str = "empty") -> dict:
    """Wipe the project and start it again. template = empty, or example (the nodes in seed.py)."""
    global _seed_warning
    try:
        out = await asyncio.to_thread(setup.start_project, template)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _seed_warning = setup.warning
    return out


class Dismiss(BaseModel):
    by: str = "someone"
    reason: str = ""


@app.post("/api/items/{item_id}/dismiss")
def dismiss(item_id: str, d: Dismiss) -> dict:
    it = _ready_item(item_id)
    seq = store.dismiss(it, d.by, d.reason)
    notify({"type": "graph", "seq": seq})
    return {"revision": seq}


class Question(BaseModel):
    question: str


@app.post("/api/ask")
def ask(q: Question) -> dict:
    """Answer from the graph only, returning the passages and nodes the answer rests on."""
    text = q.question.strip()
    if not text:
        raise HTTPException(400, "Ask a question")
    try:
        return qa.ask(text[:1000], store)
    except Exception as e:
        raise HTTPException(502, f"Could not answer: {str(e)[:200]}")


def _csv(v: str) -> list[str]:
    return [x.strip() for x in v.split(",") if x.strip()]


@app.get("/api/search")
def search(q: str = "", type: str = "", owner: str = "", since: str = "", k: int = 10, passages: int = 3) -> dict:
    """Find nodes without calling a model. Combines meaning (embeddings) and keywords, with optional filters:
    type=decision,blocker  owner=Mary  since=2026-11-14. With no q it lists matching nodes, newest first."""
    t0 = now()
    k, passages = max(1, min(k, 50)), max(0, min(passages, 10))
    types = _csv(type)
    bad = [t for t in types if t not in NODE_TYPES]
    if bad:
        raise HTTPException(400, f"unknown type {bad}; use {NODE_TYPES}")
    nodes = {n["id"]: n for n in store.nodes()}
    brief = lambda n: {x: n[x] for x in ("id", "title", "type", "status", "state", "owner", "summary", "tags")}
    try:
        if not q.strip():
            ids = store.list_nodes(types, owner or None, since or None, k)
            return {"query": "", "mode": "list", "seconds": round(now() - t0, 3),
                    "results": [{"node": brief(nodes[i]), "score": None, "matched": [], "passages": []} for i in ids if i in nodes]}
        mode, vec, model = "hybrid", None, None
        try:
            vec, model = pipeline.embeddings.embed(q[:1000], kind="query")[0], pipeline.embeddings.model_id()
        except Exception:
            mode = "keyword"                                   # embedding server unreachable: keywords still work
        hits = store.search_hybrid(q[:1000], vec, model, k * 6, types, owner or None, since or None)
    except Exception as e:
        raise HTTPException(400, f"search failed: {str(e)[:160]}")
    grouped: dict[str, dict] = {}
    for h in hits:
        n = nodes.get(h["node_id"])
        if not n:
            continue
        g = grouped.setdefault(n["id"], {"node": brief(n), "score": 0.0, "matched": set(), "passages": []})
        g["score"] = max(g["score"], h["score"]) + (0.002 if g["passages"] else 0)      # more hits in one node nudges it up
        g["matched"].update(h["matched"])
        if len(g["passages"]) < passages:
            g["passages"].append({"kind": "summary" if h["role"] == "card" else "passage", "locator": h["pointer"] or {},
                                  "text": h["text"][:600], "snippet": h.get("snippet"), "matched": h["matched"],
                                  "similarity": round(h["sim"], 3) if h["sim"] is not None else None})
    results = sorted(grouped.values(), key=lambda g: g["score"], reverse=True)[:k]
    for g in results:
        g["matched"], g["score"] = sorted(g["matched"]), round(g["score"], 4)
    return {"query": q, "mode": mode, "results": results, "seconds": round(now() - t0, 3)}


@app.get("/api/nodes/{node_id}")
def node_detail(node_id: str, limit: int = 50, offset: int = 0) -> dict:
    """Everything about one node: text, source, its passages (paged), links both ways, open flags, what it has
    flagged on other nodes, and its history."""
    d = store.node_detail(node_id, max(1, min(limit, 200)), max(0, offset)) if node_id.isdigit() else None
    if not d:
        raise HTTPException(404, "No such node")
    return d


@app.get("/api/nodes/{node_id}/neighbours")
def neighbours(node_id: str, direction: str = "any", depth: int = 2) -> dict:
    """Walk outward from a node. direction=affects (what is hit if this changes), rests_on (what this depends on),
    or any. depth 1-6."""
    if direction not in ("affects", "rests_on", "any"):
        raise HTTPException(400, "direction must be affects, rests_on or any")
    if not node_id.isdigit() or not store.node(node_id):
        raise HTTPException(404, "No such node")
    depth = max(1, min(depth, 6))
    return {"node_id": node_id, "direction": direction, "depth": depth, "nodes": store.neighbours(node_id, direction, depth)}


class NewProject(BaseModel):
    name: str
    by: str = "someone"


@app.post("/api/projects")
async def project_add(n: NewProject) -> dict:
    """A person adds a project from the project menu: an empty project with its own port and database, started
    straight away. Returns its port, which the page then opens."""
    try:
        p = await asyncio.to_thread(projects.create, n.name, seed.PEOPLE)
        out = await asyncio.to_thread(projects.start, p["id"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    store.log(n.by, "project.added", f"{n.by} added a new project: {p['name']}", "", {"project": p["id"], "port": p["port"]})
    return out


@app.post("/api/projects/{project_id}/start")
async def project_start(project_id: str) -> dict:
    """Start a listed project that is not running (for example after this machine restarted)."""
    try:
        return await asyncio.to_thread(projects.start, project_id)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))


class DeleteProject(BaseModel):
    by: str = "someone"


@app.post("/api/projects/{project_id}/delete")
async def project_delete(project_id: str, d: DeleteProject) -> dict:
    """A person deletes a project that was added from the page: its copy of the app is stopped and its database
    and files are removed for good. The page asks for confirmation first. Built-in projects are refused."""
    try:
        out = await asyncio.to_thread(projects.delete, project_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if project_id != seed.PROJECT["id"]:              # a project deleting itself has no history left to write to
        store.log(d.by, "project.deleted", f"{d.by} deleted the project: {out['name']}", "", {"project": project_id})
    return out


@app.get("/api/projects")
def project_list() -> dict:
    """The example projects (projects.json): which one this app is, and which others are running on their ports."""
    return {"current": seed.PROJECT["id"], "projects": projects.listing(seed.PROJECT["id"])}


# ---------------------------------------------------------------- the 3D model (model3d.py)
@app.post("/api/model")
async def model_upload(file: UploadFile = File(...), by: str = Form("someone")) -> dict:
    """Upload the project's 3D model (.glb exported from Rhino). It replaces the previous model."""
    try:
        meta = await asyncio.to_thread(model3d.save, DATA, file.filename or "", file.file, by)
    except ValueError as e:
        raise HTTPException(400, str(e))
    store.log(by, "model.uploaded", f"3D model uploaded: {meta['name']}", payload={"bytes": meta["bytes"]})
    notify({"type": "model", "uploaded_at": meta["uploaded_at"]})
    return meta


@app.get("/api/model")
def model_file():
    if not model3d.info(DATA):
        raise HTTPException(404, "No 3D model has been uploaded yet")
    return FileResponse(model3d.folder(DATA) / "model.glb", media_type="model/gltf-binary", headers={"Cache-Control": "no-cache"})


class ModelParts(BaseModel):
    names: list[str] = []
    by: str = "someone"


def _embed_cards(texts: list[str]):
    return pipeline.embeddings.embed(texts, kind="document"), pipeline.embeddings.model_id()


@app.post("/api/model/components")
async def model_components(m: ModelParts) -> dict:
    """The viewer found these named groups in the model: give each one a building-part node if it has none."""
    created = await asyncio.to_thread(model3d.register, store, m.names[:2000], m.by, _embed_cards)
    if created:
        notify({"type": "graph", "reset": False})
    return {"created": created}


@app.get("/api/brief")
def design_brief() -> dict:
    """Draft design brief in Markdown, written from the live record (no model call). For the Client tab."""
    return brief.build(store, parts_rollup(store.nodes(), store.edges()))


class EdgeIn(BaseModel):
    source: str                      # "from" node id
    target: str                      # "to" node id
    type: str = "about"
    reason: str = ""
    confidence: float = 1.0
    origin: str = "user"             # "jev" when a suggestion is accepted unchanged
    by: str = "someone"


def _edge_nodes(e: EdgeIn, need_type: bool = True) -> tuple[dict, dict]:
    if need_type and e.type not in EDGE_TYPES:
        raise HTTPException(400, f"type must be one of {EDGE_TYPES}")
    if e.source == e.target:
        raise HTTPException(400, "Pick two different nodes")
    src, dst = (store.node(e.source) if e.source.isdigit() else None), (store.node(e.target) if e.target.isdigit() else None)
    if not src or not dst:
        raise HTTPException(404, "No such node")
    return src, dst


@app.post("/api/edges/suggest")
def edge_suggest(e: EdgeIn) -> dict:
    """The user dragged a line between two nodes: how might they be connected, and what would each link change?
    Saves nothing."""
    src, dst = _edge_nodes(e, need_type=False)
    return links.suggest(src["id"], dst["id"], store)


@app.post("/api/edges/preview")
def edge_preview(e: EdgeIn) -> dict:
    """Dry run of one specific link between two existing nodes. Saves nothing."""
    src, dst = _edge_nodes(e)
    return links.edge_effects(src, dst, e.type, store)


@app.post("/api/edges")
def edge_add(e: EdgeIn) -> dict:
    """Add a link between two existing nodes, apply its effects and record it in the history."""
    src, dst = _edge_nodes(e)
    fx = links.edge_effects(src, dst, e.type, store)
    try:
        seq = store.add_edge(src, dst, e.type, e.reason.strip()[:300], e.confidence, "jev" if e.origin == "jev" else "user", e.by, fx,
                             {"suggested_by": "jev" if e.origin == "jev" else None, "source": "drawn on the graph", "added_by": e.by})
    except ValueError as err:
        raise HTTPException(409, str(err))
    notify({"type": "graph", "seq": seq, "node_id": src["id"]})
    return {"revision": seq, "effects": fx}


@app.post("/api/nodes/{node_id}/resolve")
def resolve(node_id: str, d: Dismiss) -> dict:
    """Mark a blocker, discovery or constraint as resolved by hand. Clears the flags it raised."""
    n = store.node(node_id)
    if not n:
        raise HTTPException(404, "No such node")
    if n["type"] not in ("blocker", "discovery", "constraint"):
        raise HTTPException(400, "Only blockers, discoveries and constraints can be marked resolved")
    seq = store.resolve_node(node_id, d.by, d.reason)
    notify({"type": "graph", "seq": seq})
    return {"revision": seq}


@app.get("/api/items/{item_id}/image")
def item_image(item_id: str):
    it = store.item(item_id)
    src = (it or {}).get("source") or {}
    p = Path(src.get("path", ""))
    if it and p.is_file() and p.suffix.lower() in pipeline.IMAGE_EXT and UPLOADS in p.parents:
        return FileResponse(p)
    raise HTTPException(404, "No image for this item")


@app.post("/api/reset")
async def reset() -> dict:
    """Wipe the graph and history and start the project again from the template it was last started from."""
    global _seed_warning
    await asyncio.to_thread(setup.start_project, setup.template)
    _seed_warning = setup.warning
    return {"ok": True, "warning": _seed_warning}

# ---------------------------------------------------------------- other projects through this address
# Each project is its own copy of the app on its own port. Through one shared link (a tunnel to this port) only
# this copy is reachable, so /p/<project id>/... passes the request on to that project's copy on this machine.
_HOP = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-authorization", "proxy-authenticate", "te", "trailer"}
_pass: httpx.AsyncClient | None = None


@app.api_route("/p/{project_id}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def pass_to_project(project_id: str, path: str, request: Request):
    global _pass
    p = projects.entry(project_id)
    if not p:
        raise HTTPException(404, f"No project “{project_id}”")
    if _pass is None:
        _pass = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0), follow_redirects=False)
    url = f"http://127.0.0.1:{p['port']}/{path}" + (f"?{request.url.query}" if request.url.query else "")
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in _HOP]
    body = request.stream() if request.method in ("POST", "PUT", "PATCH") else None
    try:
        r = await _pass.send(_pass.build_request(request.method, url, headers=headers, content=body), stream=True)
    except httpx.ConnectError:
        raise HTTPException(503, f"“{p['name']}” is not running. Pick it in the project menu to start it.")
    out = {k: v for k, v in r.headers.items() if k.lower() not in _HOP and k.lower() != "content-length"}
    loc = out.get("location", "").replace(f"http://127.0.0.1:{p['port']}", "", 1)
    if r.status_code in (301, 302, 307, 308) and loc.startswith("/"):
        out["location"] = f"/p/{project_id}" + loc                        # e.g. /app -> /app/
    return StreamingResponse(r.aiter_raw(), status_code=r.status_code, headers=out, background=BackgroundTask(r.aclose))


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("app/")


@app.middleware("http")
async def _fresh_page(request: Request, call_next):
    """The page's files change whenever the code changes: make browsers check for a new copy every time."""
    response = await call_next(request)
    if request.url.path.startswith("/app"):
        response.headers["Cache-Control"] = "no-cache"
    return response


WEB = HERE.parent / "web"                   # the page (src/web): plain HTML, CSS and JavaScript, no build step
app.mount("/app", StaticFiles(directory=WEB, html=True), name="web")
