# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

This is a uv-managed Python 3.12 project. There is no test suite or linter configured.

- Run the pipeline: `uv run python main.py` (interactive — prompts for a YouTube URL on stdin, then drops into an interactive Gemini chat loop after extraction)
- Install/sync deps from `pyproject.toml` + `uv.lock`: `uv sync`
- Add a dependency: `uv add <package>`

External binaries that must be on PATH: `uv` (also invoked as a subprocess from `extract_requirements`), `yt-dlp`. GCP Application Default Credentials must be configured for both Cloud Storage and Vertex AI in the hardcoded project/region.

## Architecture

Single-file pipeline in `main.py`. `process_youtube_project(url)` is the orchestrator; everything else is a helper. The flow has one non-obvious property: the Gemini chat object is kept alive after the initial extraction so the user can ask follow-ups against the *same* uploaded video without re-uploading or re-billing the video tokens.

Pipeline stages:

1. **Download** (`download_video`) — `yt-dlp` to `temp_video_<uuid8>.mp4`, capped at 720p mp4.
2. **Upload** (`upload_to_gcs`) — pushes to `gs://{BUCKET_NAME}/videos/<file>`. Bucket and `PROJECT_ID` / `LOCATION` are hardcoded constants at the top of `main.py`; change them there if you fork.
3. **Analyze** (`analyze_video_with_gemini`) — Vertex AI `gemini-2.5-pro` via `google.genai` with `vertexai=True`. The prompt is engineered to return a strict JSON schema (`project_type`, `summary`, `diagrams[]` with mermaid, `bill_of_materials[]`, `instructions[]`, `files[]` with filename+content). Temperature is 0.2 for factual extraction. Cost is computed inline using Gemini 2.5 Pro pricing ($1.25/M input, $10/M output) — update these literals if pricing changes. Returns `(text, chat)`; the `chat` is reused for follow-ups.
4. **Parse & scaffold** (inside `process_youtube_project`) — strips ```json``` fences defensively before `json.loads`, then writes `output/project_<uuid8>/` containing `README.md` (overview + BOM + instructions), `architecture.md` (mermaid diagrams), and each entry of `files[]` as a real file (nested dirs are created).
5. **Auto-dependency setup** (`extract_requirements`) — walks the new project dir, AST-parses every `.py`, collects top-level imports, filters via `sys.stdlib_module_names` plus a hardcoded stdlib fallback set, maps import names to pip names via `_PIP_NAME_MAP` (e.g. `cv2`→`opencv-python`, `PIL`→`Pillow`), then runs `uv init --no-readme` + `uv add ...` inside the generated project. **Gotcha:** `uv init` overwrites `main.py`, so the helper saves and restores any extracted `main.py` around the `uv init` call. If `uv` fails, it falls back to writing `requirements.txt`.
6. **Interactive chat loop** — `chat.send_message(user_q)` against the still-loaded video, with per-message cost printout, until the user types `quit`/`exit`.
7. **Cleanup** — deletes the GCS blob and the local temp video. Note: leftover `temp_video_*.mp4` files in the repo root are from interrupted runs.

## Conventions worth knowing

- All GCP config (project, bucket, region) is a top-of-file constant, not env-driven.
- The output project's dependency list is derived from imports *in the AI-generated code*, not from anything the user specifies — so the `_PIP_NAME_MAP` is the right place to fix wrong package names when extracted projects fail to install.
- The `[tool.uv.workspace] exclude = ["output/*"]` in `pyproject.toml` keeps generated child projects from being treated as workspace members.
