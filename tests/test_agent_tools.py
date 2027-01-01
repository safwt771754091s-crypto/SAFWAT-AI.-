import pytest
from pathlib import Path

from backend.app import agent_tools, agent_runtime, model_gateway


def test_workspace_write_read_and_no_overwrite(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_tools, "WORKSPACE", tmp_path)
    created = agent_tools.run_tool("workspace.write", {"path": "notes/hello.txt", "content": "مرحبا"})
    assert created["created"] is True
    read = agent_tools.run_tool("workspace.read", {"path": "notes/hello.txt"})
    assert read["content"] == "مرحبا"
    with pytest.raises(ValueError, match="never overwritten"):
        agent_tools.run_tool("workspace.write", {"path": "notes/hello.txt", "content": "بديل"})


def test_workspace_rejects_path_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_tools, "WORKSPACE", tmp_path / "workspace")
    with pytest.raises(ValueError, match="inside the workspace"):
        agent_tools.run_tool("workspace.read", {"path": "../private.txt"})


def test_workspace_rejects_symlinks(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    (workspace / "shortcut.txt").symlink_to(outside)
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="symlinks"):
        agent_tools.run_tool("workspace.read", {"path": "shortcut.txt"})


def test_agent_executes_only_registered_tool(monkeypatch):
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":"system.info","arguments":{}}', "model": "test"
    })
    monkeypatch.setitem(agent_tools.TOOLS, "system.info", lambda _args: {"safe": True})
    result = agent_runtime.execute("اعرض معلومات الجهاز")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "system.info"
    assert result["result"] == {"safe": True}


def test_agent_rejects_unknown_tool(monkeypatch):
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":"shell.exec","arguments":{"command":"rm -rf /"}}', "model": "test"
    })
    result = agent_runtime.execute("نفذ الأمر")
    assert result["tool_rejected"] is True
    assert result["kind"] == "assistant"


def test_uploaded_text_reader_uses_registered_file_id(monkeypatch, tmp_path):
    from backend.app import file_storage, storage
    path = tmp_path / "uploaded-id"
    path.write_text("محتوى الملف", encoding="utf-8")
    monkeypatch.setattr(storage, "get_file", lambda _file_id: {
        "id": "abc", "filename": "notes.txt", "size_bytes": path.stat().st_size
    })
    monkeypatch.setattr(file_storage, "file_path", lambda _file_id: path)
    result = agent_tools.run_tool("files.read_text", {"file_id": "abc"})
    assert result["content"] == "محتوى الملف"


def test_uploaded_pdf_reader_flags_scanned_pdf(monkeypatch, tmp_path):
    from pypdf import PdfWriter
    from backend.app import file_storage, storage
    path = tmp_path / "uploaded-pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    with path.open("wb") as output:
        writer.write(output)
    monkeypatch.setattr(storage, "get_file", lambda _file_id: {
        "id": "pdf-1", "filename": "scan.pdf", "size_bytes": path.stat().st_size
    })
    monkeypatch.setattr(file_storage, "file_path", lambda _file_id: path)
    result = agent_tools.run_tool("files.read_pdf", {"file_id": "pdf-1"})
    assert result["page_count"] == 1
    assert result["text_extracted"] is False
    assert result["needs_ocr"] is True


def test_uploaded_image_ocr_uses_arabic_and_english(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from backend.app import file_storage, storage
    path = tmp_path / "image-id"
    path.write_bytes(b"fake-image")
    monkeypatch.setattr(storage, "get_file", lambda _file_id: {
        "id": "img-1", "filename": "scan.png", "size_bytes": path.stat().st_size
    })
    monkeypatch.setattr(file_storage, "file_path", lambda _file_id: path)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: "/usr/bin/tesseract")
    calls = []
    def fake_run(args, **_kwargs):
        calls.append(args)
        if "--list-langs" in args:
            return SimpleNamespace(stdout="ara\neng\n", stderr="", returncode=0)
        return SimpleNamespace(stdout="نص عربي", stderr="", returncode=0)
    monkeypatch.setattr(agent_tools.subprocess, "run", fake_run)
    result = agent_tools.run_tool("files.ocr_image", {"file_id": "img-1"})
    assert result["text"] == "نص عربي"
    assert calls[1][calls[1].index("-l") + 1] == "ara+eng"


