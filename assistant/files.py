"""小马的「上传文件」支持：把文本类文件变成一次对话的上下文。

设计取舍（为什么不落库、不上对象存储）：

- 运维场景里拖进来的基本是日志、YAML、报错栈、配置片段——**一次性**，看完就扔。
  落库要在 PG 里开一张附件表 + 清理任务；这里用进程内字典 + 1 小时 TTL，
  重启即失效。代价明确写出来，别让人以为能长期引用。
- 只吃文本类。PDF / Word / Excel 需要额外解析库（pypdf / python-docx），
  当前镜像里没装，强行支持会在容器里 ImportError。**明确拒绝并给替代方案**，
  比"上传成功但小马读不到内容"好。

上限：单文件 5MB、抽取 400k 字符、单次对话合计 80k 字符（约 4 万汉字）。
超过就截断并在上下文里显式标注「已截断」，不静默丢内容。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_CHARS_PER_FILE = 400_000
MAX_CHARS_TOTAL = 80_000
TTL_SECONDS = 3600

# 扩展名 → 说明。只收纯文本；二进制一律拒绝并给替代方案。
TEXT_EXTS = {
    ".txt", ".log", ".md", ".markdown", ".json", ".yaml", ".yml", ".csv", ".tsv",
    ".conf", ".cfg", ".ini", ".properties", ".env", ".sql", ".xml", ".html", ".css",
    ".sh", ".bash", ".zsh", ".ps1", ".bat", ".py", ".go", ".js", ".ts", ".tsx", ".jsx",
    ".java", ".kt", ".rb", ".php", ".rs", ".c", ".h", ".cpp", ".toml", ".grid", ".diff", ".patch",
}

REJECT_HINT = {
    ".pdf": "PDF 需要解析库（当前环境没装）。请先转成文本，或把关键页复制粘贴进来。",
    ".doc": "Word 文档请另存为 .txt / .md 再上传。",
    ".docx": "Word 文档请另存为 .txt / .md 再上传。",
    ".xls": "表格请导出为 .csv 再上传。",
    ".xlsx": "表格请导出为 .csv 再上传。",
    ".png": "图片里的信息小马读不了（当前模型无视觉能力），请描述或粘贴文字。",
    ".jpg": "图片里的信息小马读不了（当前模型无视觉能力），请描述或粘贴文字。",
    ".jpeg": "图片里的信息小马读不了（当前模型无视觉能力），请描述或粘贴文字。",
    ".zip": "压缩包请先解压，上传里面的文本文件。",
    ".tar": "压缩包请先解压，上传里面的文本文件。",
    ".gz": "压缩包请先解压，上传里面的文本文件。",
}


@dataclass
class StoredFile:
    id: str
    name: str
    size: int
    chars: int
    text: str
    # 归属用户：附件只在「上传它的人」的对话里生效，别人拿到 id 也用不了
    owner: str = ""
    ts: float = field(default_factory=time.time)


_STORE: dict[str, StoredFile] = {}


def _sweep() -> None:
    now = time.time()
    for fid in [k for k, v in _STORE.items() if now - v.ts > TTL_SECONDS]:
        _STORE.pop(fid, None)


def _ext(filename: str) -> str:
    name = (filename or "").lower()
    i = name.rfind(".")
    return name[i:] if i >= 0 else ""


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def save(filename: str, data: bytes, owner: str = "") -> dict:
    """保存一份上传（校验 → 抽取文本 → 存内存）。返回给前端展示用的元信息。

    owner 是上传者的用户标识（JWT sub）。取用时会比对，跨用户引用当作「已过期」处理，
    不提示「这不是你的」——避免拿 id 探测别人上传了什么。
    """
    _sweep()
    ext = _ext(filename)
    if ext in REJECT_HINT:
        raise ValueError(REJECT_HINT[ext])
    if ext not in TEXT_EXTS:
        raise ValueError(f"只支持文本类文件（.log/.yaml/.json/.md/.csv/代码等），收到 {ext or '无扩展名'}")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，请截取相关片段")

    text = _decode(data)
    truncated = False
    if len(text) > MAX_CHARS_PER_FILE:
        text = text[:MAX_CHARS_PER_FILE]
        truncated = True

    fid = uuid.uuid4().hex[:12]
    _STORE[fid] = StoredFile(id=fid, name=filename, size=len(data), chars=len(text), text=text, owner=owner)
    return {
        "id": fid,
        "name": filename,
        "size": len(data),
        "chars": len(text),
        "truncated": truncated,
    }


def render(ids: list[str] | None, owner: str = "") -> str:
    """把附件拼成给模型看的一段上下文。没有有效的就返回空串。"""
    if not ids:
        return ""
    _sweep()
    parts: list[str] = []
    used = 0
    for fid in ids:
        f = _STORE.get(fid)
        if not f or (owner and f.owner and f.owner != owner):
            parts.append(f"（附件 {fid} 已过期或不存在，请让用户重新上传）")
            continue
        left = MAX_CHARS_TOTAL - used
        if left <= 0:
            parts.append(f"（附件 {f.name} 因本次总长度上限未包含）")
            continue
        body = f.text[:left]
        used += len(body)
        cut = "（内容已按长度上限截断）" if len(body) < len(f.text) else ""
        parts.append(f"### 附件：{f.name}（{f.chars} 字符）{cut}\n```\n{body}\n```")
    if not parts:
        return ""
    return ("用户上传了以下文件，请结合内容回答；引用时指出文件名。\n\n" + "\n\n".join(parts))


def names(ids: list[str] | None, owner: str = "") -> list[str]:
    if not ids:
        return []
    _sweep()
    return [_STORE[i].name for i in ids
            if i in _STORE and (not owner or not _STORE[i].owner or _STORE[i].owner == owner)]
