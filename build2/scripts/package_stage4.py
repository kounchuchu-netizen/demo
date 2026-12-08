# -*- coding: utf-8 -*-
"""整理第四阶段精简交付包，并记录可复核的版本、产物哈希和清单。"""
from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "upstream" / "zhiyi_ime"
DEST = ROOT / "deliverable" / "guyan_ngram_stage4"
ZIP = ROOT / "deliverable" / "guyan_ngram_stage4.zip"
MODEL = ROOT.parent / "novel_gram_stage3" / "deliverable" / "guyan_ngram_stage3" / "models" / "guyan_16books.ngram"
EXPECTED_MODEL_SHA256 = "89bd816f1f16eb50a9f2d86d64769dcc0e46540cbb648ebf6f99de1279981a81"
BASELINE = "4de2821aa1c360ccb0d2e2e1cbeb8971f22fe03b"

FILES = {
    "patches/zhiyi_ngram_only_stage4.patch": "patches/zhiyi_ngram_only_stage4.patch",
    "logs/build_x64.log": "logs/build_x64.log",
    "logs/runtime_with_guyan_debug.log": "logs/runtime_with_guyan_debug.log",
    "logs/runtime_without_ngram_debug.log": "logs/runtime_without_ngram_debug.log",
    "logs/runtime_real_with_guyan_debug.log": "logs/runtime_real_with_guyan_debug.log",
    "predictions/runtime_with_guyan.json": "predictions/runtime_with_guyan.json",
    "predictions/runtime_without_ngram.json": "predictions/runtime_without_ngram.json",
    "predictions/real_contexts.json": "predictions/real_contexts.json",
    "predictions/runtime_real_with_guyan.json": "predictions/runtime_real_with_guyan.json",
    "predictions/real_contexts_annotated.json": "predictions/real_contexts_annotated.json",
    "predictions/real_contexts_annotated.md": "predictions/real_contexts_annotated.md",
    "tests/laya_runtime_probe.cpp": "tests/laya_runtime_probe.cpp",
    "tests/debug_capture.cpp": "tests/debug_capture.cpp",
    "tests/runtime_contexts.json": "tests/runtime_contexts.json",
    "upstream/zhiyi_ime/tools/laya_smoke/CMakeLists.txt": "tools/laya_smoke/CMakeLists.txt",
    "scripts/extract_real_contexts.py": "scripts/extract_real_contexts.py",
    "scripts/annotate_real_predictions.py": "scripts/annotate_real_predictions.py",
    "scripts/package_stage4.py": "scripts/package_stage4.py",
}

