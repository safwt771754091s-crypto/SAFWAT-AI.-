import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status


def storage_root() -> Path:
    root = Path(os.getenv("LOCAL_FILES_DIR", "/data/files")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


async def save_upload(upload: UploadFile) -> dict[str, str | int]:
    original_name = Path(upload.filename or "upload.bin").name
    if not original_name or original_name in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid filename")
    max_bytes = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
    file_id = str(uuid4())
    destination = storage_root() / file_id
    total = 0
    try:
        with destination.open("xb") as target:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail="File exceeds the configured size limit",
                    )
                target.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return {"id": file_id, "filename": original_name, "size_bytes": total}


def file_path(file_id: str) -> Path:
    path = (storage_root() / file_id).resolve()
    if path.parent != storage_root() or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return path
