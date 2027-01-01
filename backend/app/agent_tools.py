"""Small, typed local toolset. No arbitrary shell or access outside the workspace."""
from __future__ import annotations

import platform
import hashlib
import json
import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4
from pathlib import Path
from typing import Any

from backend.app import file_storage, storage

WORKSPACE = Path.home() / "SAFWAT-AI" / "workspace"
REPOSITORY = Path.home() / "SAFWAT-AI.-"
MAX_READ_BYTES = 256 * 1024
MAX_WRITE_BYTES = 128 * 1024


def _workspace_path(value: str = ".") -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Invalid workspace path")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Workspace paths must stay inside the workspace")
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    candidate = WORKSPACE / relative
    current = WORKSPACE
    for part in relative.parts:
        if part in {"", "."}:
            continue
        current = current / part
        if current.is_symlink():
            raise ValueError("Workspace symlinks are not allowed")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(WORKSPACE.resolve()):
        raise ValueError("Workspace path escapes the workspace")
    return resolved


def list_workspace(arguments: dict[str, Any]) -> dict[str, Any]:
    root = _workspace_path(arguments.get("path", "."))
    if not root.exists():
        return {"path": str(root.relative_to(WORKSPACE)), "items": []}
    if not root.is_dir():
        raise ValueError("Workspace path is not a directory")
    items = []
    for item in sorted(root.iterdir(), key=lambda entry: entry.name.lower())[:100]:
        items.append({"name": item.name, "type": "directory" if item.is_dir() else "file",
                      "size_bytes": item.stat().st_size if item.is_file() else None})
    return {"path": str(root.relative_to(WORKSPACE)), "items": items}


def read_workspace(arguments: dict[str, Any]) -> dict[str, Any]:
    path = _workspace_path(arguments.get("path", ""))
    if not path.is_file() or path.is_symlink():
        raise ValueError("Workspace file does not exist or is not a regular file")
    size = path.stat().st_size
    if size > MAX_READ_BYTES:
        raise ValueError("File exceeds the 256 KB read limit")
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Only UTF-8 text files can be read by this tool") from exc
    return {"path": str(path.relative_to(WORKSPACE)), "size_bytes": size, "content": content}


def write_workspace(arguments: dict[str, Any]) -> dict[str, Any]:
    path_value = arguments.get("path", "")
    content = arguments.get("content")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("Content must be UTF-8 text no larger than 128 KB")
    path = _workspace_path(path_value)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        raise ValueError("Existing files are never overwritten by this tool")
    with path.open("x", encoding="utf-8") as output:
        output.write(content)
    return {"created": True, "path": str(path.relative_to(WORKSPACE)),
            "size_bytes": path.stat().st_size}