def test_scanned_pdf_ocr_renders_and_reads_each_page(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from pypdf import PdfWriter
    from backend.app import file_storage, storage
    path = tmp_path / "uploaded-pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    with path.open("wb") as output:
        writer.write(output)
    monkeypatch.setattr(storage, "get_file", lambda _file_id: {
        "id": "pdf-ocr", "filename": "scan.pdf", "size_bytes": path.stat().st_size
    })
    monkeypatch.setattr(file_storage, "file_path", lambda _file_id: path)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: "/usr/bin/tool")
    def fake_run(args, **_kwargs):
        if args[0] == "tesseract" and "--list-langs" in args:
            return SimpleNamespace(stdout="ara\neng\n", stderr="", returncode=0)
        if args[0] == "mutool":
            output = Path(args[args.index("-o") + 1])
            output.write_bytes(b"png")
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        return SimpleNamespace(stdout="نص من الصورة", stderr="", returncode=0)
    monkeypatch.setattr(agent_tools.subprocess, "run", fake_run)
    result = agent_tools.run_tool("files.ocr_pdf", {"file_id": "pdf-ocr"})
    assert result["pages_ocrd"] == 1
    assert "نص من الصورة" in result["text"]


def test_explicit_device_info_command_uses_registered_tool_without_llm(monkeypatch):
    monkeypatch.setitem(agent_tools.TOOLS, "system.info", lambda _args: {"safe": True})
    def no_model(*_args, **_kwargs):
        raise AssertionError("Explicit safe command should not need the LLM")
    monkeypatch.setattr(model_gateway, "chat", no_model)
    result = agent_runtime.execute("اعرض معلومات الجهاز")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "system.info"
    assert result["result"] == {"safe": True}
    assert result["model"] == "deterministic-router"


def test_negated_command_does_not_run_tool(monkeypatch):
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":null,"answer":"لن أنفذ"}', "model": "test"
    })
    result = agent_runtime.execute("لا تشغل الاختبارات الآن")
    assert result["kind"] == "assistant"
    assert "لن أنفذ" in result["answer"]


@pytest.mark.parametrize("message", [
    "من فضلك لا تشغل اختبارات المشروع الآن",
    "أرجوك لا تشغّل اختبارات المشروع",
    "لا تفحص أخطاء الكود حالياً",
    "تجنب تشغيل اختبارات المشروع",
])
def test_negated_action_anywhere_in_request_never_runs_a_tool(monkeypatch, message):
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)))
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":null,"answer":"لن أنفذ أي إجراء"}', "model": "test"
    })
    result = agent_runtime.execute(message)
    assert result["kind"] == "assistant"
    assert result["answer"] == "لن أنفذ أي إجراء"
    assert calls == []


def test_agent_requires_approval_before_workspace_write(monkeypatch):
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":"workspace.write","arguments":{"path":"new.txt","content":"data"}}',
        "model": "test",
    })
    def must_not_run(*_args, **_kwargs):
        raise AssertionError("workspace.write must wait for explicit approval")
    monkeypatch.setattr(agent_tools, "run_tool", must_not_run)
    result = agent_runtime.execute("أنشئ ملفاً جديداً")
    assert result["kind"] == "approval_required"
    assert result["tool"] == "workspace.write"


