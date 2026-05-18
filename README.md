# yt-project-builder

Turn a YouTube tutorial video into a runnable local project.

The pipeline downloads a video, uploads it to GCS, sends it to Gemini 2.5 Pro on Vertex AI for structured extraction, scaffolds the result into a `uv`-managed Python project (overview, code files, mermaid diagrams, dependencies), smoke-lints it, and then drops you into an interactive chat against the still-loaded video so you can ask follow-up questions without re-uploading.

Built for *technical* content — coding tutorials, electronics walkthroughs, signal-processing explainers — where the value is in the methodology and code shown on screen rather than the entertainment.

## How it works

```mermaid
flowchart TD
    A[YouTube URL] --> B[yt-dlp download<br/>up to MAX_VIDEO_HEIGHT mp4]
    A --> T[yt-dlp transcript<br/>--write-auto-sub vtt]
    T --> P[_parse_vtt<br/>strip cues + dedupe]
    B --> C{GCS blob exists?<br/>name = sha256 url 16 chars}
    C -- no --> D[Upload to GCS]
    C -- yes --> E[Reuse existing blob<br/>skip upload]
    D --> F
    E --> F[Gemini 2.5 Pro<br/>video + transcript + prompt<br/>response_mime_type=json]
    P --> F
    F --> G[Save raw response<br/>_raw_response.json]
    G --> H{Parse JSON}
    H -- fail --> X[Print path<br/>return early]
    H -- ok --> I[Scaffold project dir<br/>README, code files, diagrams]
    I --> J[extract_requirements<br/>AST imports -> uv init + uv add]
    J --> K[lint_project<br/>uvx ruff check --select=F]
    K --> L[Interactive chat loop<br/>seeded with extraction turn]
    L --> M{Run succeeded?}
    M -- yes --> N[Delete GCS blob<br/>+ local temp video]
    M -- no --> O[Keep GCS blob<br/>delete local temp]
    X --> O
```

The non-obvious properties of this flow:

1. **Transcript as ground truth.** Gemini does its own audio understanding on the video — it does NOT use YouTube's transcript automatically. We fetch the transcript separately and feed it as an extra text Part with framing that tells the model to treat it as authoritative for spoken identifiers (variable names, function names, library names, file paths). This corroborates the model's frame-OCR, which is sampled at 1 FPS and can miss code that's small, blurry, or briefly visible.
2. **Idempotent upload.** GCS blobs are named by the SHA-256 of the YouTube URL (not a per-run uuid), and `upload_to_gcs` short-circuits if the blob already exists. Re-running the same URL after a parse failure costs zero in upload.
3. **Asymmetric cleanup.** On full success the GCS blob is deleted to save storage; on *any* failure the blob is kept so the next attempt can reuse it for free. The decision lives in a `try/finally` keyed on a `succeeded` flag, so even an unhandled exception in the chat loop won't double-bill you.

## Output

Each run produces `output/project_<uuid8>/` containing:

| File | What it is |
|---|---|
| `README.md` | Project overview, bill of materials, step-by-step instructions |
| `architecture.md` | Mermaid diagrams the model extracted from the video |
| `_raw_response.json` | The unmodified Gemini response — your retry path if the JSON parse failed |
| `<filename>.py` etc. | Code files transcribed from on-screen text |
| `pyproject.toml` + `uv.lock` | Auto-generated if any third-party imports were detected |
| `.venv/` | Created by `uv` when deps are installed |

## Setup

### Prerequisites

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/) on PATH (also provides `uvx` for the lint step)
- `yt-dlp` on PATH
- A GCP project with the Vertex AI API enabled
- A GCS bucket in the same region as the model endpoint
- Application Default Credentials configured: `gcloud auth application-default login`

### Configure

GCP resources are hardcoded constants near the top of `main.py`. Edit them before your first run:

```python
PROJECT_ID  = "ornate-casing-496701-n0"
LOCATION    = "us-central1"
BUCKET_NAME = "antigravity-yt-videos-ornate-casing"
OUTPUT_DIR  = "./output"
```

### Install

```
uv sync
```

## Usage

```
uv run python main.py
Enter YouTube URL: https://www.youtube.com/watch?v=...
```

After extraction the script enters interactive mode:

```
Ask a question about the video: how does the phase calibration step work?
```

Type `quit` or `exit` to end the session. The GCS blob is deleted only on clean exit.

## Costs

Gemini 2.5 Pro on Vertex AI:

- $1.25 per 1M input tokens
- $10.00 per 1M output tokens

Video tokens dominate. A 10-minute 720p video runs ~250k input tokens → roughly $0.30 for the extraction call. Each interactive follow-up replays the full video context, so expect roughly the same input cost per follow-up question. The script prints a per-call cost breakdown.

## Architecture

```mermaid
flowchart LR
    subgraph Local
      A[main.py orchestrator]
      A -->|subprocess| Y[yt-dlp]
      A -->|subprocess| U1[uv init / uv add]
      A -->|subprocess| U2[uvx ruff]
    end
    subgraph GCP
      G[GCS bucket]
      V[Vertex AI<br/>gemini-2.5-pro]
    end
    A -->|upload mp4| G
    A -->|gs:// URI + prompt| V
    V -->|JSON extraction| A
    A -->|chat follow-ups| V
    A -->|scaffold files| O[output/project_uuid/]
    U1 -->|writes pyproject.toml| O
    U2 -->|lint report| A
```

`main.py` is the entire source. There is no test suite and no linter configured on the parent project itself — the linter only runs against scaffolded child projects.

### GCS blob lifecycle

