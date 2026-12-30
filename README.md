# whyBuild

A project system for architectural design. Everything about a project (briefs, drawings, emails, meeting notes,
decisions, constraints) becomes a node in a graph. When you add something, an AI proposes where it belongs and what
it would affect, and a person approves it. Every approved change is recorded with its source and reason.

Based on YBuild, built at the AEC Tech NYC Hackathon, November 2026.

## Run it (Windows, Docker)

Prerequisites: Docker Desktop (with virtualization turned on) and an OpenRouter API key.

1. Copy `.env.example` to `.env` and paste your key after `OPENROUTER_API_KEY=`. Never commit `.env`.
2. From this folder:
   ```
   docker compose -f src/northstar/docker-compose.yml up --build
   ```
3. Open http://localhost:8100/app/

Press Ctrl+C to stop. `docker compose -f src/northstar/docker-compose.yml down -v` wipes the database.

## The 3D viewer

1. In Rhino, name objects by group (Level 3 Slab, Core, Facade North, Roof). Objects with the same name are one part.
2. Select what to show, then File > Export Selected > glTF Binary (.glb).
3. In the 3D viewer tab, choose Upload model. Each group becomes a "building part" node in the record; notes that
   mention a part by name are linked to it, and it is coloured by what is open on it.

A sample building is included (`src/web/models/sample-building.glb`): "or try a sample building" on the empty viewer.

## How it is organised

```
src/
├── northstar/   the server (FastAPI): intake pipeline, graph store, effects, questions, rules, the 3D model
├── web/         the page (plain HTML, CSS and JavaScript, no build step), served at /app/; viewer.js is the 3D viewer
├── converter/   reads dropped files: PDF, Office, images, email, Rhino and more
├── api/         embeddings.py, turns text and images into vectors for "meaning" search
├── embedding-server/  optional local embedding server
└── tools/       one-off scripts (e.g. Rhino linework export)
```

The project starts empty. To load your own starting data, fill in `src/northstar/seed.py` and start the project
from the "example" template (`POST /api/project/new?template=example`).
See `src/northstar/README.md` for how the server works.
