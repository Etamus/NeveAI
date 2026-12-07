"""Offline Windows CPU OCR comparison. Run one engine per fresh process."""

import argparse
import io
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter

import numpy as np
import psutil
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ROWS = (
    ("Descri\u00e7\u00e3o: Servi\u00e7o de manuten\u00e7\u00e3o", "R$ 1.234,56"),
    ("\u00d3rg\u00e3o: S\u00e3o Jo\u00e3o", "R$ 0,09"),
    ("A\u00e7\u00facar, caf\u00e9 e ma\u00e7\u00e3", "R$ 987.654,32"),
    ("Cr\u00e9dito: devolu\u00e7\u00e3o", "-R$ 10,50"),
    ("Taxa de c\u00e2mbio", "US$ 1,234.56"),
    ("Pre\u00e7o l\u00edquido", "\u20ac 2.345,67"),
    ("N\u00ba 0042 / 1\u00aa via", "R$ 3.210,00"),
    ("Emiss\u00e3o: 07/11/2026", "R$ 100,01"),
    ("P\u00f4r do sol em Bras\u00edlia", "R$ 99,90"),
    ("Al\u00edquota: 12,75%", "R$ 12,75"),
    ("ATEN\u00c7\u00c3O: \u00e0 vista", "(R$ 2,08)"),
)
PROFILES = {
    "clean": ("arial.ttf", 32, 120, 125), "compact": ("times.ttf", 21, 120, 125),
    "scan": ("calibri.ttf", 28, 120, 125), "dense": ("segoeui.ttf", 17, 65, 42),
}
MONEY = re.compile(r"\(?[-+]?(?:US\$|R\$|\u20ac)[-+]?\d[\d.,]*\)?")
LATIN = ("b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a", 7904513)


def rows(profile):
    if profile != "dense":
        return ROWS
    labels = (
        "Inscri\u00e7\u00e3o estadual", "Transfer\u00eancia banc\u00e1ria", "Acr\u00e9scimo anual",
        "Dedu\u00e7\u00f5es", "CNPJ 12.345.678/0001-90", "Se\u00e7\u00e3o n\u00ba 8",
    )
    fields = []
    for i in range(38):
        whole, fraction = divmod(17 + 79424 * i, 100)
        amount = f"R$ {whole:,}".replace(",", ".") + f",{fraction:02d}"
        fields.append((f"{i + 1:03} {labels[i % len(labels)]}", ("-" if i % 4 == 0 else "") + amount))
    return fields


def page(profile):
    name, size, top, step = PROFILES[profile]
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / name), size)
    im = Image.new("RGB", (1240, 1754), "#fffefa")
    draw = ImageDraw.Draw(im)
    for i, (label, amount) in enumerate(rows(profile)):
        y = top + step * i
        draw.text((70, y), label, fill="#12254a", font=font)
        draw.text((860, y), amount, fill="#241614", font=font)
    if profile == "scan":
        im = im.resize((695, 982), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.4))
        im = im.rotate(0.65, Image.Resampling.BICUBIC, fillcolor="#fffefa")
        with io.BytesIO() as buf:
            im.save(buf, "JPEG", quality=50)
            buf.seek(0)
            im = Image.open(buf).resize((1240, 1754), Image.Resampling.BICUBIC)
    return np.asarray(im)


def no_spaces(s):
    return "".join(s.split())


def evaluate(hits, profile):
    truth = rows(profile)
    _, size, top, step = PROFILES[profile]
    groups = [[] for _ in truth]
    extra = 0
    for box, text, _ in hits or ():
        x, y = np.mean(box, axis=0)
        row = round((y - top - size / 2) / step)
        if 0 <= row < len(truth):
            groups[row].append((x, text))
        else:
            extra += 1
    counts, misses = Counter(), []
    for (label, money), parts in zip(truth, groups, strict=True):
        text = unicodedata.normalize("NFC", " ".join(s for _, s in sorted(parts)))
        line = no_spaces(text)
        counts["rows"] += 1
        counts["exact_rows"] += line == no_spaces(label + money)
        counts["exact_amounts"] += MONEY.findall(line) == [no_spaces(money)]
        expected = Counter(w for w in re.findall(r"\w+", label) if not w.isascii())
        actual = Counter(re.findall(r"\w+", text))
        counts["accent_tokens"] += expected.total()
        counts["exact_accent_tokens"] += (expected & actual).total()
        if line != no_spaces(label + money):
            misses.append([label + " | " + money, text])
    return {**counts, "unassigned_boxes": extra, "misses": misses}


def make_engine(args):
    sys.path.insert(0, str(ROOT / "backend"))
    from neveai.retrieval import ocr_runtime as rt

    if args.engine == "auto":
        return rt.get_ocr_engine()
    if args.engine == "legacy":
        runner = rt._legacy_runner()
    else:
        params = rt._modern_params()
        if args.det_side:
            params["Det.limit_side_len"] = args.det_side
        if args.engine == "v5-latin":
            from rapidocr import ModelType, OCRVersion

            params.update({
                "Rec.model_path": rt._verified_model(args.latin_model, LATIN[1], LATIN[0]),
                "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE,
                "Rec.lang_type": "latin",
            })
        runner = rt._modern_runner(params)
    return lambda rgb: runner(np.ascontiguousarray(rgb[:, :, ::-1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=("auto", "legacy", "v6-small", "v5-latin"))
    parser.add_argument("--latin-model", type=Path, help="Local ONNX from RapidAI's v3.10.0 registry")
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--cpus", type=int, choices=(1, 2), default=2)
    parser.add_argument("--det-side", type=int, choices=(960, 1152, 1280, 1536))
    args = parser.parse_args()
    if args.engine == "v5-latin" and not args.latin_model:
        parser.error("v5-latin requires --latin-model; this benchmark never downloads weights")
    if args.det_side and args.engine in {"auto", "legacy"}:
        parser.error("--det-side is for explicit modern model comparisons")

    attempts = []

    def offline(event, _):
        if event in {"socket.connect", "socket.getaddrinfo"}:
            attempts.append(event)
            raise RuntimeError("OCR attempted network access")

    sys.addaudithook(offline)
    proc = psutil.Process()
    allowed = proc.cpu_affinity()
    proc.cpu_affinity((allowed[::2] + allowed[1::2])[:args.cpus])
    images = {profile: page(profile) for profile in PROFILES}
    before = time.perf_counter()
    engine = make_engine(args)
    engine(images["clean"])
    cold = time.perf_counter() - before
    warm, scores = [], {}
    for profile, img in images.items():
        for _ in range(args.repeats):
            start = time.perf_counter()
            hits, _ = engine(img)
            warm.append(time.perf_counter() - start)
        scores[profile] = evaluate(hits, profile)
    if attempts:
        raise RuntimeError(f"Not offline: {attempts}")
    print(json.dumps({
        "engine": args.engine, "logical_cpus": proc.cpu_affinity(), "cold_s": round(cold, 3),
        "warm_median_s": round(statistics.median(warm), 3), "warm_n": len(warm),
        "warm_range_s": [round(min(warm), 3), round(max(warm), 3)],
        "process_peak_MiB": round(proc.memory_info().peak_wset / 2**20),
        "scores": scores, "network_attempts": len(attempts),
    }, ensure_ascii=True))


if __name__ == "__main__":
    main()