def test_alfaeq_read_only_tools_are_confined_to_selected_repository(monkeypatch, tmp_path):
    project = tmp_path / "alfaeq_yemen_new"
    (project / "lib").mkdir(parents=True)
    (project / "lib" / "main.dart").write_text("void main() {}", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "ALFAEQ_REPOSITORY", project)

    listing = agent_tools.run_tool("alfaeq.list", {"path": "lib"})
    assert listing["project"] == "الفائق يمن التجاري"
    assert listing["items"][0]["name"] == "main.dart"
    read = agent_tools.run_tool("alfaeq.read", {"path": "lib/main.dart"})
    assert read["content"] == "void main() {}"
    with pytest.raises(ValueError, match="inside the selected project"):
        agent_tools.run_tool("alfaeq.read", {"path": "../private.txt"})


def test_alfaeq_read_rejects_symlink_escape(monkeypatch, tmp_path):
    project = tmp_path / "alfaeq_yemen_new"
    project.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("private", encoding="utf-8")
    (project / "shortcut.txt").symlink_to(outside)
    monkeypatch.setattr(agent_tools, "ALFAEQ_REPOSITORY", project)
    with pytest.raises(ValueError, match="Symlinks"):
        agent_tools.run_tool("alfaeq.read", {"path": "shortcut.txt"})


def test_explicit_alfaeq_inspection_routes_to_read_only_tool(monkeypatch):
    calls = []
    monkeypatch.setitem(agent_tools.TOOLS, "alfaeq.list", lambda args: calls.append(args) or {"ok": True})
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must use deterministic router")))
    result = agent_runtime.execute("افحص مشروع الفائق يمن")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "alfaeq.list"
    assert calls == [{"path": "."}]


def test_alfaeq_audit_detects_missing_dependencies_and_unconfigured_firebase(monkeypatch, tmp_path):
    project = tmp_path / "alfaeq_yemen_new"
    (project / "lib").mkdir(parents=True)
    (project / "android").mkdir()
    (project / "test").mkdir()
    (project / "pubspec.yaml").write_text("name: demo\ndependencies:\n  flutter:\n    sdk: flutter\n  firebase_core: ^1.0.0\n", encoding="utf-8")
    (project / "lib" / "main.dart").write_text("import 'package:flutter/material.dart';\nimport 'package:easy_localization/easy_localization.dart';", encoding="utf-8")
    (project / ".firebaserc").write_text('{"projects":{"default":"YOUR_FIREBASE_PROJECT_ID"}}', encoding="utf-8")
    monkeypatch.setattr(agent_tools, "ALFAEQ_REPOSITORY", project)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: None)
    report = agent_tools.run_tool("alfaeq.audit", {})
    assert report["missing_dependencies"] == ["easy_localization"]
    assert report["firebase_unconfigured"] is True
    assert report["flutter_available"] is False
    assert report["android_platform_missing_files"] == [
        "app/src/main/AndroidManifest.xml", "app/build.gradle or app/build.gradle.kts",
        "settings.gradle or settings.gradle.kts", "gradlew"
    ]
    assert report["read_only"] is True


def test_arabic_agent_routes_repository_tests_to_fixed_tool(monkeypatch):
    from backend.app import agent_runtime
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)) or {"passed": True})
    result = agent_runtime.execute("شغّل اختبارات المشروع")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "repository.tests"
    assert calls == [("repository.tests", {})]


def test_arabic_agent_routes_workspace_listing_to_read_only_tool(monkeypatch):
    from backend.app import agent_runtime
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)) or {"items": []})
    result = agent_runtime.execute("اعرض ملفات مساحة العمل")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "workspace.list"
    assert calls == [("workspace.list", {"path": "."})]


def test_agent_does_not_invent_or_execute_unknown_tool(monkeypatch):
    from backend.app import agent_runtime
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": '{"tool":"system.shell","arguments":{"command":"id"}}',
        "model": "test",
    })
    def must_not_run(*_args, **_kwargs):
        raise AssertionError("unknown tool must never run")
    monkeypatch.setattr(agent_tools, "run_tool", must_not_run)
    result = agent_runtime.execute("نفّذ هذا الإجراء")
    assert result["kind"] == "assistant"
    assert result["tool_rejected"] is True


