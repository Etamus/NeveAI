# Local DSpark pairing and calibration

The requested mode and the active mode are separate. Forced DSpark sends
`speculative_decoding: "dspark", token_prediction: "off"`; Dynamic sends
`token_prediction: "auto"`. The load result and loaded-model list report
`speculative_method`. Selecting a method does not enable speculative speed.

## Catalog contract

Install complete GGUF sidecars in the flat `BASE_DIR/components/dspark`
directory. Both plain filenames and `owner--repo--[dirhash--]original.gguf`
are supported. Keep the native five-digit shard suffixes. A matching target
name must retain the full model variant (including base, instruct, date and
size); only recognized quantization and split suffixes are removed.
Cross-publisher pairs require agreeing target/draft GGUF names or an exact
mapping. For aliases, optionally install `targets.json`:

```json
{"exact-installed-target.gguf":"exact-installed-draft.gguf"}
```

Use the first shard's basename for split models. The mapping cannot override a
tokenizer, hidden-width, target-layer or Markov-head mismatch. The tokenizer
comparison includes token IDs/order and merge rules, but ignores the draft's
own mask token. An explicit unavailable draft fails; there is no implicit
download or substitution.

## Calibration contract

`benchmarks.json` in the same directory is optional and contains a JSON array.
The local calibration script writes one row per configuration. The seven
identity fields must match exactly: both installed basenames, numeric llama.cpp
build, the device **description** returned by `runtime_device`, single-slot
context, target KV cache type and actual draft depth. For example (illustrative):

```json
[{"target":"Qwen3-4B-Q4_K_M.gguf","draft":"dspark-Qwen3-4B-Q4_K_M.gguf",
  "build":12977,"device":"NVIDIA GeForce RTX 4090","n_ctx":8192,"cache_type":"f16",
  "depth":3,"runs":3,"baseline_tps":100.0,"dspark_tps":113.0}]
```

`runs` counts paired runs, and the two rates are the respective medians in
generated tokens per second. Dynamic requires at least three pairs and a 10%
gain. An exact local loss overrides the built-in Inkling 2 Mini/B200 profile.
Unmeasured models, including small dense models, do not qualify just because
they fit. Hardware admission still applies to positive measurements and manual
loads: it prices both weight sets, FP16 KV, captured features and headroom.
Only single-device CUDA profiles currently qualify for automatic DSpark.
An OOM or drafter startup failure in Dynamic retries Ngram at the same context
before considering ordinary automatic-context retries.

## Upstream evidence

[Unsloth Studio's resolver](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/inference/llama_cpp.py)
checks sidecar presence, binary capability and broken builds; it gates GPU Auto
on the DSpark speed fixes in b12823 (with CPU/Metal exceptions). It uses depth
2 for Inkling 2 and 3 for other DSpark models. Neve adds a measured-benefit
gate; this is not a promise of equal speed across prompts.
[llama.cpp's DFlash loader](https://github.com/ggml-org/llama.cpp/blob/b12977/src/models/dflash.cpp)
distinguishes the DSpark variant by its Markov head. For Inkling specifically,
install the [mainline-format sidecar](https://huggingface.co/unsloth/Inkling-2-Mini-GGUF/blob/main/dspark/README.md)
for a mainline runtime, not an older Unsloth-format draft with a similar name.