PRODUCTS = [
    "build/server/zhiyi-server.exe",
    "build/tsf/zhiyi_tsf_x64.dll",
    "build/legacy_ime/zhiyi_ime_x64.ime",
    "build/settings/zhiyi-settings.exe",
    "build/resource/zhiyi-resources.dll",
    "build/engine/cxxime-engine.lib",
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def pe_machine(path: Path) -> str:
    if path.suffix.lower() == ".lib":
        return "COFF static library (x64 build target)"
    with path.open("rb") as handle:
        if handle.read(2) != b"MZ":
            raise RuntimeError(f"不是 PE 文件：{path}")
        handle.seek(0x3C)
        offset = struct.unpack("<I", handle.read(4))[0]
        handle.seek(offset)
        if handle.read(4) != b"PE\0\0":
            raise RuntimeError(f"PE 签名无效：{path}")
        machine = struct.unpack("<H", handle.read(2))[0]
    names = {0x8664: "AMD64 / x64", 0x14C: "I386 / x86"}
    return names.get(machine, f"unknown 0x{machine:04x}")


def main() -> None:
    DEST.mkdir(parents=True, exist_ok=True)
    if not (DEST / "README.md").is_file():
        raise RuntimeError("缺少交付 README.md")

    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=UPSTREAM, text=True).strip()
    if head != BASELINE:
        raise RuntimeError(f"知意基线变化：{head}")
    subprocess.run(["git", "diff", "--check"], cwd=UPSTREAM, check=True)
    subprocess.run(
        ["git", "apply", "--check", "--reverse", str(ROOT / "patches" / "zhiyi_ngram_only_stage4.patch")],
        cwd=UPSTREAM,
        check=True,
    )
    current_patch = subprocess.check_output(["git", "diff", "--binary"], cwd=UPSTREAM)
    if current_patch != (ROOT / "patches" / "zhiyi_ngram_only_stage4.patch").read_bytes():
        raise RuntimeError("补丁与当前源码 diff 不一致")
    modified_files = subprocess.check_output(["git", "diff", "--name-only"], cwd=UPSTREAM, text=True).splitlines()

    for name in ("runtime_with_guyan", "runtime_without_ngram", "runtime_real_with_guyan"):
        result = json.loads((ROOT / "predictions" / f"{name}.json").read_text(encoding="utf-8"))
        if result.get("status") != "PASS" or result.get("failures") != 0:
            raise RuntimeError(f"运行验证未通过：{name}")
    annotated = json.loads((ROOT / "predictions" / "real_contexts_annotated.json").read_text(encoding="utf-8"))
    summary = annotated["summary"]
    if summary["real_contexts"] != 25 or not summary["unknown_context_returns_empty"]:
        raise RuntimeError("真实语境数量或负例结果不符合预期")
    build_log = (ROOT / "logs" / "build_x64.log").read_bytes().decode("utf-8", errors="replace")
    if "[260/260]" not in build_log or "build OK" not in build_log:
        raise RuntimeError("完整构建日志缺少完成标记")
    model_log = (ROOT / "logs" / "runtime_real_with_guyan_debug.log").read_text(encoding="utf-8")
    if str(MODEL).replace("\\", "/") not in model_log.replace("\\", "/"):
        raise RuntimeError("运行日志没有记录预期古言模型路径")

    model_hash = sha256(MODEL)
    if model_hash != EXPECTED_MODEL_SHA256:
        raise RuntimeError("第三阶段模型哈希发生变化")

    for source_name, destination_name in FILES.items():
        source = ROOT / source_name
        destination = DEST / destination_name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)

    products = []
    for relative in PRODUCTS:
        path = UPSTREAM / relative
        if not path.is_file():
            raise RuntimeError(f"缺少编译产物：{path}")
        products.append({
            "path": str(path),
            "bytes": path.stat().st_size,
            "architecture": pe_machine(path),
            "sha256": sha256(path),
        })
    build_info = {
        "project": "zhiyi_ime",
        "project_version": "1.7.4",
        "source_baseline_commit": BASELINE,
        "modified_files": modified_files,
        "configuration": {
            "architecture": "x64",
            "build_type": "Release",
            "generator": "Ninja",
            "msvc": "19.44.35229",
            "msvc_toolset": "14.44.35207",
            "cmake": "3.31.6-msvc6",
            "ninja": "1.12.1",
            "cxxime_production_build": False,
        },
        "build_command": "VS_PATH='C:\\Program Files (x86)\\Microsoft Visual Studio\\2022\\BuildTools' cmd.exe //d //c build_laya.bat",
        "build_result": "PASS: [260/260], build OK",
        "build_log": "logs/build_x64.log",
        "products": products,
        "model_reference": {
            "path": str(MODEL),
            "bytes": MODEL.stat().st_size,
            "sha256": model_hash,
            "included_in_delivery": False,
        },
        "verification": {
            "source_build": "PASS",
            "guyan_model_loaded": "PASS",
            "next_word_api": "PASS",
            "english_next_word_api": "PASS",
            "tsf_ui": "NOT_VERIFIED",
            "installation_or_registry_changes": "NONE",
        },
    }
    (DEST / "build_info.json").write_text(json.dumps(build_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    file_entries = []
    for path in sorted(DEST.rglob("*")):
        if not path.is_file() or path.name == "manifest.json":
            continue
        file_entries.append({
            "path": path.relative_to(DEST).as_posix(),
            "bytes": path.stat().st_size,
            "sha256": sha256(path),
        })
    manifest = {
        "stage": "guyan_ngram_stage4",
        "date": "2026-12-09",
        "source_baseline_commit": BASELINE,
        "model_sha256": model_hash,
        "status": {
            "source_build": "PASS",
            "model_load": "PASS",
            "next_word_api": "PASS",
            "tsf_ui": "NOT_VERIFIED",
        },
        "file_count_excluding_manifest": len(file_entries),
        "files": file_entries,
    }
    (DEST / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with zipfile.ZipFile(ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(DEST.rglob("*")):
            if path.is_file():
                archive.write(path, Path(DEST.name) / path.relative_to(DEST))
    print(json.dumps({
        "delivery": str(DEST),
        "zip": str(ZIP),
        "files_including_manifest": len(file_entries) + 1,
        "zip_bytes": ZIP.stat().st_size,
        "build_products": len(products),
        "tsf_ui": "NOT_VERIFIED",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