def _validate_workspace_content(path: Path, content: str) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            compile(content, str(path), "exec")
        except SyntaxError as exc:
            raise ValueError(
                f"Python syntax error at line {exc.lineno}, "
                f"column {exc.offset}: {exc.msg}"
            ) from exc
        return {"type": "python_syntax", "passed": True}
    if suffix == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"JSON validation failed at line {exc.lineno}, column {exc.colno}: {exc.msg}"
            ) from exc
        return {"type": "json_syntax", "passed": True}
    if suffix in {".js", ".mjs"}:
        node = shutil.which("node")
        if node is None:
            raise ValueError("Node.js is required to validate JavaScript edits")
        try:
            result = subprocess.run(
                [node, "--check", "--input-type=module" if suffix == ".mjs" else "--input-type=commonjs"],
                input=content, capture_output=True, text=True, timeout=15, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("JavaScript syntax validation timed out") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[-1000:]
            raise ValueError("JavaScript syntax validation failed: " + detail)
        return {"type": "javascript_syntax", "passed": True}
    return {"type": "not_applicable"}

def propose_workspace_edit(arguments: dict[str, Any]) -> dict[str, Any]:
    """Stage a complete text replacement; the target is untouched until owner approval."""
    path = _workspace_path(arguments.get("path", ""))
    content = arguments.get("content")
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("Proposed content must be UTF-8 text no larger than 128 KB")
    if not path.is_file() or path.is_symlink():
        raise ValueError("Edit target must be an existing regular workspace file")
    original = path.read_bytes()
    try:
        original.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Only UTF-8 text files can be edited") from exc
    if len(original) > MAX_READ_BYTES:
        raise ValueError("Edit target exceeds the 256 KB source limit")
    _validate_workspace_content(path, content)
    approval_dir = WORKSPACE / ".approvals"
    approval_dir.mkdir(parents=True, exist_ok=True)
    if approval_dir.is_symlink():
        raise ValueError("Approval directory symlinks are not allowed")
    proposal_id = str(uuid4())
    original_text = original.decode("utf-8")
    diff_lines = difflib.unified_diff(
        original_text.splitlines(), content.splitlines(),
        fromfile=f"a/{path.relative_to(WORKSPACE)}",
        tofile=f"b/{path.relative_to(WORKSPACE)}", lineterm=""
    )
    diff_preview = "\n".join(list(diff_lines)[:240])
    if len(diff_preview) > 16000:
        diff_preview = diff_preview[:16000] + "\n... [diff preview truncated]"
    proposal = {
        "id": proposal_id, "path": str(path.relative_to(WORKSPACE)),
        "source_sha256": hashlib.sha256(original).hexdigest(),
        "content": content, "proposed_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "diff_preview": diff_preview, "status": "pending"
    }
    proposal_path = approval_dir / f"{proposal_id}.json"
    with proposal_path.open("x", encoding="utf-8") as output:
        json.dump(proposal, output, ensure_ascii=False)
    return {"proposal_id": proposal_id, "path": proposal["path"],
            "source_sha256": proposal["source_sha256"],
            "proposed_sha256": proposal["proposed_sha256"],
            "old_bytes": len(original), "new_bytes": len(content.encode("utf-8")),
            "diff_preview": diff_preview,
            "status": "pending_approval", "target_modified": False}



def propose_workspace_fix(arguments: dict[str, Any]) -> dict[str, Any]:
    """Ask the local model for a complete repair, then stage it for owner approval."""
    path = _workspace_path(arguments.get("path", ""))
    diagnostic = arguments.get("diagnostic")
    if not isinstance(diagnostic, str) or not diagnostic.strip():
        raise ValueError("A concise diagnostic description is required")
    if len(diagnostic) > 6000:
        raise ValueError("Diagnostic description exceeds the 6000 character limit")
    if not path.is_file() or path.is_symlink():
        raise ValueError("Fix target must be an existing regular workspace file")
    if path.suffix.lower() not in {".py", ".json", ".js", ".mjs"}:
        raise ValueError("AI-assisted fixes currently support Python, JSON, and JavaScript files only")
    source_bytes = path.read_bytes()
    try:
        source = source_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("AI-assisted repair requires a UTF-8 source file") from exc
    if len(source) > 12000:
        raise ValueError("AI-assisted repair is limited to source files of 12000 characters")
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    from backend.app import model_gateway
    system_prompt = (
        "أنت أداة إصلاح شيفرة. أصلح الخطأ المحدد فقط. "
        "أعد الملف كاملاً داخل content كسلسلة نصية، وملخصاً قصيراً داخل summary. "
        "لا تضع شرحاً أو Markdown داخل content. لا تخترع متطلبات أو تغييرات غير لازمة. "
        "إذا لم تفهم الخطأ أو لم تستطع إصلاحه، اترك content فارغاً واشرح السبب في summary."
    )
    prompt = (
        "مسار الملف: " + str(path.relative_to(WORKSPACE)) +
        "\nالتشخيص:\n" + diagnostic +
        "\nالمحتوى الحالي الكامل:\n" + source
    )
    repair_schema = {
        "type": "object",
        "properties": {"content": {"type": "string"}, "summary": {"type": "string"}},
        "required": ["content", "summary"],
        "additionalProperties": False,
    }
    response = model_gateway.chat(
        prompt, system_prompt=system_prompt, max_tokens=2048,
        response_schema=repair_schema,
    )
    try:
        payload = json.loads(response["answer"])
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ValueError("Local model did not return the required repair JSON; no file was changed") from exc
    if not isinstance(payload, dict) or set(payload) != {"content", "summary"}:
        raise ValueError("Local model response must contain only content and summary; no file was changed")
    replacement = payload.get("content")
    summary = payload.get("summary")
    if not isinstance(replacement, str) or not replacement.strip():
        raise ValueError("Local model returned no complete replacement content")
    if len(replacement.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("Local model repair exceeds the 128 KB proposed-content limit")
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 500:
        raise ValueError("Local model returned an invalid repair summary")
    if replacement == source:
        raise ValueError("Local model proposed no change")
    if not path.is_file() or path.is_symlink():
        raise ValueError("Repair target changed during model generation; no proposal was staged")
    current_bytes = path.read_bytes()
    if hashlib.sha256(current_bytes).hexdigest() != source_sha256:
        raise ValueError("Source changed while the local model was generating a repair; no proposal was staged")
    staged = propose_workspace_edit({
        "path": str(path.relative_to(WORKSPACE)),
        "content": replacement,
    })
    staged["repair_summary"] = summary.strip()
    staged["generated_by"] = response.get("model", "local-model")
    staged["approval_required"] = True
    return staged

def approve_workspace_edit(proposal_id: str) -> dict[str, Any]:
    """Apply one staged edit only if its source is unchanged; preserve a unique backup."""
    import hashlib
    import json
    from uuid import UUID
    try:
        safe_id = str(UUID(proposal_id))
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid edit proposal ID") from exc
    approval_dir = WORKSPACE / ".approvals"
    proposal_path = approval_dir / f"{safe_id}.json"
    if approval_dir.is_symlink() or proposal_path.is_symlink() or not proposal_path.is_file():
        raise ValueError("Edit proposal not found")
    proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
    if proposal.get("status") != "pending":
        raise ValueError("Edit proposal is not pending")
    target = _workspace_path(proposal.get("path", ""))
    if not target.is_file() or target.is_symlink():
        raise ValueError("Edit target is no longer a regular file")
    current = target.read_bytes()
    current_hash = hashlib.sha256(current).hexdigest()
    if current_hash != proposal.get("source_sha256"):
        raise ValueError("Source changed after proposal; refusing to apply stale edit")
    new_content = proposal.get("content")
    if not isinstance(new_content, str) or hashlib.sha256(new_content.encode("utf-8")).hexdigest() != proposal.get("proposed_sha256"):
        raise ValueError("Proposal content integrity check failed")
    try:
        _validate_workspace_content(target, new_content)
    except ValueError as exc:
        raise ValueError("Proposed edit failed pre-apply validation: " + str(exc)) from exc
    backup_dir = WORKSPACE / ".backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    if backup_dir.is_symlink():
        raise ValueError("Backup directory symlinks are not allowed")
    backup = backup_dir / f"{safe_id}.bak"
    with backup.open("xb") as output:
        output.write(current)
    temp = target.with_name(f".{target.name}.{safe_id}.tmp")
    try:
        with temp.open("x", encoding="utf-8") as output:
            output.write(new_content)
        temp.replace(target)
    except Exception:
        temp.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        raise
    try:
        post_apply_validation = _validate_workspace_content(
            target, target.read_text(encoding="utf-8")
        )
    except (ValueError, UnicodeDecodeError) as exc:
        target.write_bytes(current)
        backup.unlink(missing_ok=True)
        raise ValueError("Post-apply validation failed; original file was restored") from exc
    proposal["status"] = "applied"
    proposal["backup"] = str(backup.relative_to(WORKSPACE))
    proposal_path.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
    return {"applied": True, "path": proposal["path"],
            "backup": proposal["backup"], "source_sha256": current_hash,
            "new_sha256": proposal["proposed_sha256"],
            "post_apply_validation": post_apply_validation}



def audit_workspace_python(arguments: dict[str, Any]) -> dict[str, Any]:
    """Read-only bounded Python syntax/compile audit inside the isolated workspace."""
    start = _workspace_path(arguments.get("path", "."))
    if start.exists() and not start.is_dir():
        raise ValueError("Audit path must be a workspace directory")
    if not start.exists():
        return {"path": str(start.relative_to(WORKSPACE)), "status": "passed",
                "files_scanned": 0, "diagnostics": [], "read_only": True}
    files: list[Path] = []
    for directory, dirs, names in __import__("os").walk(start, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(
            name for name in dirs
            if not name.startswith(".") and not (base / name).is_symlink()
        )
        for name in sorted(names):
            candidate = base / name
            if candidate.suffix == ".py" and not candidate.is_symlink() and candidate.is_file():
                files.append(candidate)
                if len(files) > 100:
                    raise ValueError("Python audit is limited to 100 files per request")
    diagnostics: list[dict[str, Any]] = []
    total_bytes = 0
    for path in files:
        size = path.stat().st_size
        if size > MAX_READ_BYTES:
            diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                "severity": "error", "code": "file_too_large",
                                "message": "File exceeds the 256 KB per-file audit limit"})
            continue
        total_bytes += size
        if total_bytes > 2 * 1024 * 1024:
            raise ValueError("Python audit exceeds the 2 MB total source limit")
        try:
            source = path.read_text(encoding="utf-8")
            compile(source, str(path), "exec")
        except UnicodeDecodeError:
            diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                "severity": "error", "code": "invalid_utf8",
                                "message": "Python source is not valid UTF-8"})
        except SyntaxError as exc:
            diagnostics.append({
                "path": str(path.relative_to(WORKSPACE)), "severity": "error",
                "code": "python_syntax_error", "line": exc.lineno,
                "column": exc.offset, "message": exc.msg,
                "source_line": (exc.text or "").rstrip()[:300],
            })
        except ValueError as exc:
            diagnostics.append({
                "path": str(path.relative_to(WORKSPACE)), "severity": "error",
                "code": "invalid_python_source", "message": str(exc)[:300],
            })
    return {
        "path": str(start.relative_to(WORKSPACE)), "status": "failed" if diagnostics else "passed",
        "files_scanned": len(files), "diagnostic_count": len(diagnostics),
        "diagnostics": diagnostics, "read_only": True,
        "scope": "Python syntax/compile only; no files changed",
    }



