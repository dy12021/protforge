"""Standalone CLI for the local microscopy skill. Never calls an agent."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(os.environ.get("PROTFORGE_IMAGE_ROOT") or Path.home() / ".protforge" / "image-models")
RUNTIME = {"stardist-he":"stardist", "stardist-fluo":"stardist", "cpsam_v2":"cp4", "cpdino-vitb":"cp4"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--model", choices=RUNTIME)
    ap.add_argument("--input", type=Path)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()
    active = json.loads((ROOT / "available.json").read_text(encoding="utf-8"))
    if args.list:
        print(json.dumps([k for k in RUNTIME if active.get(k)]))
        print("PROTFORGE_STATUS: OK")
        return 0
    if not args.input or not args.output or not active.get(args.model):
        print("PROTFORGE_STATUS: FAIL missing image, new folder or installed model")
        return 2
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        print("PROTFORGE_STATUS: FAIL choose an empty output folder")
        return 2
    python = ROOT / RUNTIME[args.model] / "venv/Scripts/python.exe"
    env = {k:os.environ[k] for k in ("SystemRoot","WINDIR","PATH","TEMP","TMP","USERPROFILE",
                                      "LOCALAPPDATA","APPDATA","PROGRAMDATA") if k in os.environ}
    env.update(PROTFORGE_IMAGE_ROOT=str(ROOT), CUDA_VISIBLE_DEVICES="-1", HF_HUB_OFFLINE="1")
    command = [str(python), "-I", "-X", "utf8", str(Path(__file__).with_name("analyze.py")),
               "--input", str(args.input.resolve()), "--output", str(args.output.resolve()),
               "--model", args.model]
    return subprocess.run(command, env=env, timeout=270,
                          creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print("PROTFORGE_STATUS: FAIL", type(exc).__name__)
        sys.exit(1)
