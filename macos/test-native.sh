#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd -P)"
PY="$HERE/.runtime/venv/bin/python"
if [ "$(uname -s)" != Darwin ]; then printf 'Teste nativo exige macOS.\n' >&2; exit 1; fi
"$PY" -m unittest discover -s "$HERE" -p test_macos.py -v
"$PY" -m pip check
/bin/bash "$HERE/diagnosticar.command" --smoke
"$HERE/.runtime/app/llamacpp-server/bin/llama-server" --version
PYTHONPATH="$HERE/.runtime/app/backend" "$PY" -c '
import AppKit, WebKit, webview, numpy as np, onnxruntime as ort, torch
from neveai.retrieval.ocr_runtime import get_ocr_engine
assert "CPUExecutionProvider" in ort.get_available_providers()
get_ocr_engine()(np.full((96, 160, 3), 255, dtype=np.uint8))
print("Cocoa e OCR CPU carregados; MPS disponivel:", torch.backends.mps.is_available())'
printf '\nTeste de inferencia: baixe/selecione um GGUF na interface e envie uma mensagem.\n'
printf 'Teste visual: abra Iniciar Neve.app; verifique chat, arquivos, imagens e musica.\n'