def audit_workspace_web_sources(arguments: dict[str, Any]) -> dict[str, Any]:
    """Read-only bounded JSON and JavaScript syntax audit inside the isolated workspace."""
    start = _workspace_path(arguments.get("path", "."))
    if start.exists() and not start.is_dir():
        raise ValueError("Audit path must be a workspace directory")
    if not start.exists():
        return {"path": str(start.relative_to(WORKSPACE)), "status": "passed",
                "files_scanned": 0, "diagnostics": [], "read_only": True}
    candidates: list[Path] = []
    for directory, dirs, names in __import__("os").walk(start, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(name for name in dirs
                         if not name.startswith(".") and not (base / name).is_symlink())
        for name in sorted(names):
            candidate = base / name
            if (candidate.suffix.lower() in {".json", ".js", ".mjs"}
                    and not candidate.is_symlink() and candidate.is_file()):
                candidates.append(candidate)
                if len(candidates) > 100:
                    raise ValueError("Web source audit is limited to 100 files per request")
    node = shutil.which("node")
    diagnostics: list[dict[str, Any]] = []
    total_bytes = 0
    js_files: list[Path] = []
    for path in candidates:
        size = path.stat().st_size
        if size > MAX_READ_BYTES:
            diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                "severity": "error", "code": "file_too_large",
                                "message": "File exceeds the 256 KB per-file audit limit"})
            continue
        total_bytes += size
        if total_bytes > 2 * 1024 * 1024:
            raise ValueError("Web source audit exceeds the 2 MB total source limit")
        try:
            source = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                "severity": "error", "code": "invalid_utf8",
                                "message": "Source is not valid UTF-8"})
            continue
        if path.suffix.lower() == ".json":
            try:
                json.loads(source)
            except json.JSONDecodeError as exc:
                diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                    "severity": "error", "code": "json_syntax_error",
                                    "line": exc.lineno, "column": exc.colno,
                                    "message": exc.msg})
        else:
            js_files.append(path)
    js_status = "not_checked"
    if js_files and node is None:
        js_status = "blocked_node_unavailable"
        for path in js_files:
            diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                "severity": "warning", "code": "node_unavailable",
                                "message": "JavaScript syntax was not checked because Node.js is unavailable"})
    elif js_files:
        js_status = "checked"
        for path in js_files:
            try:
                result = subprocess.run([node, "--check", str(path)],
                                        cwd=WORKSPACE, capture_output=True,
                                        text=True, timeout=15, check=False)
            except subprocess.TimeoutExpired:
                diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                    "severity": "error", "code": "javascript_check_timeout",
                                    "message": "Node syntax check timed out after 15 seconds"})
                continue
            if result.returncode != 0:
                output = (result.stderr or result.stdout).strip().splitlines()
                diagnostics.append({"path": str(path.relative_to(WORKSPACE)),
                                    "severity": "error", "code": "javascript_syntax_error",
                                    "message": "\n".join(output[-5:])[:1000]})
    failed = any(item["severity"] == "error" for item in diagnostics)
    return {"path": str(start.relative_to(WORKSPACE)),
            "status": "failed" if failed else ("blocked" if js_status == "blocked_node_unavailable" else "passed"),
            "files_scanned": len(candidates), "diagnostic_count": len(diagnostics),
            "javascript_status": js_status, "node_available": node is not None,
            "diagnostics": diagnostics, "read_only": True,
            "scope": "JSON parsing and JavaScript syntax only; no files changed or executed"}

