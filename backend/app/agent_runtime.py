"""One-tool-per-turn agent loop with a strict local allow-list."""
from __future__ import annotations

import json
import re
from typing import Any

from backend.app import agent_tools, model_gateway

SYSTEM_PROMPT = """أنت SAFWAT AI، وكيل محلي ينفذ الأعمال الصغيرة عبر الأدوات المسموح بها فقط.
أعد كائن JSON واحداً فقط دون Markdown.
إذا كان المطلوب سؤالاً أو شرحاً، أعد: {"tool": null, "answer": "الإجابة بالعربية"}
إذا طلب المستخدم إجراءً محلياً، اختر أداة واحدة فقط من القائمة وأعد: {"tool": "اسم الأداة", "arguments": {}}
الأدوات:
- workspace.list: arguments اختياري {"path":"."}
- workspace.read: {"path":"ملف نسبي"}
- workspace.write: {"path":"ملف جديد نسبي", "content":"النص"} ينشئ ملفاً جديداً فقط ولا يستبدل الموجود.
- workspace.propose_edit: {"path":"ملف موجود نسبي", "content":"المحتوى الكامل البديل"} ينشئ مقترح تعديل مع بصمة SHA-256؛ لا يغيّر الملف حتى موافقة المالك عبر واجهة الموافقة.
- workspace.propose_fix: {"path":"ملف نسبي", "diagnostic":"تفاصيل التشخيص"} يطلب إصلاحاً من النموذج المحلي ويعرض مقترحاً فقط بعد التحقق؛ لا يطبق أي تغيير.
- workspace.audit_python: {"path":"مجلد نسبي اختياري"} يفحص صياغة وتجميع ملفات Python داخل مساحة العمل فقط، قراءة فقط.
- workspace.audit_web: {"path":"مجلد نسبي اختياري"} يفحص JSON وJavaScript داخل مساحة العمل فقط، قراءة فقط؛ يحتاج Node لفحص JavaScript.
- repository.status: {}
- repository.tests: {}
- alfaeq.list: {"path":"مجلد نسبي اختياري داخل مشروع الفائق يمن"}
- alfaeq.read: {"path":"مسار ملف نسبي داخل مشروع الفائق يمن"}
- alfaeq.status: {}
- alfaeq.audit: {}
- alfaeq.verify: {} لتشغيل flutter analyze وflutter test فقط دون تنزيل حزم أو تعديل ملفات المشروع.
- system.info: {}
- files.list: {}
- files.read_text: {"file_id":"معرف الملف المرفوع"}
- files.read_pdf: {"file_id":"معرف ملف PDF"}
- files.ocr_image: {"file_id":"معرف الصورة المرفوعة"}
- files.ocr_pdf: {"file_id":"معرف PDF الممسوح ضوئياً"}
قواعد: لا تخترع أدوات. لا تنفذ أوامر shell أو أوامر نظام أو حذفاً أو نشراً أو إرسال بيانات للخارج. لا تطلب الأسرار. لا تستخدم أداة إلا إذا طلب المستخدم إجراءً واضحاً. workspace.write يتطلب موافقة صريحة ولا تنفذه مباشرة. workspace.propose_edit ينشئ مقترحاً فقط ولا يغيّر الملف الأصلي. مسارات workspace محصورة في مساحة العمل المنعزلة. أدوات alfaeq.list وalfaeq.read وalfaeq.status للقراءة فقط ومحصورة في المستودع المحدد ~/alfaeq_yemen_new. لا تعدّل مستودع الفائق يمن ولا تنشئ ملفات فيه. أعد JSON صحيحاً فقط."""


