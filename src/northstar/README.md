# The server: add something, see where it goes, approve it

1. **Add:** drop files, paste, or type a note ("the level 3 slab depth needs checking with structures").
2. **Propose:** `pipeline.py` reads it (via `src/converter`), finds similar nodes (embeddings + name matches) and asks
   the language model ("Jev") for a node type, a summary and links to existing nodes.
3. **Explore:** the page shows the proposal as a ghost node; `effects.py` works out what it would change.
4. **Approve, edit or dismiss:** approving adds the node and its links, applies the effects and records a revision.

## Files

| File | What it does |
|---|---|
| `app.py` | Every API address and the page at `/app/` |
| `pipeline.py` | The intake pipeline: convert, find candidates, propose, dry-run effects. Writes nothing |
| `store.py` | All database reading and writing (Postgres + pgvector). Node and link types are defined here |
| `effects.py` | What a change ripples to: blocked, at risk, re-opened |
| `links.py`, `relink.py` | Connecting nodes by hand (with suggestions) and finding links for loose nodes |
| `qa.py` | "Ask the record": answers only from the graph, with cited sources |
| `analysis.py` | Suggests new effect rules when someone asks; a person approves them |
| `ordered.py` | Several files at once are added oldest first, each linking to the ones before it |
| `folders.py` | Reading a whole folder or a shared Google Drive folder |
| `model3d.py` | The project's 3D model (.glb upload) and its parts: each named group becomes a building-part node |
| `brief.py` | A draft design brief in Markdown, written from the record |
| `project_setup.py` | Starting a project from a template: `empty`, or `example` (the nodes in `seed.py`) |
| `seed.py` | Starting data for the project. Empty for now |
| `projects.py`, `projects.json` | Running more than one project, each with its own port and database |
| `db/*.sql` | The database tables, created on first start |

## Settings (in the repo-root `.env`)

- `OPENROUTER_API_KEY`: for the language model and hosted embeddings.
- `EMBEDDING_PROVIDER`: `openrouter` (hosted) or `local` (the server in `src/embedding-server`).
- `JEV_MODEL` (default `typesafe/jev-router`), `JEV_REASONING_EFFORT`: the language model for placing items.
- `ANALYSIS_MODEL`: the model for rule suggestions.
- `INTAKE_ORDERED`, `FOLDER_MAX_FILES` (default 40), `INTAKE_PARALLEL` (default 4), `GOOGLE_API_KEY`: file intake.
- `NORTHSTAR_TEMPLATE`: how a brand-new project starts (`empty` by default).

## Running without Docker (Mac or Linux)

```
docker compose -f src/northstar/docker-compose.yml up -d db
cd src/northstar
uv venv --python 3.12
uv pip install -r requirements.txt -r ../converter/requirements.txt
.venv/bin/uvicorn app:app --port 8100
```
