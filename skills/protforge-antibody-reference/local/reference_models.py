"""Read-only local annotation. Shared by the web adapter and the standalone skill."""

from __future__ import annotations
import hashlib
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

DEFAULT = Path.home() / ".protforge" / "reference-models"
SPECS = {
    "anarcii": (
        "ANARCII · 2.0.8",
        "chain",
        300,
        "识别已有单条抗体记录的重链或轻链类型，列出有标注的 IMGT 编号。",
    ),
    "igmat": ("IgMAT · 多物种标注", "chain", 300, "使用多物种参考模型，核对已有单条抗体的链型和编号。"),
    "abag": (
        "ABAG-NER · BioBERT",
        "text",
        4000,
        "标记一段英文论文原文中的抗体名和抗原名，不推断两者关系。",
    ),
    "watch": (
        "Antibody Watch 语料 · 本地分类器",
        "text",
        2000,
        "识别英文文献片段中报告的非特异性问题。仅提供原文线索，使用本机训练的版本。",
    ),
}


class Invalid(ValueError):
    pass


class Unavailable(RuntimeError):
    pass


def root():
    return Path(os.environ.get("PROTFORGE_REFERENCE_ROOT") or DEFAULT)


@lru_cache(maxsize=48)
def _digest(path, size, modified_ns):
    # Rehash a weight only on first use or when the file changes.
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _matches(folder, checks):
    if not isinstance(checks, dict) or not checks:
        return False
    for name, expected in checks.items():
        if not isinstance(name, str) or not name or not isinstance(expected, str):
            return False
        p = (folder / name).resolve()
        if not p.is_relative_to(folder.resolve()) or not p.is_file():
            return False
        stat = p.stat()
        if _digest(p, stat.st_size, stat.st_mtime_ns) != expected:
            return False
    return True


def installed():
    try:
        manifest = json.loads((root() / "available.json").read_text(encoding="utf8"))
    except (ValueError, OSError):
        return {}
    if not isinstance(manifest, dict):
        return {}
    active = {}
    for key in SPECS:
        record = manifest.get(key)
        if not isinstance(record, dict) or not record.get("version"):
            continue
        folder = root() / key
        if not (folder / "venv/Scripts/python.exe").is_file():
            continue
        try:
            digest = hashlib.sha256((folder / "runner.py").read_bytes()).hexdigest()
            checks = record.get("files")
            if not _matches(folder, checks):
                continue
        except (OSError, ValueError, RuntimeError):
            continue
        if digest == record.get("runner_sha256"):
            tag = json.dumps(record, sort_keys=True).encode()
            active[key] = hashlib.sha256(tag).hexdigest()
    return active


def catalog():
    return [
        dict(id=k, label=SPECS[k][0], kind=SPECS[k][1], limit=SPECS[k][2], description=SPECS[k][3])
        for k in installed()
    ]


def normalize(model, text):
    if model not in SPECS or not isinstance(text, str):
        raise Invalid("请选择已启用的核对工具并提供一份原文")
    _, kind, cap, _ = SPECS[model]
    text = text.strip()
    if not text or len(text) > cap:
        raise Invalid(f"请输入 1 到 {cap} 个字符的资料")
    if kind == "chain":
        if not re.fullmatch("[ACDEFGHIKLMNPQRSTVWYXacdefghiklmnpqrstvwyx]{40,300}", text):
            raise Invalid("请粘贴已有单条抗体记录的 40 至 300 个标准氨基酸字母，可含 X，不含文件头和空格")
        return text.upper()
    if (
        not re.search("[a-zA-Z]", text)
        or re.search(r"\n\s*\n|[\x00-\x08\x0b\x0c\x0e-\x1f]", text)
        or not re.search(r"\s", text)
    ):
        raise Invalid("请粘贴一段英文论文原文")
    return text