def list_uploaded_files(_arguments: dict[str, Any]) -> dict[str, Any]:
    items = storage.list_files()[:50]
    return {"count": len(items), "files": items}


def _uploaded_file(arguments: dict[str, Any], allowed_suffixes: set[str]) -> tuple[dict[str, Any], Path]:
    file_id = arguments.get("file_id")
    if not isinstance(file_id, str) or not file_id.strip():
        raise ValueError("A valid file_id is required")
    metadata = storage.get_file(file_id)
    filename = str(metadata.get("filename", ""))
    if Path(filename).suffix.lower() not in allowed_suffixes:
        raise ValueError("This file type is not supported by the requested reader")
    path = file_storage.file_path(file_id)
    if path.stat().st_size > 15 * 1024 * 1024:
        raise ValueError("File exceeds the 15 MB analysis limit")
    return metadata, path


def read_uploaded_text(arguments: dict[str, Any]) -> dict[str, Any]:
    metadata, path = _uploaded_file(arguments, {".txt", ".md", ".csv", ".json", ".log"})
    if path.stat().st_size > MAX_READ_BYTES:
        raise ValueError("Text file exceeds the 256 KB read limit")
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Uploaded text file is not valid UTF-8") from exc
    return {"file_id": metadata["id"], "filename": metadata["filename"], "content": content}


