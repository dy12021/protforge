"""Standalone file reader. The CLI and website use identical validation and runners."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference_models as models


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--model", choices=models.SPECS)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.list:
        data = models.catalog()
    else:
        if not args.model or not args.input or not args.input.is_file() or args.input.stat().st_size > 32768:
            raise models.Invalid("请指定一份不超过 32 KiB 的本地资料和核对模型")
        data = models.run(args.model, args.input.read_text(encoding="utf-8-sig"))
    print(json.dumps(data, ensure_ascii=False))
    print("PROTFORGE_STATUS: OK")


if __name__ == "__main__":
    try:
        main()
    except (models.Invalid, models.Unavailable) as exc:
        print("PROTFORGE_STATUS: FAIL", str(exc))
        sys.exit(2)
    except (OSError, UnicodeError):
        print("PROTFORGE_STATUS: FAIL 无法读取本地 UTF-8 文本")
        sys.exit(1)
