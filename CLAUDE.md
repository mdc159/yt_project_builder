# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

This is a uv-managed Python 3.12 project. There is no test suite or linter configured.

- Run the pipeline: `uv run python main.py` (interactive — prompts for a YouTube URL on stdin, then drops into an interactive Gemini chat loop after extraction)
- Install/sync deps from `pyproject.toml` + `uv.lock`: `uv sync`
- Add a dependency: `uv add <package>`

External binaries that must be on PATH: `uv` (also invoked as a subprocess from `extract_requirements` and `lint_project` — the latter via `uvx ruff`), `yt-dlp`. GCP Application Default Credentials must be configured for both Cloud Storage and Vertex AI in the hardcoded project/region.

## Architecture

Single-file pipeline in `main.py`. `process_youtube_project(url)` is the orchestrator; everything else is a helper. Two non-obvious properties shape the flow:

- The Gemini extraction call is a one-shot `generate_content` with `response_mime_type="application/json"`. Follow-up Q&A happens on a *separate* `chat` object seeded with the extraction turn as history — that keeps JSON mode out of the free-form chat while still giving the chat full video context (which already cost what it cost).
- The whole pipeline runs inside a `try/finally` keyed on a `succeeded` flag. On success, the GCS blob is deleted to save storage. On failure (including JSON parse errors), the blob is **kept**, and because the blob name is a SHA-256 of the YouTube URL (not a uuid), the next run with the same URL skips the re-upload via `upload_to_gcs`'s `blob.exists()` short-circuit. This makes prompt iteration against the same video cheap.

Pipeline stages:

1. **Download** (`download_video`) — `yt-dlp` to `temp_video_<uuid8>.mp4`, capped at 720p mp4.
2. **Upload** (`upload_to_gcs`) — idempotent push to `gs://{BUCKET_NAME}/videos/<sha256-16>.mp4`. Bucket and `PROJECT_ID` / `LOCATION` are hardcoded constants at the top of `main.py`; change them there if you fork.
3. **Analyze** (`analyze_video_with_gemini`) — Vertex AI `gemini-2.5-pro` via `google.genai` with `vertexai=True`. The prompt is engineered to return a strict JSON schema (`project_type`, `summary`, `diagrams[]` with mermaid, `bill_of_materials[]`, `instructions[]`, `files[]` with filename+content). JSON mode is forced via `response_mime_type`. Temperature is 0.2 for factual extraction. Cost is computed inline using Gemini 2.5 Pro pricing ($1.25/M input, $10/M output) — update these literals if pricing changes. Returns `(text, chat)`; the `chat` is built fresh from the extraction history and used for follow-ups in free-form mode.
4. **Persist raw response** — the full Gemini text is written to `output/project_<uuid8>/_raw_response.json` *before* parsing. A JSON failure won't lose work and won't require re-uploading the video to retry.
5. **Parse & scaffold** — defensive ```json``` fence stripping then `json.loads`, then writes `README.md` (overview + BOM + instructions), `architecture.md` (mermaid diagrams), and each entry of `files[]` as a real file (nested dirs are created).
6. **Auto-dependency setup** (`extract_requirements`) — walks the new project dir, AST-parses every `.py`, collects top-level imports, filters via `sys.stdlib_module_names` plus a hardcoded stdlib fallback set, maps import names to pip names via `_PIP_NAME_MAP` (e.g. `cv2`→`opencv-python`, `PIL`→`Pillow`), then runs `uv init --no-readme` + `uv add ...` inside the generated project. **Gotcha:** `uv init` overwrites `main.py`, so the helper saves and restores any extracted `main.py` around the `uv init` call. If `uv` fails, it falls back to writing `requirements.txt`.
7. **Smoke-lint** (`lint_project`) — runs `uvx ruff check --select=F` against the scaffolded project. F-rules are pyflakes-equivalent (undefined names, unused imports) and reliably catch the OCR-style bugs the Gemini transcription introduces (e.g. parameter renamed but body uses old name, references to variables that the video cut off). Report-only; never fails the build.
8. **Interactive chat loop** — `chat.send_message(user_q)` against the still-loaded video, with per-message cost printout, until the user types `quit`/`exit`.
9. **Cleanup** (in `finally`) — local temp video always removed; GCS blob deleted only on `succeeded=True`. Failure keeps the blob so the next run reuses it.

## Conventions worth knowing

- All GCP config (project, bucket, region) is a top-of-file constant, not env-driven.
- The output project's dependency list is derived from imports *in the AI-generated code*, not from anything the user specifies — so the `_PIP_NAME_MAP` is the right place to fix wrong package names when extracted projects fail to install.
- The `[tool.uv.workspace] exclude = ["output/*"]` in `pyproject.toml` keeps generated child projects from being treated as workspace members.
