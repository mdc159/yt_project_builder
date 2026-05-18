import os
import json
import uuid
import subprocess
import ast
import sys
import hashlib
from google.cloud import storage
from google import genai
from google.genai import types

# Configuration
PROJECT_ID = "ornate-casing-496701-n0"
LOCATION = "us-central1"
BUCKET_NAME = "antigravity-yt-videos-ornate-casing"
OUTPUT_DIR = "./output"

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
    # Use yt-dlp to download the video, specifying a format that is decent but not huge
    command = [
        "yt-dlp",
        "-f", "best[ext=mp4][height<=720]/best[ext=mp4]/best",
        "-o", output_filename,
        youtube_url
    ]
    subprocess.run(command, check=True)
    print("Download complete.")
    return output_filename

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

def analyze_video_with_gemini(gcs_uri):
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
    
    print("Sending video and prompt to Gemini. This may take a minute or two depending on video length...")

    # One-shot extraction with response_mime_type forced to application/json so the
    # model returns clean JSON without markdown fences. Done via generate_content
    # (not chat) so JSON mode doesn't leak into the free-form follow-up loop below.
    response = client.models.generate_content(
        model=model_id,
        contents=[video_part, prompt],
        config={
            "temperature": 0.2,  # Low temperature for factual extraction
            "response_mime_type": "application/json",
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
            types.Content(role="user", parts=[video_part, types.Part.from_text(text=prompt)]),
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
        # 1. Download
        download_video(youtube_url, local_video_path)

        # 2. Upload (idempotent)
        gcs_uri = upload_to_gcs(local_video_path, gcs_blob_name)

        # 3. Analyze
        result_text, chat = analyze_video_with_gemini(gcs_uri)

        # 4. Persist raw response BEFORE parsing -- a JSON parse failure here
        # would otherwise force re-running the whole upload+analyze chain just
        # to retry parsing. With the raw bytes on disk you can re-scaffold for free.
        raw_path = os.path.join(project_dir, "_raw_response.json")
        with open(raw_path, "w", encoding="utf-8") as f:
            f.write(result_text)
        print(f"Saved raw Gemini response to {raw_path}")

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
            f.write(f"**Type:** {data.get('project_type')}\n\n")
            f.write(f"**Summary:** {data.get('summary')}\n\n")

            f.write("## Bill of Materials\n")
            for item in data.get('bill_of_materials', []):
                f.write(f"- {item.get('quantity', '1')}x {item.get('item')} ({item.get('notes', '')})\n")

            f.write("\n## Instructions\n")
            for i, step in enumerate(data.get('instructions', [])):
                f.write(f"{i+1}. {step}\n")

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
