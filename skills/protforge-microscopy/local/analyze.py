"""Local-only 2D image segmentation. No network calls, arbitrary options or agent."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import time

for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[k] = "2"
os.environ.update(CUDA_VISIBLE_DEVICES="-1", HF_HUB_OFFLINE="1", MPLBACKEND="Agg")
ROOT = Path(os.environ.get("PROTFORGE_IMAGE_ROOT") or Path.home() / ".protforge" / "image-models")
WEIGHTS = {
    "stardist-he": ("he_heavy_augment.pb", "00033ae84b03ef82faec2ffad4dc7cd12666738ab70b339f35d3a6e5a5379bab"),
    "stardist-fluo": ("dsb2018_heavy_augment.pb", "fc1f1148f22180bf2874346d14926e7baf8486088cb66277e13cb22ddccfe01b"),
}
MAX_SIDE = 2048


def load_image(path):
    from PIL import Image, ImageOps, UnidentifiedImageError
    import numpy as np
    if not path.is_file() or not 0 < path.stat().st_size <= 10 * 1024 * 1024:
        raise ValueError("只接受不超过 10 MB 的非空 PNG 或 JPEG 文件")
    with path.open("rb") as f:
        header = f.read(26)
    if header.startswith(b"\x89PNG\r\n\x1a\n") and (len(header)<26 or header[24] != 8):
        raise ValueError("请先导出 8 位灰度或 RGB 预览图")
    try:
        with Image.open(path, formats=["PNG", "JPEG"]) as src:
            if max(src.size) > MAX_SIDE or min(src.size) < 32 or getattr(src, "n_frames", 1) != 1:
                raise ValueError("请上传单张静态图片，长宽各为 32 到 2048 像素")
            if src.mode.startswith("I"):
                raise ValueError("请先导出 8 位灰度或 RGB 预览图")
            img = ImageOps.exif_transpose(src)
            if img.mode in ("LA", "RGBA") or "transparency" in img.info:
                raise ValueError("请将透明图层合并到背景后再提交")
            return np.array(img.convert("RGB"))
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("PNG 或 JPEG 图片无法解码，请检查文件") from exc


def stars(rgb, key):
    """Bounded tiles and a shared global normalization & NMS across seams."""
    import cv2
    import numpy as np
    from stardist.nms import non_maximum_suppression_sparse
    from stardist.geometry import polygons_to_label
    name, sha = WEIGHTS[key]
    weights = ROOT / "stardist" / "weights" / name
    if not weights.is_file() or hashlib.sha256(weights.read_bytes()).hexdigest() != sha:
        raise RuntimeError("本地权重缺失或校验未通过")
    cv2.setNumThreads(2)
    net = cv2.dnn.readNetFromTensorflow(str(weights))
    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    im = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) if key.endswith("fluo") else rgb
    h, w = im.shape[:2]
    blue, white = np.percentile(im, [1, 99.8], axis=(0, 1), keepdims=True).astype(np.float32)
    im = (im.astype(np.float32) - blue) / np.maximum(white - blue, 1.)
    block, halo = 512, 48
    im = cv2.copyMakeBorder(im, halo, halo + (-h % 16), halo, halo + (-w % 16),
                            cv2.BORDER_REFLECT_101)
    coords, scores, distances = [], [], []
    for y in range(0, h, block):
        for x in range(0, w, block):
            tile = im[y:y + block + 2 * halo, x:x + block + 2 * halo]
            net.setInput(cv2.dnn.blobFromImage(tile))
            field = net.forward()[0]
            if field.shape != (33, *tile.shape[:2]):
                raise RuntimeError("本地分割模型输出格式异常")
            data = field[:, halo:halo + min(block, h-y), halo:halo + min(block, w-x)]
            iy, ix = np.where(data[0] >= .5)
            if not iy.size:
                continue
            coords.append(np.stack([iy + y, ix + x], axis=1))
            scores.append(data[0, iy, ix])
            distances.append(np.maximum(data[1:, iy, ix].T, .001))
    if not scores:
        return np.zeros((h,w), np.int32)
    if sum(a.size for a in scores) > 180000:
        raise ValueError("图片候选区域过密，请裁剪后再试")
    centers, probs, rays, _ = non_maximum_suppression_sparse(
        np.concatenate(distances), np.concatenate(scores), np.concatenate(coords), nms_thresh=.4)
    if len(centers) > 25000:
        raise ValueError("区域数量过多，请裁剪后再试")
    return polygons_to_label(rays, centers, shape=(h,w), prob=probs)


def predict(rgb, model):
    if model in WEIGHTS:
        return stars(rgb, model)
    if model in ("cpsam_v2", "cpdino-vitb"):
        # Torch's Windows default cache path calls getpass in a stripped environment.
        os.environ["TORCHINDUCTOR_CACHE_DIR"] = str(ROOT / "cp4/torch-cache/inductor")
        sys.path.insert(0, str(ROOT / "cp4"))
        import inference
        return inference.predict(rgb, model)
    raise ValueError("不支持的图片模型")


def export(rgb, result, out, model, elapsed):
    import numpy as np
    from PIL import Image
    if (result.shape != rgb.shape[:2] or not np.issubdtype(result.dtype, np.integer)
            or result.min() < 0 or result.max() > 65535):
        raise RuntimeError("模型返回的标签不符合要求")
    labels = result.astype(np.uint16)
    yy, xx = np.nonzero(labels)
    ids = labels[yy, xx]
    areas = np.bincount(ids, minlength=1)
    sy, sx = np.bincount(ids, yy), np.bincount(ids, xx)
    indices = np.flatnonzero(areas)
    preview = rgb.copy()
    border = np.zeros_like(labels, bool)
    for axis in [0,1]:
        a = np.swapaxes(labels, axis, 0)
        b = np.swapaxes(border, axis, 0)
        diff = a[1:] != a[:-1]
        b[1:] |= diff
        b[:-1] |= diff
    preview[border & (labels > 0)] = [17, 255, 184] if model == "stardist-he" else [255, 147, 35]
    out.mkdir(exist_ok=True, parents=True)
    files = ("overlay.png", "labels.png", "objects.csv", "summary.json")
    if any((out/f).exists() for f in files):
        raise ValueError("目标目录已有同名结果文件，请选择新目录")
    with (out / "objects.csv").open("x", encoding="utf-8-sig", newline="") as fd:
        wr = csv.writer(fd)
        wr.writerow(["label", "area_px", "center_x_px", "center_y_px"])
        for i in indices:
            wr.writerow([int(i), int(areas[i]), round(sx[i]/areas[i], 2), round(sy[i]/areas[i], 2)])
    Image.fromarray(labels).save(out / "labels.png", compress_level=2)
    Image.fromarray(preview).save(out / "overlay.png", compress_level=2)
    rec = dict(model=model, width=int(labels.shape[1]), height=int(labels.shape[0]),
               instances=int(len(indices)), foreground_px=int(len(ids)), inference_s=round(elapsed, 4),
               device="cpu", input_pixels_sha256=hashlib.sha256(rgb.tobytes()).hexdigest(),
               note="自动分割，仅供人工复核。面积单位为像素，坐标原点在左上角。")
    if model in WEIGHTS:
        rec["weights_sha256"] = WEIGHTS[model][1]
    else:
        # The offline Cellpose loader has already verified the matching file.
        from download_models import FILES as CP_MODELS
        rec["weights_sha256"] = CP_MODELS[model][1]
    (out / "summary.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def main():
    ap = argparse.ArgumentParser(description="二维显微图像分割，仅处理已有的静态图像")
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--model", required=True, choices=[*WEIGHTS, "cpsam_v2", "cpdino-vitb"])
    args = ap.parse_args()
    try:
        image = load_image(args.input)
        start = time.perf_counter()
        labels = predict(image, args.model)
        summary = export(image, labels, args.output, args.model, time.perf_counter()-start)
        print(json.dumps(summary, ensure_ascii=True))
        print("PROTFORGE_STATUS: OK")
        return 0
    except ValueError as exc:
        print("PROTFORGE_STATUS: FAIL", exc)
        return 2
    except Exception as exc:
        print("PROTFORGE_STATUS: FAIL", type(exc).__name__, str(exc)[:160])
        return 1


if __name__ == "__main__":
    sys.exit(main())