def read_uploaded_pdf(arguments: dict[str, Any]) -> dict[str, Any]:
    metadata, path = _uploaded_file(arguments, {".pdf"})
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path), strict=False)
        if len(reader.pages) > 40:
            raise ValueError("PDF exceeds the 40-page analysis limit")
        pages = [page.extract_text() or "" for page in reader.pages]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Could not parse this PDF file") from exc
    text = "\n\n".join(pages).strip()[:300_000]
    return {"file_id": metadata["id"], "filename": metadata["filename"],
            "page_count": len(pages), "text_extracted": bool(text), "text": text,
            "needs_ocr": not bool(text)}


def ocr_uploaded_image(arguments: dict[str, Any]) -> dict[str, Any]:
    metadata, path = _uploaded_file(arguments, {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"})
    if shutil.which("tesseract") is None:
        raise ValueError("Tesseract OCR is not installed")
    languages = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10)
    if "ara" not in languages.stdout.split():
        raise ValueError("Arabic OCR language data is not installed")
    result = subprocess.run(
        ["tesseract", str(path), "stdout", "-l", "ara+eng", "--psm", "6"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        raise ValueError("Tesseract could not process this image")
    return {"file_id": metadata["id"], "filename": metadata["filename"],
            "text": result.stdout[:100_000], "engine": "tesseract-ara-eng"}



def ocr_uploaded_pdf(arguments: dict[str, Any]) -> dict[str, Any]:
    metadata, path = _uploaded_file(arguments, {".pdf"})
    if shutil.which("mutool") is None or shutil.which("tesseract") is None:
        raise ValueError("PDF rendering or Tesseract OCR is not installed")
    languages = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10)
    if "ara" not in languages.stdout.split():
        raise ValueError("Arabic OCR language data is not installed")
    from pypdf import PdfReader
    try:
        page_count = len(PdfReader(str(path), strict=False).pages)
    except Exception as exc:
        raise ValueError("Could not parse this PDF file") from exc
    if page_count < 1 or page_count > 10:
        raise ValueError("Scanned PDF OCR is limited to 1–10 pages per request")
    extracted_pages = []
    with tempfile.TemporaryDirectory(prefix="safwat-pdf-ocr-") as temp_dir:
        for page_number in range(1, page_count + 1):
            image_path = Path(temp_dir) / f"page-{page_number:02d}.png"
            rendered = subprocess.run(
                ["mutool", "draw", "-q", "-r", "160", "-o", str(image_path), "-F", "png",
                 str(path), str(page_number)],
                capture_output=True, text=True, timeout=45, check=False,
            )
            if rendered.returncode != 0 or not image_path.is_file():
                raise ValueError(f"Could not render PDF page {page_number}")
            recognized = subprocess.run(
                ["tesseract", str(image_path), "stdout", "-l", "ara+eng", "--psm", "6"],
                capture_output=True, text=True, timeout=90, check=False,
            )
            if recognized.returncode != 0:
                raise ValueError(f"OCR failed on PDF page {page_number}")
            extracted_pages.append(f"[الصفحة {page_number}]\n{recognized.stdout.strip()}")
    return {"file_id": metadata["id"], "filename": metadata["filename"],
            "page_count": page_count, "pages_ocrd": len(extracted_pages),
            "text": "\n\n".join(extracted_pages)[:100_000],
            "engine": "mutool+tesseract-ara-eng"}


def repository_status(_arguments: dict[str, Any]) -> dict[str, Any]:
    result = subprocess.run(
        ["git", "status", "--short", "--branch"], cwd=REPOSITORY,
        capture_output=True, text=True, timeout=10, check=False,
    )
    return {"exit_code": result.returncode, "output": (result.stdout + result.stderr)[:12000]}


def run_repository_tests(_arguments: dict[str, Any]) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"], cwd=REPOSITORY,
        capture_output=True, text=True, timeout=120, check=False,
    )
    return {"exit_code": result.returncode, "passed": result.returncode == 0,
            "output": (result.stdout + result.stderr)[-16000:]}


def system_info(_arguments: dict[str, Any]) -> dict[str, Any]:
    disk = shutil.disk_usage(Path.home())
    memory: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                memory[key] = int(value.strip().split()[0]) * 1024
    except (OSError, ValueError):
        pass
    return {
        "platform": platform.platform(), "architecture": platform.machine(),
        "python": platform.python_version(),
        "disk_total_bytes": disk.total, "disk_free_bytes": disk.free,
        "memory_bytes": memory,
    }


# Explicit, read-only access to the user's selected Alfaeq Yemen repository.
ALFAEQ_REPOSITORY = Path.home() / "alfaeq_yemen_new"

def _alfaeq_path(value: str = ".") -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Invalid Alfaeq project path")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Alfaeq paths must stay inside the selected project")
    root = ALFAEQ_REPOSITORY.resolve(strict=True)
    candidate = root / relative
    current = root
    for part in relative.parts:
        if part in {"", "."}:
            continue
        current = current / part
        if current.is_symlink():
            raise ValueError("Symlinks are not allowed in Alfaeq inspection")
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root):
        raise ValueError("Alfaeq path escapes the selected project")
    return resolved