```mermaid
stateDiagram-v2
    [*] --> CheckExists: process_youtube_project
    CheckExists --> Reuse: blob.exists() is true
    CheckExists --> Upload: not exists
    Upload --> Analyze
    Reuse --> Analyze
    Analyze --> Scaffold: JSON ok
    Analyze --> KeepBlob: JSON fail
    Scaffold --> Chat
    Chat --> DeleteBlob: succeeded = True
    Chat --> KeepBlob: exception
    KeepBlob --> [*]: ready for cheap retry
    DeleteBlob --> [*]: storage freed
```

## Things to watch out for

### AI-transcribed code WILL have bugs

Gemini processes the video file *directly* — its own multimodal pipeline does the audio understanding and frame-OCR. YouTube's transcript is NOT consulted by the model, which is why we fetch it separately and feed it in as an extra Part (see "Transcript as ground truth" above).

Even with the transcript backstop, expect screen-OCR errors:

- **Undefined names.** A variable mentioned but never defined (e.g. `RECORDS_DIR` was referenced because the on-screen code used it, but the assignment was off-frame). The transcript helps here only if the speaker said the name out loud.
- **Truncated strings.** A path ending in literal `....` because the video pixelated, scrolled, or fell between the 1-FPS frame samples.
- **Parameter / body mismatches.** `def f(proto):` becomes `def f(proto_feature_description):` because the frame-OCR merged the parameter name with the next line of code.
- **Schema type confusion.** A TFRecord schema declared as `tf.int64` when the parser actually calls `tf.io.parse_tensor(..., out_type=tf.float64)` on it — wrong because `parse_tensor` only operates on serialized `tf.string` bytes. This is a pure visual misread (`string` ↔ `int64` at small font sizes).

The `lint_project` step (`uvx ruff check --select=F`) catches the first three automatically. The fourth requires running the code against real or synthetic data. For data-loading scripts in particular, the pattern in `output/project_a5aa36c3/verify_parser.py` is worth copying — it builds a synthetic record matching the declared schema, runs the parser against it via subprocess, and asserts the resulting shapes/dtypes.

### Tuning knobs for extraction quality

- **`MAX_VIDEO_HEIGHT`** (default 1080): raise to grab original quality for sharper code OCR, lower for cheaper extraction. Set to `None` for whatever yt-dlp considers best. Bigger video = more upload bytes and more video tokens at $1.25/M.
- **Transcript availability**: not all videos have one. The transcript fetch is best-effort and prints "No transcript available for this video." when missing — the pipeline still runs against just the video. Most YouTube videos with >a few hundred views have auto-generated English captions.

### GCS blobs accumulate on failed runs

The keep-on-failure semantics that make iteration cheap also mean failed runs leave bytes in the bucket. Periodically check `gs://<bucket>/videos/` and either delete manually or set a bucket lifecycle policy (e.g. delete objects older than 7 days).

### JSON parse failures are recoverable for free

`response_mime_type="application/json"` is forced on the extraction call so the model returns clean JSON without markdown fences (defensive fence-stripping is still applied as a fallback). If parsing fails anyway, the raw response is preserved at `output/project_<id>/_raw_response.json`. You can edit it by hand and re-run the parsing portion without paying for the video upload or extraction again.

### `uv init` overwrites the extracted main.py

When `extract_requirements` scaffolds a `uv` project inside an extracted-project directory, `uv init` writes a boilerplate `main.py` (the `def main(): print("Hello from ...")` template) that clobbers anything already there. The helper saves and restores the real `main.py` around the init call. If you see the boilerplate in a fresh project instead of the actual video code, that workaround failed.

### .gitignore is fragile under PowerShell redirection

PowerShell's default file encoding is UTF-16LE, which produces NUL-byte-padded text that git misinterprets — observed in practice: a `*.mp4` line written from PowerShell became a bare `*` pattern that ignored *every* file in the repo, including new top-level files. If you edit `.gitignore` from PowerShell, write it via `Set-Content -Encoding utf8` (or use the Edit/Write tools, which default to UTF-8). If you suspect breakage, `git check-ignore -v <file>` will tell you which rule fires.

### Workspace boundary

`pyproject.toml` declares `[tool.uv.workspace] exclude = ["output/*"]` so the auto-scaffolded child projects don't get pulled into the parent's lockfile. Don't switch this to `members = [...]` unless you actually want that coupling — the parent and children have intentionally disjoint dependency sets.

### Hardcoded model pricing

Cost calculation uses literal `1.25` and `10.00` constants inside `analyze_video_with_gemini`. If Vertex AI pricing changes, the numbers go silently wrong. Search for those literals to update.

### Interactive chat replays video context per turn

Each follow-up question sends the full conversation history (including the original video reference) to the model. Vertex AI may cache server-side, but you should expect to be billed roughly the per-extraction cost for every interactive question. Use it deliberately, not as a free Q&A session.

## Extending

Common extension points:

- **`_PIP_NAME_MAP`** — add entries when the AI extracts an import name that differs from the pip package name (e.g. `cv2` → `opencv-python`, `skimage` → `scikit-image`).
- **The Gemini prompt** in `analyze_video_with_gemini` — adjust the JSON schema or change extraction emphasis. Keep the schema aligned with what the scaffolding code in `process_youtube_project` actually reads.
- **`lint_project`** — broaden the ruff selector (e.g. `--select=F,E,W`) if you want stricter validation of scaffolded code.
- **Synthetic-data harnesses** — for projects that include a data parser or API client, consider extending the Gemini prompt to also emit a `verify_*.py` sibling that exercises the contract end-to-end.
