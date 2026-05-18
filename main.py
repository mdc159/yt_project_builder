import os
import json
import uuid
import subprocess
import ast
import sys
import hashlib
import re
import glob
import datetime
import html
from pydantic import BaseModel, Field
from google.cloud import storage
from google import genai
from google.genai import types


# Pydantic models enforce the JSON shape Gemini must return. Without this,
# response_mime_type=application/json still lets the model improvise (e.g.
# returning instructions[] as objects with {step, description} when the
# prompt example shows strings). The SDK accepts a BaseModel class as
# response_schema and constrains the output accordingly.
class _BomItem(BaseModel):
    item: str
    quantity: str = ""
    notes: str = ""

class _Diagram(BaseModel):
    title: str
    mermaid: str

class _FileObj(BaseModel):
    filename: str
    content: str

class _Extraction(BaseModel):
    project_type: str
    summary: str
    diagrams: list[_Diagram] = Field(default_factory=list)
    bill_of_materials: list[_BomItem] = Field(default_factory=list)
    instructions: list[str] = Field(default_factory=list)
    files: list[_FileObj] = Field(default_factory=list)


def _step_text(step):
    """Render an instruction step to plain text. Defensive against the model
    returning a dict (e.g. {'step': '1', 'description': '...'}) instead of
    a plain string, which has been observed even with response_schema set."""
    if isinstance(step, str):
        return step
    if isinstance(step, dict):
        return step.get("description") or step.get("step") or json.dumps(step)
    return str(step)

# Configuration
PROJECT_ID = "ornate-casing-496701-n0"
LOCATION = "us-central1"
BUCKET_NAME = "antigravity-yt-videos-ornate-casing"
OUTPUT_DIR = "./output"
# Higher resolution = sharper OCR on small code on screen, at the cost of
# upload bandwidth and video tokens. Set to None to grab the original.
MAX_VIDEO_HEIGHT = 1080

# Common pip package name overrides (import name -> pip name)
_PIP_NAME_MAP = {
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "skimage": "scikit-image",
    "PIL": "Pillow",
    "bs4": "beautifulsoup4",
    "yaml": "pyyaml",
    "serial": "pyserial",
    "usb": "pyusb",
    "gi": "PyGObject",
    "wx": "wxPython",
    "attr": "attrs",
    "dotenv": "python-dotenv",
}

def _get_stdlib_modules():
    """Return a set of standard library module names."""
    stdlib = set(sys.stdlib_module_names) if hasattr(sys, 'stdlib_module_names') else set()
    # Add some common ones that might be missing
    stdlib.update({"os", "sys", "json", "re", "math", "collections", "itertools",
                   "functools", "pathlib", "typing", "datetime", "time", "random",
                   "hashlib", "struct", "io", "csv", "argparse", "logging",
                   "unittest", "subprocess", "threading", "multiprocessing",
                   "socket", "http", "urllib", "email", "html", "xml", "sqlite3",
                   "copy", "glob", "shutil", "tempfile", "string", "textwrap",
                   "abc", "contextlib", "dataclasses", "enum", "warnings",
                   "traceback", "inspect", "pdb", "profile", "timeit",
                   "array", "queue", "heapq", "bisect", "statistics",
                   "secrets", "uuid", "base64", "binascii", "codecs",
                   "configparser", "ast", "dis", "pickle", "shelve",
                   "marshal", "dbm", "gzip", "bz2", "lzma", "zipfile",
                   "tarfile", "pprint", "platform", "signal", "ctypes",
                   "concurrent", "asyncio", "selectors", "mmap",
                   "operator", "decimal", "fractions", "cmath",
                   "tkinter", "turtle", "webbrowser"})
    return stdlib