def alfaeq_list(arguments: dict[str, Any]) -> dict[str, Any]:
    root = _alfaeq_path(arguments.get("path", "."))
    if not root.is_dir():
        raise ValueError("Alfaeq path is not a directory")
    items = []
    for item in sorted(root.iterdir(), key=lambda entry: entry.name.lower())[:100]:
        if item.is_symlink():
            kind, size = "symlink-blocked", None
        elif item.is_dir():
            kind, size = "directory", None
        elif item.is_file():
            kind, size = "file", item.stat().st_size
        else:
            kind, size = "other", None
        items.append({"name": item.name, "type": kind, "size_bytes": size})
    return {"project": "الفائق يمن التجاري", "path": str(root.relative_to(ALFAEQ_REPOSITORY.resolve())), "items": items}

def alfaeq_read(arguments: dict[str, Any]) -> dict[str, Any]:
    path = _alfaeq_path(arguments.get("path", ""))
    if not path.is_file() or path.is_symlink():
        raise ValueError("Alfaeq file does not exist or is not a regular file")
    size = path.stat().st_size
    if size > MAX_READ_BYTES:
        raise ValueError("Alfaeq file exceeds the 256 KB read limit")
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Only UTF-8 text files can be read") from exc
    return {"project": "الفائق يمن التجاري", "path": str(path.relative_to(ALFAEQ_REPOSITORY.resolve())), "size_bytes": size, "content": content}

