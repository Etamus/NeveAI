# CPU OCR: Windows activation, measurements and extraction handoff

## Extraction partner

`neveai.retrieval.ocr_runtime.get_ocr_engine()` returns the same lazy callable per process:

```python
from neveai.retrieval.ocr_runtime import get_ocr_engine

candidate, timings = get_ocr_engine()(rgb)  # H x W x 3 uint8 NumPy RGB, not BGR
for quad, text, confidence in candidate or ():
    ...  # four [x, y] points in original-image pixels; recognizer confidence
```

Treat no hits as falsy. No OCR imports, model IO or network on getter access. Only one page runs at a time; no extraction, page rendering, result cache or publication policy lives in the helper. Existing installs without the new wheels use `rapidocr-onnxruntime==1.4.4`. Missing/corrupt modern assets, load failure, or a native ONNX inference failure switch to legacy; empty pages and uncertain text do not. A process that selected legacy does not hot-swap engines after pip installation.

## Surgical Windows activation

This is an **addition to an already provisioned backend**, not a clean-install requirements file. The runtime/full manifests and pyproject pin the three new packages. The [incremental wheel lock](../../backend/requirements-ocr-windows.lock) additionally pins the PyPI wheel hashes. The existing Windows installer already validates the selected requirements file; it needs no new asset step.

On the inspected base, Python 3.11.0 / pip 26.2.1 listed 272 distributions and `pip check` passed. All existing OCR prerequisites were satisfied: NumPy 2.4.6, ORT 1.30.0, Pillow 12.3.0, PyYAML 6.0.3, Shapely 2.1.2 and colorama 0.4.6 among them. **Keep both** `opencv-python==5.0.0.93` (required by legacy) and `opencv-python-headless==4.13.0.92` (required by modern). They share the `cv2` namespace; the actual import was 5.0.0. Do not uninstall, repair or reinstall either. OmegaConf 2.4.0 needs the existing PyYAML; colorlog 6.12.0 needs the existing colorama on Windows.

From the repository root in PowerShell:

```powershell
$py = '.\backend\neveai\venv\Scripts\python.exe'
$lock = '.\backend\requirements-ocr-windows.lock'
$w = Join-Path $env:TEMP 'neveai-ocr-3.10.0-wheels'

# Only if the prepared wheelhouse is absent: provision from PyPI or bring these wheels offline.
& $py -m pip download --index-url https://pypi.org/simple --timeout 20 --retries 1 --only-binary=:all: --no-deps --require-hashes -r $lock --dest $w

# No index access, dependency resolution, upgrades, global install or other model profiles.
& $py -m pip install --no-index --find-links $w --only-binary=:all: --no-deps --require-hashes -r $lock
if ($LASTEXITCODE -ne 0) { throw 'OCR installation failed' }
& $py -m pip check
& $py backend\check_install_requirements.py backend\requirements-runtime.txt
& $py -B -m pytest -q -p no:cacheprovider -o pythonpath=backend backend/tests/test_ocr_runtime.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\launchers\runtime-validation.ps1 -Root $PWD.Path -Check
```

**No Windows launcher stamp or freeze to update.** `iniciar.ps1` checks `logs/install-state.txt` (`done` or `idle`) and the runtime/desktop health probe. The probe checks the native host and WebView2 state, not a Python dependency hash. Preserve the existing install state, `.desktop/installed.json`, npm stamps and `package-lock.json`. Do not manufacture a passing stamp on failure. The inspected state was `done`; the read-only probe returned `Runtime validated` without starting the backend.

Rehearsal: a live-venv **dry run** proposed exactly `colorlog-6.12.0 omegaconf-2.4.0 rapidocr-3.10.0`. The real installation was into an empty temporary pip `--target`, visible only to test subprocesses. The base-plus-overlay metadata delta was **3 additions, 0 changes, 0 removals**. Both dependency checks and all 12 helper tests passed; the real v6 and legacy smoke tests forbid network connections. No activation or restart was performed by this work.

## Provenance