def _extract_json(value: str) -> dict[str, Any] | None:
    candidate = value.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    start, end = candidate.find("{"), candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(candidate[start:end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None



def _explicit_tool_intent(message: str) -> tuple[str, dict[str, Any]] | None:
    text = message.strip().lower()
    if not text:
        return None
    # A negated imperative anywhere in the request must never become an action.
    # Keep the verbs explicit to avoid treating unrelated uses of "لا" as negation.
    negated_action = re.search(
        r"(?:^|[\s،؛])(?:لا\s+(?:تقُم\s+)?|عدم\s+|تجنب\s+)(?:أن\s+)?"
        r"(?:تشغل|تشغّل|تشغيل|تنفذ|تنفّذ|تنفيذ|تختبر|تفحص|افحص|تقرأ|تقرأ|تعدل|تعدّل|تحذف|تنشر)",
        text,
    )
    if negated_action:
        return None
    action = any(word in text for word in ("اعرض", "افحص", "شغل", "شغّل", "نفذ", "نفّذ", "اختبر", "اقرأ", "استخرج", "حوّل", "حول", "اقترح", "جهز", "جهّز", "اصلح", "أصلح"))
    if not action:
        return None
    if "معلومات الجهاز" in text or "مواصفات الهاتف" in text:
        return "system.info", {}
    if any(phrase in text for phrase in ("فحص شامل للفائق", "فحص شامل لمشروع الفائق", "الفحص الشامل لمشروع الفائق", "افحص شامل الفائق", "التدقيق الفني للفائق")):
        return "alfaeq.audit", {}
    if any(phrase in text for phrase in ("اختبر الفائق", "شغل اختبارات الفائق", "شغّل اختبارات الفائق", "اختبارات مشروع الفائق", "تحقق من بناء الفائق", "حلل الفائق")):
        return "alfaeq.verify", {}
    if "حالة الفائق" in text or "حالة مشروع الفائق" in text:
        return "alfaeq.status", {}
    if "ملفات الفائق" in text or "مجلدات الفائق" in text:
        return "alfaeq.list", {"path": "."}
    if "افحص مشروع الفائق" in text or "افحص الفائق يمن" in text or "افحص منصة الفائق" in text:
        return "alfaeq.list", {"path": "."}
    if any(phrase in text for phrase in ("التدقيق الفني للفائق", "افحص شامل الفائق", "فحص شامل للفائق", "فحص شامل لمشروع الفائق", "دقق مشروع الفائق")):
        return "alfaeq.audit", {}
    if "حالة المستودع" in text or "حالة git" in text or "حالة مستودع سفوت" in text:
        return "repository.status", {}
    if any(phrase in text for phrase in ("شغل الاختبارات", "شغّل الاختبارات", "شغّل اختبارات المشروع", "شغل اختبارات المشروع", "اختبر المشروع", "اختبر المستودع", "نفذ الاختبارات", "نفّذ الاختبارات", "تشغيل الاختبارات")):
        return "repository.tests", {}
    if any(phrase in text for phrase in ("افحص أخطاء الكود", "افحص اخطاء الكود", "دقق كود مساحة العمل", "افحص ملفات بايثون", "تحقق من أخطاء python", "تحقق من اخطاء python")):
        return "workspace.audit_python", {"path": "."}
    if any(phrase in text for phrase in ("اقترح اصلاح", "اقترح إصلاح", "جهز اصلاح", "جهز إصلاح", "اصلح الخطا", "أصلح الخطأ")):
        match = re.search(r"(?:في|ملف)\s+([\w./-]+)", message.strip())
        if match:
            diagnostic = message.strip()[:6000]
            return "workspace.propose_fix", {"path": match.group(1), "diagnostic": diagnostic}
    if any(phrase in text for phrase in ("افحص javascript", "افحص جافاسكربت", "افحص json", "افحص ملفات javascript", "افحص ملفات json", "افحص ملفات الويب", "دقق ملفات javascript", "دقق ملفات json")):
        return "workspace.audit_web", {"path": "."}
    if any(phrase in text for phrase in ("اعرض ملفات مساحة العمل", "اعرض مساحة العمل", "قائمة مساحة العمل", "ملفات مساحة العمل")):
        return "workspace.list", {"path": "."}
    if any(phrase in text for phrase in ("اعرض الملفات المرفوعة", "قائمة الملفات المرفوعة", "الملفات المرفوعة", "الملفات المرفوعه")):
        return "files.list", {}
    if "اقرأ ملف الفائق" in text or "اقرا ملف الفائق" in text:
        match = re.search(r"(?:اقرأ|اقرا) ملف الفائق\s+(.+)$", message.strip(), re.IGNORECASE)
        if match:
            return "alfaeq.read", {"path": match.group(1).strip()}
    if "الملفات المرفوعة" in text or "الملفات المرفوعه" in text:
        return "files.list", {}
    if "ملفات مساحة العمل" in text:
        return "workspace.list", {}
    file_id = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", text)
    if file_id and "pdf" in text and any(word in text for word in ("ممْسوح", "ممسوح", "ocr", "ضوئي")):
        return "files.ocr_pdf", {"file_id": file_id.group(0)}
    if file_id and "pdf" in text:
        return "files.read_pdf", {"file_id": file_id.group(0)}
    if file_id and any(word in text for word in ("صورة", "الصورة", "ocr")):
        return "files.ocr_image", {"file_id": file_id.group(0)}
    if file_id and any(word in text for word in ("نص", "ملف نصي", "اقرأ")):
        return "files.read_text", {"file_id": file_id.group(0)}
    return None


def _approval_required(tool_name: str) -> bool:
    """Tools with persistent side effects must not run in the chat turn."""
    return tool_name in {"workspace.write"}


def execute(message: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    direct_intent = _explicit_tool_intent(message)
    if direct_intent is not None:
        direct_tool, direct_arguments = direct_intent
        if _approval_required(direct_tool):
            return {"kind": "approval_required", "tool": direct_tool,
                    "arguments": direct_arguments,
                    "message": "هذا الإجراء يغيّر الملفات ويتطلب موافقة صريحة؛ لم يتم التنفيذ.",
                    "model": "deterministic-router"}
        try:
            direct_result = agent_tools.run_tool(direct_tool, direct_arguments)
        except (ValueError, OSError, TimeoutError) as exc:
            return {"kind": "tool_error", "tool": direct_tool, "error": str(exc),
                    "model": "deterministic-router"}
        return {"kind": "tool_result", "tool": direct_tool, "result": direct_result,
                "model": "deterministic-router"}
    model_result = model_gateway.chat(message, history, system_prompt=SYSTEM_PROMPT)
    raw = model_result["answer"]
    decision = _extract_json(raw)
    if decision is None:
        return {"kind": "assistant", "answer": raw, "model": model_result["model"]}
    tool_name = decision.get("tool")
    if tool_name is None:
        answer = decision.get("answer", raw)
        return {"kind": "assistant", "answer": str(answer), "model": model_result["model"]}
    if not isinstance(tool_name, str) or tool_name not in agent_tools.TOOLS:
        return {"kind": "assistant", "answer": "لم أتعرف على الأداة المطلوبة؛ لم أنفذ أي إجراء.",
                "tool_rejected": True, "model": model_result["model"]}
    if _approval_required(tool_name):
        return {"kind": "approval_required", "tool": tool_name,
                "arguments": decision.get("arguments", {}),
                "message": "هذا الإجراء يغيّر الملفات ويتطلب موافقة صريحة؛ لم يتم التنفيذ.",
                "model": model_result["model"]}
    arguments = decision.get("arguments", {})
    try:
        result = agent_tools.run_tool(tool_name, arguments)
    except (ValueError, OSError, TimeoutError) as exc:
        return {"kind": "tool_error", "tool": tool_name, "error": str(exc),
                "model": model_result["model"]}
    return {"kind": "tool_result", "tool": tool_name, "result": result,
            "model": model_result["model"]}