def alfaeq_audit(_arguments: dict[str, Any]) -> dict[str, Any]:
    """Static, read-only audit of the selected Flutter app and its prerequisites."""
    root = ALFAEQ_REPOSITORY.resolve(strict=True)
    pubspec = root / "pubspec.yaml"
    if not pubspec.is_file():
        raise ValueError("Selected repository has no root pubspec.yaml")
    pubspec_text = pubspec.read_text(encoding="utf-8")
    declared = set()
    in_dependencies = False
    for line in pubspec_text.splitlines():
        if line.strip() == "dependencies:":
            in_dependencies = True
            continue
        if in_dependencies and line and not line.startswith(" "):
            break
        if in_dependencies and line.startswith("  ") and not line.startswith("    "):
            name = line.strip().split(":", 1)[0]
            if name and name != "flutter":
                declared.add(name)
    imports = set()
    dart_files = list((root / "lib").rglob("*.dart")) if (root / "lib").is_dir() else []
    for source in dart_files:
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        imports.update(re.findall(r"package:([a-zA-Z0-9_]+)/", text))
    sdk_imports = {"flutter"}
    missing_dependencies = sorted(imports - declared - sdk_imports)
    android = root / "android"
    missing_android = []
    if not (android / "app/src/main/AndroidManifest.xml").is_file():
        missing_android.append("app/src/main/AndroidManifest.xml")
    if not any((android / name).is_file() for name in ("app/build.gradle", "app/build.gradle.kts")):
        missing_android.append("app/build.gradle or app/build.gradle.kts")
    if not any((android / name).is_file() for name in ("settings.gradle", "settings.gradle.kts")):
        missing_android.append("settings.gradle or settings.gradle.kts")
    if not (android / "gradlew").is_file():
        missing_android.append("gradlew")
    firebase_files = list((root / "lib").rglob("*firebase*")) if (root / "lib").is_dir() else []
    firebase_placeholder = any("YOUR_FIREBASE_PROJECT_ID" in p.read_text(encoding="utf-8", errors="ignore") for p in [root / ".firebaserc"] if p.is_file())
    firebase_unconfigured = firebase_placeholder or any("isConfigured => false" in p.read_text(encoding="utf-8", errors="ignore") for p in firebase_files if p.is_file())
    test_dir = root / "test"
    tests_count = len(list(test_dir.rglob("*_test.dart"))) if test_dir.is_dir() else 0
    git = subprocess.run(["git", "status", "--short", "--branch"], cwd=root, capture_output=True, text=True, timeout=10, check=False)
    issues = []
    if missing_dependencies:
        issues.append({"severity": "high", "code": "missing_pub_dependencies", "items": missing_dependencies})
    if missing_android:
        issues.append({"severity": "high", "code": "incomplete_android_platform", "missing": missing_android})
    if firebase_unconfigured:
        issues.append({"severity": "high", "code": "firebase_not_configured"})
    if tests_count == 0:
        issues.append({"severity": "medium", "code": "no_flutter_tests"})
    if shutil.which("flutter") is None:
        issues.append({"severity": "medium", "code": "flutter_sdk_not_installed_on_device"})
    return {
        "project": "الفائق يمن التجاري", "repository": str(root),
        "dart_files": len(dart_files), "declared_dependencies": sorted(declared),
        "imported_packages": sorted(imports), "missing_dependencies": missing_dependencies,
        "android_platform_missing_files": missing_android, "firebase_unconfigured": firebase_unconfigured,
        "flutter_tests": tests_count, "flutter_available": shutil.which("flutter") is not None,
        "git_status": (git.stdout + git.stderr)[:12000], "issues": issues,
        "read_only": True,
    }


def alfaeq_verify(_arguments: dict[str, Any]) -> dict[str, Any]:
    """Run only fixed, non-mutating Flutter checks; never installs dependencies."""
    root = ALFAEQ_REPOSITORY.resolve(strict=True)
    if not (root / "pubspec.yaml").is_file():
        raise ValueError("Selected repository has no root pubspec.yaml")
    flutter = shutil.which("flutter")
    if flutter is None:
        return {"project": "الفائق يمن التجاري", "status": "blocked",
                "reason": "Flutter SDK is not installed or not available on PATH",
                "commands": ["flutter analyze --no-pub", "flutter test --no-pub"],
                "read_only": True}
    outcomes = []
    for command in ([flutter, "analyze", "--no-pub"], [flutter, "test", "--no-pub"]):
        try:
            result = subprocess.run(command, cwd=root, capture_output=True, text=True,
                                    timeout=300, check=False)
            outcomes.append({"command": " ".join(command[1:]), "exit_code": result.returncode,
                             "passed": result.returncode == 0,
                             "output": (result.stdout + result.stderr)[-12000:]})
        except subprocess.TimeoutExpired:
            outcomes.append({"command": " ".join(command[1:]), "passed": False,
                             "timed_out": True, "output": "Timed out after 300 seconds"})
    return {"project": "الفائق يمن التجاري", "status": "passed" if all(x.get("passed") for x in outcomes) else "failed",
            "checks": outcomes, "read_only": True}


def alfaeq_status(_arguments: dict[str, Any]) -> dict[str, Any]:
    if not (ALFAEQ_REPOSITORY / ".git").exists():
        raise ValueError("Selected Alfaeq repository is not a Git checkout")
    result = subprocess.run(
        ["git", "status", "--short", "--branch"], cwd=ALFAEQ_REPOSITORY,
        capture_output=True, text=True, timeout=10, check=False,
    )
    return {"project": "الفائق يمن التجاري", "exit_code": result.returncode,
            "output": (result.stdout + result.stderr)[:12000]}