The [RapidAI 3.10.0 release](https://github.com/RapidAI/RapidOCR/releases/tag/v3.10.0) and its [PyPI wheel metadata](https://pypi.org/pypi/rapidocr/3.10.0/json) identify the tested universal wheel (27,288,134 bytes). Its three bundled ONNX files match the [tagged RapidAI model registry](https://github.com/RapidAI/RapidOCR/blob/v3.10.0/python/rapidocr/default_models.yaml). Portuguese (`pt`) routes to the multilingual v6 Small recognizer. The helper verifies lengths and SHA-256 before passing explicit local paths; the recognizer's dictionary is embedded and visualization/fonts are not invoked. RapidAI's [model license notice](https://github.com/RapidAI/RapidOCR/blob/v3.10.0/python/MODEL_LICENSES.md) and Apache-2.0 license are included in the wheel.

| Tested ONNX artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `PP-OCRv6_det_small.onnx` | 9,929,594 | `090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f` |
| `ch_ppocr_mobile_v2.0_cls_mobile.onnx` | 585,532 | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |
| `PP-OCRv6_rec_small.onnx` | 21,234,383 | `6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884` |
| `latin_PP-OCRv5_rec_mobile.onnx` (evaluation only) | 7,904,513 | `b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a` |

The final row is a separate [RapidAI v3.10.0 ModelScope artifact](https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx), not a wheel asset. It was downloaded into temporary storage, verified and run with the same v6 detector/classifier. It is **not** installed, discovered or downloaded by the app. See PaddlePaddle's [v6 Small ONNX model card](https://huggingface.co/PaddlePaddle/PP-OCRv6_small_rec_onnx) and [v5 Latin model card](https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec). The fallback uses the original [RapidAI 1.4.4 wheel](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/) with its own local v4 models.

## Local measurements

Windows x64 build 26200, Ryzen 7 9700X, base venv plus the three-wheel temporary overlay. Each engine ran in a fresh process pinned to logical CPUs 0 and 2, with Python DNS/connect denied (zero attempts). All three v6 pipeline sessions reported only `CPUExecutionProvider`. Modern detection limits the long side to 960 pixels; recognition uses one crop per batch. ORT uses at most two allowed intra-op threads, one inter-op thread and no CPU memory arena. Legacy was measured with its existing model defaults and the same thread budget.

| Pipeline | Cold s | Warm median s (range) | Peak MiB | Amounts / 71 | Accent or ordinal tokens / 111 | Full rows / 71 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **v6 Small, shipped** | 0.826 | 0.251 (0.244-0.587) | 291 | 71 | 109 | 69 |
| v6 det + v5 Latin rec | 0.836 | 0.244 (0.232-0.562) | 277 | 71 | 108 | 68 |
| Legacy 1.4.4 | 1.309 | 0.453 (0.424-1.481) | 537 | 48 | 1 | 6 |
| v6 Small, one logical CPU | 0.952 | 0.352 (0.337-0.899) | 290 | 71 | 109 | 69 |

Cold includes engine imports, verification/session creation and the first page; input generation and OS cache eviction are excluded. Warm is the median of 12 page calls (three per profile); peak is the entire process's Windows peak working set, including input buffers. The four synthetic 1240 x 1754 RGB pages cover clean type, compact serif, downsampled/blurred/skewed JPEG and a denser 38-row table. Amounts require the exact currency, sign/parentheses, digits and separators, ignoring whitespace. Row matching is case-sensitive, NFC-normalized and whitespace-insensitive. The accented/ordinal score compares whole tokens.

Both modern models read all amounts in this fixture. V6 confused the masculine ordinal (U+00BA) with a degree sign (U+00B0) twice; v5 additionally changed a feminine ordinal on the degraded image. A 1280-pixel detector in the separate clean venv used 374 MiB and missed two currency signs on compact print; 960 handled the dense fixture and used less memory. Prefer the bundled multilingual v6 model without another provisioned asset. These are synthetic, horizontal pages on a modern CPU with restricted affinity, **not** real-scanner accuracy, a confidence calibration, an old-PC guarantee, or a PDF layout evaluation. Tiny type, severe degradation and real invoices still need independent verification.

Reproduce with `python scripts/benchmark_ocr.py auto`, `legacy`, or `v5-latin --latin-model <verified-local-onnx>` (one process per command). `--cpus 1` exercises the single-thread path; `--det-side 1280` can compare explicit modern configurations. The [benchmark](../../scripts/benchmark_ocr.py) emits raw misses and tolerates no network calls.