def test_alfaeq_verify_reports_blocked_when_flutter_is_missing(monkeypatch, tmp_path):
    project = tmp_path / "alfaeq_yemen_new"
    project.mkdir()
    (project / "pubspec.yaml").write_text("name: demo\\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "ALFAEQ_REPOSITORY", project)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: None)
    result = agent_tools.run_tool("alfaeq.verify", {})
    assert result["status"] == "blocked"
    assert result["read_only"] is True
    assert result["commands"] == ["flutter analyze --no-pub", "flutter test --no-pub"]


def test_alfaeq_verify_runs_only_fixed_flutter_checks(monkeypatch, tmp_path):
    from types import SimpleNamespace
    project = tmp_path / "alfaeq_yemen_new"
    project.mkdir()
    (project / "pubspec.yaml").write_text("name: demo\\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "ALFAEQ_REPOSITORY", project)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: "/flutter/bin/flutter")
    calls = []
    monkeypatch.setattr(agent_tools.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)) or SimpleNamespace(returncode=0, stdout="ok", stderr=""))
    result = agent_tools.run_tool("alfaeq.verify", {})
    assert result["status"] == "passed"
    assert [call[0][1:] for call in calls] == [["analyze", "--no-pub"], ["test", "--no-pub"]]
    assert all(call[1]["cwd"] == project.resolve() for call in calls)


def test_arabic_agent_routes_alfaeq_verification_to_fixed_tool(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)) or {"status": "blocked"})
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must use deterministic router")))
    result = agent_runtime.execute("اختبر الفائق")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "alfaeq.verify"
    assert calls == [("alfaeq.verify", {})]