TOOLS = {
    "workspace.list": list_workspace,
    "workspace.read": read_workspace,
    "workspace.write": write_workspace,
    "workspace.propose_edit": propose_workspace_edit,
    "workspace.propose_fix": propose_workspace_fix,
    "workspace.audit_python": audit_workspace_python,
    "workspace.audit_web": audit_workspace_web_sources,
    "repository.status": repository_status,
    "repository.tests": run_repository_tests,
    "alfaeq.list": alfaeq_list,
    "alfaeq.read": alfaeq_read,
    "alfaeq.status": alfaeq_status,
    "alfaeq.audit": alfaeq_audit,
    "alfaeq.verify": alfaeq_verify,
    "system.info": system_info,
    "files.list": list_uploaded_files,
    "files.read_text": read_uploaded_text,
    "files.read_pdf": read_uploaded_pdf,
    "files.ocr_image": ocr_uploaded_image,
    "files.ocr_pdf": ocr_uploaded_pdf,
}

TOOL_DESCRIPTIONS = [
    {"name": "workspace.list", "description": "List files inside the isolated SAFWAT workspace", "arguments": {"path": "optional relative directory"}},
    {"name": "workspace.read", "description": "Read a UTF-8 text file inside the isolated workspace", "arguments": {"path": "relative file path"}},
    {"name": "workspace.write", "description": "Create a new UTF-8 text file inside the isolated workspace; never overwrites", "arguments": {"path": "relative file path", "content": "text content"}},
    {"name": "workspace.propose_edit", "description": "Stage a full UTF-8 text replacement of an existing workspace file; target remains unchanged until explicit approval", "arguments": {"path": "relative existing file path", "content": "complete proposed replacement"}},
    {"name": "workspace.propose_fix", "description": "Ask the local model to repair one diagnosed Python, JSON, or JavaScript file; stages a validated proposal only and never applies it", "arguments": {"path": "relative existing file path", "diagnostic": "diagnostic details"}},
    {"name": "workspace.audit_python", "description": "Read-only bounded Python syntax and compile audit inside the isolated workspace", "arguments": {"path": "optional relative workspace directory"}},
    {"name": "workspace.audit_web", "description": "Read-only bounded JSON parsing and JavaScript syntax audit inside the isolated workspace; Node is required for JavaScript", "arguments": {"path": "optional relative workspace directory"}},
    {"name": "repository.status", "description": "Read Git status for the SAFWAT repository", "arguments": {}},
    {"name": "repository.tests", "description": "Run the fixed pytest suite for the SAFWAT repository", "arguments": {}},
    {"name": "alfaeq.list", "description": "Read-only list files in the selected Alfaeq Yemen commercial app repository", "arguments": {"path": "optional relative directory"}},
    {"name": "alfaeq.read", "description": "Read a UTF-8 text file in the selected Alfaeq Yemen repository; read-only", "arguments": {"path": "relative file path"}},
    {"name": "alfaeq.status", "description": "Read Git status of the selected Alfaeq Yemen repository", "arguments": {}},
    {"name": "alfaeq.audit", "description": "Run a read-only static audit of Flutter dependencies, Android files, Firebase setup, tests, and local toolchain", "arguments": {}},
    {"name": "alfaeq.verify", "description": "Run fixed Flutter analyze and test checks without fetching packages or modifying project dependencies", "arguments": {}},
    {"name": "system.info", "description": "Read non-sensitive device and resource information", "arguments": {}},
    {"name": "files.list", "description": "List metadata for uploaded local files", "arguments": {}},
    {"name": "files.read_text", "description": "Read an uploaded UTF-8 text file by file_id", "arguments": {"file_id": "uploaded file ID"}},
    {"name": "files.read_pdf", "description": "Extract selectable text from an uploaded PDF by file_id; scanned PDFs need OCR", "arguments": {"file_id": "uploaded PDF ID"}},
    {"name": "files.ocr_image", "description": "Run Arabic and English OCR on an uploaded image by file_id", "arguments": {"file_id": "uploaded image ID"}},
    {"name": "files.ocr_pdf", "description": "Render and OCR a scanned PDF of up to 10 pages in Arabic and English", "arguments": {"file_id": "uploaded PDF ID"}},
]


def run_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    tool = TOOLS.get(name)
    if tool is None:
        raise ValueError("Tool is not registered")
    if not isinstance(arguments or {}, dict):
        raise ValueError("Tool arguments must be an object")
    return tool(arguments or {})