def extract_requirements(project_dir):
    """Scan Python files in project_dir for imports and set up a uv project."""
    stdlib = _get_stdlib_modules()
    third_party = set()

    for root, _dirs, files in os.walk(project_dir):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    source = f.read()
                tree = ast.parse(source)
            except (SyntaxError, UnicodeDecodeError):
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top not in stdlib:
                            third_party.add(top)
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        top = node.module.split(".")[0]
                        if top not in stdlib:
                            third_party.add(top)

    if not third_party:
        return

    # Map import names to pip package names
    pip_packages = sorted({_PIP_NAME_MAP.get(m, m) for m in third_party})

    # Initialize a uv project in the output directory
    print(f"Setting up uv project with {len(pip_packages)} dependencies: {', '.join(pip_packages)}")
    try:
        # uv init creates a boilerplate main.py that clobbers extracted files.
        # Save any real main.py first, then restore it after init.
        uv_main_path = os.path.join(project_dir, "main.py")
        saved_main = None
        if os.path.exists(uv_main_path):
            with open(uv_main_path, "r", encoding="utf-8") as f:
                saved_main = f.read()

        subprocess.run(["uv", "init", "--no-readme"], cwd=project_dir, check=True,
                        capture_output=True, text=True)

        # Restore the real main.py or delete the boilerplate
        if saved_main is not None:
            with open(uv_main_path, "w", encoding="utf-8") as f:
                f.write(saved_main)
        elif os.path.exists(uv_main_path):
            os.remove(uv_main_path)

        subprocess.run(["uv", "add"] + pip_packages, cwd=project_dir, check=True,
                        capture_output=True, text=True)
        print(f"uv project ready! Run scripts with: cd {project_dir} && uv run <script.py>")
    except subprocess.CalledProcessError as e:
        print(f"Warning: uv setup failed ({e}). Falling back to requirements.txt.")
        req_path = os.path.join(project_dir, "requirements.txt")
        with open(req_path, "w", encoding="utf-8") as f:
            for pkg in pip_packages:
                f.write(f"{pkg}\n")
        print(f"Generated requirements.txt with {len(pip_packages)} packages.")

def lint_project(project_dir):
    """Run ruff F-rules against the scaffolded project. Report-only, never fails the build.

    F-rules are pyflakes-equivalent (undefined names, unused imports, etc.) and are
    exactly the class of bug that AI-transcribed-from-video code most often has.
    """
    try:
        result = subprocess.run(
            ["uvx", "ruff", "check", "--select=F", "."],
            cwd=project_dir, capture_output=True, text=True,
        )
        if result.returncode == 0 and not result.stdout.strip():
            print("Lint: no F-rule issues found.")
            return
        print("\n--- Lint report (ruff --select=F) ---")
        if result.stdout.strip():
            print(result.stdout)
        if result.stderr.strip():
            print(result.stderr)
        print("--- End lint report ---\n")
    except FileNotFoundError:
        print("Lint skipped: `uvx` not on PATH.")
    except Exception as e:
        print(f"Lint skipped: {e}")

def download_video(youtube_url, output_filename="video.mp4"):
    print(f"Downloading video from {youtube_url}...")
    if MAX_VIDEO_HEIGHT:
        format_spec = f"best[ext=mp4][height<={MAX_VIDEO_HEIGHT}]/best[ext=mp4]/best"
    else:
        format_spec = "best[ext=mp4]/best"
    command = ["yt-dlp", "-f", format_spec, "-o", output_filename, youtube_url]
    subprocess.run(command, check=True)
    print("Download complete.")
    return output_filename

def _parse_vtt(path):
    """Strip VTT cue timing/metadata down to plain text. Tolerant -- best-effort."""
    text_lines = []
    seen_first_text = False
    with open(path, encoding="utf-8") as f:
        for raw in f:
            s = raw.strip()
            if not s:
                continue
            # Skip header and metadata blocks
            if s == "WEBVTT" or s.startswith(("NOTE", "Kind:", "Language:", "STYLE", "REGION")):
                continue
            # Skip cue timing lines and bare cue numbers
            if "-->" in s or (s.isdigit() and not seen_first_text):
                continue
            # Strip inline VTT tags like <c.colorE5E5E5>, <00:00:01.000>, </c>
            s = re.sub(r"<[^>]+>", "", s).strip()
            # YouTube captions often contain HTML entities like &nbsp; &amp;
            s = html.unescape(s)
            # Normalize NBSPs and other non-standard whitespace to plain spaces,
            # then collapse runs of whitespace.
            s = re.sub(r"\s+", " ", s).strip()
            if not s:
                continue
            text_lines.append(s)
            seen_first_text = True
    # YouTube auto-captions repeat lines because each cue overlaps the next.
    # Collapse consecutive duplicates.
    deduped = []
    for line in text_lines:
        if not deduped or deduped[-1] != line:
            deduped.append(line)
    return "\n".join(deduped)