def test_workspace_edit_proposal_does_not_modify_target_and_approval_creates_backup(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "notes.txt"
    target.write_text("original", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    proposal = agent_tools.run_tool("workspace.propose_edit", {
        "path": "notes.txt", "content": "revised"
    })
    assert proposal["status"] == "pending_approval"
    assert proposal["target_modified"] is False
    assert target.read_text(encoding="utf-8") == "original"
    applied = agent_tools.approve_workspace_edit(proposal["proposal_id"])
    assert applied["applied"] is True
    assert target.read_text(encoding="utf-8") == "revised"
    assert (workspace / applied["backup"]).read_text(encoding="utf-8") == "original"
    with pytest.raises(ValueError, match="not pending"):
        agent_tools.approve_workspace_edit(proposal["proposal_id"])


def test_workspace_edit_rejects_stale_source_without_modifying_target(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "notes.txt"
    target.write_text("original", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    proposal = agent_tools.propose_workspace_edit({"path": "notes.txt", "content": "revised"})
    target.write_text("changed by user", encoding="utf-8")
    with pytest.raises(ValueError, match="Source changed"):
        agent_tools.approve_workspace_edit(proposal["proposal_id"])
    assert target.read_text(encoding="utf-8") == "changed by user"


def test_workspace_edit_rejects_path_traversal(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="inside the workspace"):
        agent_tools.propose_workspace_edit({"path": "../outside.txt", "content": "x"})


def test_workspace_edit_proposal_returns_bounded_diff_preview(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("before\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    proposal = agent_tools.propose_workspace_edit({"path": "notes.txt", "content": "after\n"})
    assert "--- a/notes.txt" in proposal["diff_preview"]
    assert "+++ b/notes.txt" in proposal["diff_preview"]
    assert "-before" in proposal["diff_preview"]
    assert "+after" in proposal["diff_preview"]
    assert len(proposal["diff_preview"]) <= 16040


def test_workspace_edit_rejects_symlink_target(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    (workspace / "linked.txt").symlink_to(outside)
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="symlinks"):
        agent_tools.propose_workspace_edit({"path": "linked.txt", "content": "changed"})
    assert outside.read_text(encoding="utf-8") == "keep"


def test_workspace_python_audit_reports_precise_syntax_location(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "valid.py").write_text("value = 3\n", encoding="utf-8")
    (workspace / "broken.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    report = agent_tools.run_tool("workspace.audit_python", {})
    assert report["status"] == "failed"
    assert report["files_scanned"] == 2
    issue = next(item for item in report["diagnostics"] if item["path"] == "broken.py")
    assert issue["code"] == "python_syntax_error"
    assert issue["line"] == 1
    assert issue["column"] is not None
    assert report["read_only"] is True
    assert (workspace / "broken.py").read_text(encoding="utf-8").startswith("def broken(")


def test_workspace_python_audit_rejects_path_traversal_and_symlink(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.py").write_text("pass\n", encoding="utf-8")
    (workspace / "linked").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="inside the workspace"):
        agent_tools.audit_workspace_python({"path": "../outside"})
    report = agent_tools.audit_workspace_python({})
    assert report["files_scanned"] == 0


def test_workspace_python_audit_enforces_file_count_limit(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for index in range(101):
        (workspace / f"file_{index:03}.py").write_text("pass\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="100 files"):
        agent_tools.audit_workspace_python({})


def test_workspace_python_audit_reports_invalid_source_without_crashing(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "null_byte.py").write_bytes(b"print('ok')\x00\n")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    report = agent_tools.audit_workspace_python({})
    assert report["status"] == "failed"
    assert report["diagnostics"][0]["code"] == "python_syntax_error"


def test_arabic_agent_routes_python_audit_to_workspace_tool(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args: calls.append((name, args)) or {"status": "passed"})
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("deterministic route expected")))
    result = agent_runtime.execute("افحص أخطاء الكود")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "workspace.audit_python"
    assert calls == [("workspace.audit_python", {"path": "."})]


def test_workspace_python_edit_proposal_rejects_syntax_error_before_staging(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    target.write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="syntax error at line 1"):
        agent_tools.propose_workspace_edit({"path": "module.py", "content": "def broken(:\n"})
    assert target.read_text(encoding="utf-8") == "value = 1\n"
    approval_dir = workspace / ".approvals"
    assert not approval_dir.exists() or not list(approval_dir.iterdir())


def test_workspace_python_approval_revalidates_staged_content_before_apply(monkeypatch, tmp_path):
    import hashlib
    import json
    from uuid import uuid4
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    original = "value = 1\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    proposal_id = str(uuid4())
    approval_dir = workspace / ".approvals"
    approval_dir.mkdir()
    invalid = "def broken(:\n"
    (approval_dir / f"{proposal_id}.json").write_text(json.dumps({
        "id": proposal_id, "path": "module.py", "source_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "content": invalid, "proposed_sha256": hashlib.sha256(invalid.encode()).hexdigest(),
        "status": "pending"
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="pre-apply validation"):
        agent_tools.approve_workspace_edit(proposal_id)
    assert target.read_text(encoding="utf-8") == original
    assert not (workspace / ".backups" / f"{proposal_id}.bak").exists()


def test_approved_python_edit_returns_post_apply_validation(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    target.write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    proposal = agent_tools.propose_workspace_edit({"path": "module.py", "content": "value = 2\n"})
    result = agent_tools.approve_workspace_edit(proposal["proposal_id"])
    assert result["applied"] is True
    assert result["post_apply_validation"] == {"type": "python_syntax", "passed": True}
    assert target.read_text(encoding="utf-8") == "value = 2\n"


def test_workspace_web_audit_checks_json_and_javascript_without_execution(monkeypatch, tmp_path):
    from types import SimpleNamespace
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "good.json").write_text('{"ok": true}', encoding="utf-8")
    (workspace / "bad.json").write_text('{"ok": }', encoding="utf-8")
    (workspace / "app.js").write_text("const answer = 42;\\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda name: "/usr/bin/node" if name == "node" else None)
    calls = []
    monkeypatch.setattr(agent_tools.subprocess, "run", lambda args, **kwargs:
                        calls.append((args, kwargs)) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    report = agent_tools.run_tool("workspace.audit_web", {})
    assert report["status"] == "failed"
    assert report["files_scanned"] == 3
    assert any(item["code"] == "json_syntax_error" for item in report["diagnostics"])
    assert calls and calls[0][0][1] == "--check"
    assert report["read_only"] is True
    assert (workspace / "app.js").read_text(encoding="utf-8") == "const answer = 42;\\n"


def test_workspace_web_audit_reports_javascript_syntax_failure(monkeypatch, tmp_path):
    from types import SimpleNamespace
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "broken.mjs").write_text("const = ;", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda name: "/usr/bin/node" if name == "node" else None)
    monkeypatch.setattr(agent_tools.subprocess, "run", lambda *_args, **_kwargs:
                        SimpleNamespace(returncode=1, stdout="", stderr="SyntaxError: Unexpected token"))
    report = agent_tools.audit_workspace_web_sources({})
    assert report["status"] == "failed"
    assert report["diagnostics"][0]["code"] == "javascript_syntax_error"


def test_workspace_web_audit_blocks_javascript_when_node_missing(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "app.js").write_text("const x = 1;", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _name: None)
    report = agent_tools.audit_workspace_web_sources({})
    assert report["status"] == "blocked"
    assert report["javascript_status"] == "blocked_node_unavailable"
    assert report["diagnostics"][0]["code"] == "node_unavailable"


def test_workspace_web_audit_rejects_traversal_and_skips_symlink(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.js").write_text("const secret = true;", encoding="utf-8")
    (workspace / "linked").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="inside the workspace"):
        agent_tools.audit_workspace_web_sources({"path": "../outside"})
    report = agent_tools.audit_workspace_web_sources({})
    assert report["files_scanned"] == 0


def test_arabic_agent_routes_web_audit_to_read_only_tool(monkeypatch):
    from backend.app import agent_runtime
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args:
                        calls.append((name, args)) or {"status": "passed"})
    result = agent_runtime.execute("افحص ملفات JavaScript و JSON")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "workspace.audit_web"
    assert calls == [("workspace.audit_web", {"path": "."})]


def test_ai_workspace_fix_stages_local_model_repair_without_applying(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "broken.py"
    original = "def broken(:\n    pass\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    captured = {}
    monkeypatch.setattr(model_gateway, "chat", lambda prompt, **kwargs: (
        captured.update({"prompt": prompt, "kwargs": kwargs}) or {
            "answer": '{"content":"def fixed():\\n    return 1\\n","summary":"إصلاح تعريف الدالة"}',
            "model": "test-local"
        }
    ))
    result = agent_tools.run_tool("workspace.propose_fix", {
        "path": "broken.py", "diagnostic": "SyntaxError at line 1"
    })
    assert result["status"] == "pending_approval"
    assert result["approval_required"] is True
    assert result["generated_by"] == "test-local"
    assert result["repair_summary"] == "إصلاح تعريف الدالة"
    assert target.read_text(encoding="utf-8") == original
    assert captured["kwargs"]["max_tokens"] == 2048
    assert captured["kwargs"]["response_schema"]["required"] == ["content", "summary"]
    assert captured["kwargs"]["response_schema"]["additionalProperties"] is False
    assert "SyntaxError at line 1" in captured["prompt"]
    assert agent_tools.approve_workspace_edit(result["proposal_id"])["applied"] is True
    assert target.read_text(encoding="utf-8") == "def fixed():\n    return 1\n"


def test_ai_workspace_fix_rejects_invalid_model_output_without_staging(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "broken.json"
    target.write_text('{"value": }', encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": "Here is the fix: {not-json}", "model": "test-local"
    })
    with pytest.raises(ValueError, match="required repair JSON"):
        agent_tools.propose_workspace_fix({"path": "broken.json", "diagnostic": "invalid JSON"})
    assert target.read_text(encoding="utf-8") == '{"value": }'
    assert not (workspace / ".approvals").exists()


def test_workspace_edit_validates_json_and_javascript_before_staging(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    json_file = workspace / "settings.json"
    json_file.write_text('{"ok": true}', encoding="utf-8")
    js_file = workspace / "app.js"
    js_file.write_text("const ok = true;", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    with pytest.raises(ValueError, match="JSON validation failed"):
        agent_tools.propose_workspace_edit({"path": "settings.json", "content": '{"ok": }'})
    monkeypatch.setattr(agent_tools.shutil, "which", lambda name: "/usr/bin/node" if name == "node" else None)
    from types import SimpleNamespace
    monkeypatch.setattr(agent_tools.subprocess, "run", lambda *_args, **_kwargs:
                        SimpleNamespace(returncode=1, stdout="", stderr="SyntaxError: Unexpected token"))
    with pytest.raises(ValueError, match="JavaScript syntax validation failed"):
        agent_tools.propose_workspace_edit({"path": "app.js", "content": "const = ;"})
    assert json_file.read_text(encoding="utf-8") == '{"ok": true}'
    assert js_file.read_text(encoding="utf-8") == "const ok = true;"


def test_arabic_agent_routes_ai_fix_request_to_proposal_tool(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_tools, "run_tool", lambda name, args:
                        calls.append((name, args)) or {"status": "pending_approval"})
    result = agent_runtime.execute("اقترح إصلاح في broken.py بسبب SyntaxError")
    assert result["kind"] == "tool_result"
    assert result["tool"] == "workspace.propose_fix"
    assert calls[0][0] == "workspace.propose_fix"
    assert calls[0][1]["path"] == "broken.py"


def test_ai_workspace_fix_rejects_source_changed_during_model_generation(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    target.write_text("value = 1\\n", encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)

    def model_changes_source(*_args, **_kwargs):
        target.write_text("value = 99\\n", encoding="utf-8")
        return {
            "answer": '{"content":"value = 2\\\\n","summary":"تعديل قيمة"}',
            "model": "test-local",
        }

    monkeypatch.setattr(model_gateway, "chat", model_changes_source)
    with pytest.raises(ValueError, match="Source changed while"):
        agent_tools.propose_workspace_fix({
            "path": "module.py", "diagnostic": "wrong value"
        })
    assert target.read_text(encoding="utf-8") == "value = 99\\n"
    assert not (workspace / ".approvals").exists()


def test_ai_workspace_fix_rejects_extra_fields_and_invalid_summary(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    original = "value = 1\\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    invalid_responses = [
        '{"content":"value = 2\\\\n","summary":"valid","extra":"not allowed"}',
        '{"content":"value = 2\\\\n","summary":42}',
        '{"content":"value = 2\\\\n","summary":""}',
    ]
    for answer in invalid_responses:
        monkeypatch.setattr(model_gateway, "chat", lambda *_args, answer=answer, **_kwargs: {
            "answer": answer, "model": "test-local"
        })
        with pytest.raises(ValueError, match="content and summary|invalid repair summary"):
            agent_tools.propose_workspace_fix({
                "path": "module.py", "diagnostic": "invalid output test"
            })
    assert target.read_text(encoding="utf-8") == original
    assert not (workspace / ".approvals").exists()


def test_ai_workspace_fix_rejects_oversized_model_content(monkeypatch, tmp_path):
    import json
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "module.py"
    original = "value = 1\\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.setattr(agent_tools, "WORKSPACE", workspace)
    answer = json.dumps({
        "content": "x" * (agent_tools.MAX_WRITE_BYTES + 1),
        "summary": "oversized",
    })
    monkeypatch.setattr(model_gateway, "chat", lambda *_args, **_kwargs: {
        "answer": answer, "model": "test-local"
    })
    with pytest.raises(ValueError, match="128 KB"):
        agent_tools.propose_workspace_fix({
            "path": "module.py", "diagnostic": "oversized output test"
        })
    assert target.read_text(encoding="utf-8") == original
    assert not (workspace / ".approvals").exists()