def _validate(model, text, data):
    # Keep the output contract small. No arbitrary model-generated messages.
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("model"), str)
        or not 0 < len(data["model"]) < 127
    ):
        raise Unavailable("模型信息缺失")
    common = {"id": model, "model": data["model"], "device": "cpu"}
    if SPECS[model][1] == "chain":
        chain, numbers = data.get("chain"), data.get("numbers")
        if (
            chain not in ("H", "L", "K")
            or not isinstance(numbers, list)
            or not 0 < len(numbers) <= len(text)
            or any(
                not isinstance(v, str) or not re.fullmatch(r"\d{1,4}[A-Za-z]{0,2}", v) for v in numbers
            )
            or len(set(numbers)) != len(numbers)
        ):
            raise Unavailable("返回的链型或编号无效")
        return dict(common, chain=chain, numbers=numbers)
    items = data.get("items")
    allowed = ("antibody", "antigen") if model == "abag" else ("reported", "unknown")
    if not isinstance(items, list) or len(items) > len(text) or (model == "watch" and not items):
        raise Unavailable("文献标注格式有误")
    safe = []
    for it in items:
        if (
            not isinstance(it, dict)
            or it.get("type") not in allowed
            or not isinstance(it.get("name"), str)
            or not it["name"].strip()
            or it["name"] not in text
        ):
            raise Unavailable("返回的文献标注与输入原文不一致")
        safe.append(dict(name=it["name"], type=it["type"]))
    return dict(common, items=safe)


def run(model, text):
    text = normalize(model, text)
    if model not in installed():
        raise Unavailable("所选核对工具当前不可用")
    directory = root() / model
    python = directory / "venv/Scripts/python.exe"
    env = {
        k: os.environ[k]
        for k in (
            "SystemRoot",
            "WINDIR",
            "PATH",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "PROGRAMDATA",
        )
        if k in os.environ
    }
    env.update(
        CUDA_VISIBLE_DEVICES="-1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
        TORCHINDUCTOR_CACHE_DIR=str(directory / "cache"),
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
    )
    try:
        with tempfile.TemporaryDirectory(prefix="pf-review-") as work:
            proc = subprocess.run(
                [str(python), "-I", "-X", "utf8", str(directory / "runner.py")],
                cwd=work,
                env=env,
                creationflags=flags,
                capture_output=True,
                timeout=180,
                input=json.dumps({"text": text}, ensure_ascii=False).encode("utf8"),
            )
    except subprocess.TimeoutExpired as exc:
        raise Unavailable("本地核对超过 180 秒，未保存结果") from exc
    except OSError as exc:
        raise Unavailable("本地模型环境暂时不可用") from exc
    if proc.returncode == 2:
        raise Invalid(
            "该模型未能识别单条抗体记录"
            if SPECS[model][1] == "chain"
            else "无法处理这段原文，请检查文种或缩短段落"
        )
    if proc.returncode or len(proc.stdout) > 128 * 1024:
        raise Unavailable("本地模型未正常完成，未切换到其他工具")
    try:
        data = json.loads(proc.stdout.decode("utf8").strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise Unavailable("没有收到完整的标注结果") from exc
    return _validate(model, text, data)


def describe(result):
    model = result["id"]
    header = SPECS[model][0] + " · 本地 CPU"
    if "chain" in result:
        chain = {"H": "重链 H", "K": "κ 轻链 K", "L": "λ 轻链 L"}[result["chain"]]
        positions = result["numbers"]
        return (
            f"{header}\n识别为{chain}，共标注 {len(positions)} 个位置。"
            f"\n首末编号为 {positions[0]} 和 {positions[-1]}。完整编号见结果包。"
            "\n链型与编号不代表抗体功能或配对有效性。"
        )
    items = result["items"]
    if model == "abag":

        def names(kind):
            return "、".join(dict.fromkeys(x["name"] for x in items if x["type"] == kind)) or "未标出"

        return (
            header
            + "\n抗体名称　"
            + names("antibody")
            + "\n抗原名称　"
            + names("antigen")
            + "\n名称仅来自原文，不代表存在配对关系。"
        )
    reported = any(it["type"] == "reported" for it in items)
    return (
        header
        + "\n"
        + ("原文可能报告了非特异性问题。" if reported else "没有检出明确的非特异性问题描述。")
        + "\n仅分类文字，未评估实物。未检出不代表没有问题。"
    )