def download_transcript(youtube_url, basename):
    """Try to grab English subtitles (human-provided, falling back to auto-generated).

    Returns plain-text transcript or None if unavailable. Failure is non-fatal --
    the pipeline still runs against just the video.
    """
    print("Fetching transcript (if available)...")
    try:
        subprocess.run([
            "yt-dlp",
            "--write-sub", "--write-auto-sub",
            "--sub-langs", "en.*",
            "--sub-format", "vtt",
            "--skip-download",
            "-o", f"{basename}.%(ext)s",
            youtube_url,
        ], check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        print(f"Transcript download failed (non-fatal): {(e.stderr or '')[:200]}")
        return None

    matches = sorted(glob.glob(f"{basename}.*.vtt"))
    if not matches:
        print("No transcript available for this video.")
        return None

    # Prefer human subs over auto-generated when both exist (auto subs are usually
    # named *.<lang>.vtt while human ones may be the same -- yt-dlp orders auto
    # last in --sub-langs resolution, so first match is usually the better one).
    try:
        transcript = _parse_vtt(matches[0])
    except Exception as e:
        print(f"VTT parse failed (non-fatal): {e}")
        transcript = None

    for m in matches:
        try:
            os.remove(m)
        except OSError:
            pass

    if transcript:
        approx_tokens = len(transcript) // 4
        print(f"Transcript captured: ~{len(transcript)} chars (~{approx_tokens} tokens).")
    return transcript

def upload_to_gcs(local_file_path, destination_blob_name):
    storage_client = storage.Client(project=PROJECT_ID)
    bucket = storage_client.bucket(BUCKET_NAME)
    blob = bucket.blob(destination_blob_name)
    if blob.exists():
        print(f"GCS blob already at gs://{BUCKET_NAME}/{destination_blob_name}, skipping upload.")
    else:
        print(f"Uploading {local_file_path} to GCS bucket {BUCKET_NAME}...")
        blob.upload_from_filename(local_file_path)
        print(f"Uploaded to gs://{BUCKET_NAME}/{destination_blob_name}")
    return f"gs://{BUCKET_NAME}/{destination_blob_name}"

def analyze_video_with_gemini(gcs_uri, transcript=None):
    print("Initializing Vertex AI Gemini 2.5 Pro...")
    client = genai.Client(vertexai=True, project=PROJECT_ID, location=LOCATION)

    # We use Gemini 2.5 Pro because it has natively excellent video capabilities
    model_id = "gemini-2.5-pro"

    video_part = types.Part.from_uri(file_uri=gcs_uri, mime_type="video/mp4")
    
    prompt = """
    You are an expert AI assistant tasked with extracting comprehensive knowledge from YouTube videos so a user can recreate the project entirely WITHOUT needing to watch the video.
    Watch the provided video carefully. Listen to the audio and read any text or code shown on the screen.
    
    Your primary goal for this first pass is EXTREME DEPTH and COMPREHENSION. Do not provide a sparse summary. You must provide a highly detailed foundation.
    
    If the video covers technical concepts (like signal processing, mathematics, complex architecture, etc.), thoroughly describe the theoretical methods and methodologies being used. 
    Explain *how* and *why* things work. You do not need to generate original source code for these concepts unless it was shown in the video, but you must describe the method in deep technical detail.
    
    Output a strictly formatted JSON object with the following structure:
    {
      "project_type": "Coding | Electronics | DIY | Other",
      "summary": "A highly detailed, multi-paragraph explanation of the project's goals, theoretical concepts, and overall methodology.",
      "diagrams": [
        {
          "title": "Architecture, Flow, or Concept Diagram",
          "mermaid": "A valid mermaid.js diagram string illustrating the project architecture, mathematical flow, or circuit. IMPORTANT: You MUST enclose all node labels in double quotes to prevent syntax errors (e.g., use A[\"Node Label (text)\"] instead of A[Node Label (text)])."
        }
      ],
      "bill_of_materials": [
        {"item": "Name of item/component/software", "quantity": "amount", "notes": "Any specs"}
      ],
      "instructions": [
        "Step 1: [Extremely detailed explanation of the methodology, theory, or action. Include timestamps if possible]...",
        "Step 2: [Extremely detailed explanation...]..."
      ],
      "files": [
        {
          "filename": "main.py or index.html or script.sh",
          "content": "The exact code extracted from the video screen. Do not invent code here; only transcribe what is explicitly shown or described."
        }
      ]
    }
    
    IMPORTANT: 
    - Ensure your response is ONLY the raw JSON string, without any markdown formatting like ```json.
    - Focus heavily on descriptive depth, methodologies, and theory in the summary and instructions.
    - If code is explicitly shown, extract it completely into the 'files' section.
    - The output must be comprehensive enough to serve as a standalone textbook or guide for the project.
    """
    
    # Assemble the request parts. Order: video -> transcript (if any) -> prompt.
    # Transcript is bracketed with sentinels and framed as ground-truth for
    # spoken identifiers, since the video frame-OCR misreads code/variable
    # names that the speaker pronounces correctly.
    extraction_parts = [video_part]
    if transcript:
        transcript_framing = (
            "The text below is the auto-generated transcript of the video's audio. "
            "Use it as ground truth for any spoken identifiers (variable names, "
            "function names, library names, file paths) that may be hard to read "
            "off-screen due to small fonts, motion blur, or frame-sampling gaps.\n\n"
            "===BEGIN TRANSCRIPT===\n"
            f"{transcript}\n"
            "===END TRANSCRIPT==="
        )
        extraction_parts.append(types.Part.from_text(text=transcript_framing))
    extraction_parts.append(types.Part.from_text(text=prompt))

    print("Sending video and prompt to Gemini. This may take a minute or two depending on video length...")

    # One-shot extraction with response_mime_type forced to application/json so the
    # model returns clean JSON without markdown fences. Done via generate_content
    # (not chat) so JSON mode doesn't leak into the free-form follow-up loop below.
    response = client.models.generate_content(
        model=model_id,
        contents=extraction_parts,
        config={
            "temperature": 0.2,  # Low temperature for factual extraction
            "response_mime_type": "application/json",
            "response_schema": _Extraction,
        },
    )

    try:
        usage = response.usage_metadata
        if usage:
            input_tokens = getattr(usage, "prompt_token_count", 0) or 0
            output_tokens = getattr(usage, "candidates_token_count", 0) or 0
            input_cost = (input_tokens / 1_000_000) * 1.25
            output_cost = (output_tokens / 1_000_000) * 10.00
            total_cost = input_cost + output_cost
            print(f"\n--- Cost Analysis ---")
            print(f"Input Tokens:  {input_tokens:,} (${input_cost:.4f})")
            print(f"Output Tokens: {output_tokens:,} (${output_cost:.4f})")
            print(f"Total Cost:    ${total_cost:.4f}")
            print(f"---------------------\n")
    except Exception as e:
        print(f"Could not calculate cost: {e}")

    # Build a follow-up chat seeded with the extraction turn so the model already
    # has video context loaded but is no longer constrained to JSON output.
    chat = client.chats.create(
        model=model_id,
        config={"temperature": 0.2},
        history=[
            types.Content(role="user", parts=extraction_parts),
            types.Content(role="model", parts=[types.Part.from_text(text=response.text)]),
        ],
    )

    return response.text, chat

def process_youtube_project(youtube_url):
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    video_id = str(uuid.uuid4())[:8]
    project_dir = os.path.join(OUTPUT_DIR, f"project_{video_id}")
    os.makedirs(project_dir, exist_ok=True)

    local_video_path = f"temp_video_{video_id}.mp4"

    # Deterministic blob name keyed on the URL: re-runs of the same video hit the
    # same blob and skip re-upload (assuming the previous run kept it alive, which
    # happens when a previous run failed before the success cleanup).
    url_hash = hashlib.sha256(youtube_url.encode()).hexdigest()[:16]
    gcs_blob_name = f"videos/{url_hash}.mp4"

    succeeded = False
    try:
        # 1. Download video + transcript. Transcript is best-effort; if YouTube
        # doesn't have one (or it fails to parse), we fall back to video-only.
        download_video(youtube_url, local_video_path)
        transcript = download_transcript(youtube_url, f"temp_transcript_{video_id}")

        # 2. Upload (idempotent)
        gcs_uri = upload_to_gcs(local_video_path, gcs_blob_name)

        # 3. Analyze (transcript fed as an extra Part to ground spoken identifiers)
        result_text, chat = analyze_video_with_gemini(gcs_uri, transcript=transcript)

        # 4. Persist raw response + provenance metadata BEFORE parsing -- a JSON
        # parse failure here would otherwise force re-running the whole upload+
        # analyze chain just to retry parsing. With the raw bytes on disk you
        # can re-scaffold for free, and the meta file makes the source URL +
        # cached blob name recoverable for re-runs / debugging.
        raw_path = os.path.join(project_dir, "_raw_response.json")
        with open(raw_path, "w", encoding="utf-8") as f:
            f.write(result_text)
        meta_path = os.path.join(project_dir, "_meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({
                "source_url": youtube_url,
                "video_id": video_id,
                "gcs_blob": f"gs://{BUCKET_NAME}/{gcs_blob_name}",
                "extracted_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "transcript_used": bool(transcript),
                "model": "gemini-2.5-pro",
                "max_video_height": MAX_VIDEO_HEIGHT,
            }, f, indent=2)
        print(f"Saved raw Gemini response to {raw_path}")
        print(f"Saved provenance metadata to {meta_path}")

        # 5. Parse
        try:
            # Belt-and-suspenders fence stripping in case response_mime_type=json misbehaves.
            clean_text = result_text.strip()
            if clean_text.startswith("```json"):
                clean_text = clean_text[7:-3]
            elif clean_text.startswith("```"):
                clean_text = clean_text[3:-3]
            data = json.loads(clean_text.strip())
        except json.JSONDecodeError as e:
            print(f"Failed to parse Gemini response as JSON: {e}")
            print(f"Raw response preserved at {raw_path}. Inspect, fix, then re-run.")
            return  # succeeded stays False -> finally keeps the GCS blob for cheap retry

        # 6. Scaffold
        with open(os.path.join(project_dir, "README.md"), "w", encoding="utf-8") as f:
            f.write(f"# Project Overview\n\n")
            f.write(f"**Source:** {youtube_url}\n\n")
            f.write(f"**Type:** {data.get('project_type')}\n\n")
            f.write(f"**Summary:** {data.get('summary')}\n\n")

            f.write("## Bill of Materials\n")
            for item in data.get('bill_of_materials', []):
                f.write(f"- {item.get('quantity', '1')}x {item.get('item')} ({item.get('notes', '')})\n")

            f.write("\n## Instructions\n")
            for i, step in enumerate(data.get('instructions', [])):
                f.write(f"{i+1}. {_step_text(step)}\n")

        for file_obj in data.get('files', []):
            filename = file_obj.get('filename')
            content = file_obj.get('content')
            if filename and content:
                file_path = os.path.join(project_dir, filename)
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(content)

        if data.get('diagrams'):
            with open(os.path.join(project_dir, "architecture.md"), "w", encoding="utf-8") as f:
                f.write("# Architecture & Diagrams\n\n")
                for diag in data['diagrams']:
                    f.write(f"## {diag.get('title')}\n\n```mermaid\n{diag.get('mermaid')}\n```\n\n")

        # 7. Auto-generate uv project / requirements.txt from extracted imports
        extract_requirements(project_dir)

        # 8. Smoke-lint to catch undefined names and similar OCR-style bugs that
        # AI-transcribed-from-video code is prone to.
        lint_project(project_dir)

        print(f"\nSUCCESS! Project files created in: {os.path.abspath(project_dir)}")
        print(f"Found {len(data.get('files', []))} code files and a BOM with {len(data.get('bill_of_materials', []))} items.")

        # 9. Interactive Chat Loop
        print("\n" + "="*60)
        print("INTERACTIVE MODE: The video is still loaded in memory.")
        print("You can now ask follow-up questions, request specific timestamps,")
        print("or ask for more diagrams based on the video.")
        print("Type 'quit' or 'exit' to end the session.")
        print("="*60 + "\n")

        while True:
            user_q = input("\nAsk a question about the video: ")
            if user_q.lower() in ['quit', 'exit']:
                break

            if not user_q.strip():
                continue

            print("Thinking...")
            try:
                follow_up_response = chat.send_message(user_q)
                print("\n" + "-"*50)
                print(follow_up_response.text)
                print("-"*50 + "\n")

                usage = follow_up_response.usage_metadata
                if usage:
                    input_cost = (getattr(usage, "prompt_token_count", 0) / 1_000_000) * 1.25
                    output_cost = (getattr(usage, "candidates_token_count", 0) / 1_000_000) * 10.00
                    print(f"[Cost for this question: ${input_cost + output_cost:.4f}]")
            except Exception as e:
                print(f"Error during chat: {e}")

        succeeded = True
    finally:
        # Always remove the local temp video, even on failure.
        if os.path.exists(local_video_path):
            try:
                os.remove(local_video_path)
            except OSError as e:
                print(f"Could not remove local temp video: {e}")

        # GCS lifecycle: delete on full success so storage doesn't accumulate;
        # keep on failure so the next run with the same URL skips the re-upload.
        if succeeded:
            print(f"\nCleaning up cloud storage... deleting gs://{BUCKET_NAME}/{gcs_blob_name}")
            try:
                storage_client = storage.Client(project=PROJECT_ID)
                bucket = storage_client.bucket(BUCKET_NAME)
                blob = bucket.blob(gcs_blob_name)
                blob.delete()
                print("Cleanup complete. Goodbye!")
            except Exception as e:
                print(f"Failed to delete cloud video: {e}")
        else:
            print(f"\nKept gs://{BUCKET_NAME}/{gcs_blob_name} for retry; the next run with this URL will skip the upload.")
        
if __name__ == "__main__":
    url = input("Enter YouTube URL: ")
    process_youtube_project(url)
