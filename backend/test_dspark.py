import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from gguf import GGUFWriter

from neveai.utils import dspark
from test_local_model_context import manager_fixture


def gguf(path, draft=False, *, name=None, tokens=("a", "b"), width=32, taps=(1, 3), markov=True,
         split_count=1, split_no=0):
    arch = "dflash" if draft else "qwen3"
    w = GGUFWriter(str(path), arch)
    w.add_name(name or ("Qwen3-4B-DSpark" if draft else "Qwen3-4B"))
    w.add_uint32(arch + ".block_count", 4)
    w.add_uint32(arch + ".embedding_length", width)
    w.add_uint32(arch + ".attention.head_count", 2)
    w.add_string("tokenizer.ggml.model", "test")
    w.add_array("tokenizer.ggml.tokens", list(tokens))
    if split_count != 1:
        w.add_uint16("split.count", split_count)
        w.add_uint16("split.no", split_no)
    if draft:
        w.add_uint32("dflash.block_size", 7)
        w.add_array("dflash.target_layers", list(taps))
        w.add_uint32("tokenizer.ggml.mask_token_id", 1)
        if markov:
            for n in ("markov_w1.weight", "markov_w2.weight"):
                w.add_tensor(n, np.zeros((2, 2), dtype=np.float32))
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()


class DSparkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager, self.ns = manager_fixture(self.root)
        self.dir = self.ns["DSPARK_DIR"]
        self.dir.mkdir(parents=True)
        self.target = self.root / "unsloth--Qwen3-4B-GGUF--Qwen3-4B-UD-Q4_K_XL.gguf"
        self.draft = self.dir / "ggml-org--fixtures--a23b4567--dspark-Qwen3-4B-Q4_K_M.gguf"
        self.bin = self.ns["LLAMACPP_SERVER_BIN"]
        self.bin.touch()
        self.ns["MTP_UNSUPPORTED_MESSAGE"] = "MTP unavailable"
        self.enterContext(patch.object(dspark.psutil, "virtual_memory", return_value=SimpleNamespace(available=16 * dspark.GiB)))
        gguf(self.target)
        gguf(self.draft, True)
        self.pair = dspark.find_pair(self.target, self.dir)

    def record(self, **overrides):
        row = dict(target=self.target.name, draft=self.draft.name, build=12977, device="Test GPU",
                   n_ctx=8192, cache_type="f16", depth=3, runs=3, baseline_tps=100., dspark_tps=110.)
        (self.dir / "benchmarks.json").write_text(json.dumps([{**row, **overrides}]), encoding="utf-8")

    def hardware(self, *, build=12977, backend="CUDA0", free=8):
        return patch.object(dspark, "runtime_device", return_value=(build, backend, "Test GPU", free * dspark.GiB))

    def plan(self, automatic=True, ctx=8192, layers=-1):
        return dspark.plan_draft(self.pair, self.bin, ctx, layers, False, "f16", automatic)

    def test_catalog_cross_publisher_needs_agreeing_target_metadata(self):
        self.assertEqual(self.pair.draft, self.draft)
        gguf(self.draft, True, name="Untitled")
        with self.assertRaises(dspark.DSparkUnavailable):
            dspark.find_pair(self.target, self.dir)
        (self.dir / "targets.json").write_text(json.dumps({self.target.name: self.draft.name}))
        self.assertEqual(dspark.find_pair(self.target, self.dir).draft, self.draft)

    def test_metadata_pairing_handles_opaque_draft_but_preserves_target_variant(self):
        opaque = self.draft.rename(self.dir / "opaque.gguf")
        self.assertEqual(dspark.find_pair(self.target, self.dir).draft, opaque)
        instruct = self.target.rename(self.root / "Qwen3-4B-Instruct-Q4_K_M.gguf")
        with self.assertRaises(dspark.DSparkUnavailable):
            dspark.find_pair(instruct, self.dir)

    def test_mapping_never_overrides_token_ids_markov_taps_width_or_target_mismatch(self):
        (self.dir / "targets.json").write_text(json.dumps({self.target.name: self.draft.name}))
        for options in (dict(tokens=("b", "a")), dict(taps=(4,)), dict(width=64), dict(markov=False),
                        dict(name="Qwen3-4B-Instruct-DSpark"), dict(split_count=2)):
            with self.subTest(options=options):
                gguf(self.draft, True, **options)
                with self.assertRaises(dspark.DSparkUnavailable):
                    dspark.find_pair(self.target, self.dir)

    def test_known_variant_cannot_match_prefix_and_mapping_stays_in_component_dir(self):
        self.draft.rename(self.dir / "dspark-Qwen3-4B-Thinking-2507-Q8_0.gguf")
        with self.assertRaises(dspark.DSparkUnavailable):
            dspark.find_pair(self.target, self.dir)
        (self.dir / "targets.json").write_text(json.dumps({self.target.name: "../outside.gguf"}))
        with self.assertRaises(dspark.DSparkUnavailable):
            dspark.find_pair(self.target, self.dir)

    def test_split_draft_counts_all_weights_and_requires_complete_shards(self):
        self.draft.unlink()
        parts = [self.dir / f"dspark-Qwen3-4B-Q8_0-0000{i}-of-00002.gguf" for i in (1, 2)]
        gguf(parts[0], True, split_count=2, markov=False)
        with self.assertRaises(dspark.DSparkUnavailable):
            dspark.find_pair(self.target, self.dir)
        gguf(parts[1], True, split_count=2, split_no=1)
        pair = dspark.find_pair(self.target, self.dir)
        self.assertEqual(pair.draft, parts[0])
        self.assertEqual(pair.weights, sum(p.stat().st_size for p in [self.target, *parts]))

    def test_runtime_capability_build_and_single_adapter_memory(self):
        help_text = "--model-draft -ngld --spec-draft-n-max --spec-type [none|draft-dspark|ngram-mod]"
        for version, build, supported in (("version: 1.1.1-dev (build 12977, commit 1579b0254)", 12977, True),
                                          ("version: 10268 (abcdef)", 10268, False),
                                          ("version: 1.1.1-dev", 0, True)):
            with self.subTest(version=version):
                dspark._runtime.cache_clear()
                with patch.object(dspark, "_probe", side_effect=[help_text, version]):
                    self.assertEqual(dspark._runtime(dspark._identity(self.bin)), (supported, build))
        dspark._runtime.cache_clear()
        with patch.object(dspark, "_probe", return_value=help_text.replace("draft-dspark", "draft-dflash")):
            self.assertEqual(dspark._runtime(dspark._identity(self.bin)), (False, 0))
        line = "  CUDA0: Test GPU (8192 MiB, 2048 MiB free)"
        with patch.object(dspark, "_runtime", return_value=(True, 12977)), patch.object(dspark, "_probe", return_value=line) as probe:
            self.assertEqual(dspark.runtime_device(self.bin), (12977, "CUDA0", "Test GPU", 2048 * dspark.MiB))
            probe.return_value = line + "\n" + line.replace("CUDA0", "CUDA1")
            with self.assertRaises(dspark.DSparkUnavailable):
                dspark.runtime_device(self.bin)

    def test_dynamic_requires_matching_positive_calibration_even_on_a_large_gpu(self):
        with self.hardware():
            for row in (None, dict(runs=2), dict(dspark_tps=99), dict(depth=7), dict(device="Other"),
                        dict(n_ctx=4096), dict(build=12976), dict(cache_type="q4_0"), dict(dspark_tps=float("nan"))):
                with self.subTest(row=row):
                    if row is not None:
                        self.record(**row)
                    with self.assertRaises(dspark.DSparkUnavailable):
                        self.plan()
            self.record()
            self.assertEqual(self.plan(), ["--model-draft", str(self.draft), "--spec-type", "draft-dspark",
                                           "--spec-draft-n-max", "3", "-ngld", "all"])
            with self.assertRaises(dspark.DSparkUnavailable):
                self.plan(layers=1)
        with self.hardware(build=12776):
            self.record(build=12776)
            with self.assertRaises(dspark.DSparkUnavailable):
                self.plan()
            self.assertIn("draft-dspark", self.plan(False))

    def test_free_memory_gate_applies_even_to_forced_or_measured_profiles(self):
        self.record()
        with self.hardware(free=1):
            for automatic in (True, False):
                with self.assertRaisesRegex(dspark.DSparkUnavailable, "memória"):
                    self.plan(automatic)
        with self.hardware(backend="CPU"):
            self.assertEqual(self.plan(False)[-1], "0")
        with self.hardware():
            with self.assertRaisesRegex(dspark.DSparkUnavailable, "memória"):
                self.plan(False, ctx=100_000_000)

    async def load(self, auto=False, **kwargs):
        return await self.manager.load_model(self.target.name, n_ctx=8192,
                                             token_prediction="auto" if auto else "off",
                                             speculative_decoding="off" if auto else "dspark", **kwargs)

    async def test_missing_draft_or_vision_fails_before_unloading_forced(self):
        self.draft.unlink()
        (self.root / "vision.gguf").touch()
        for kw in ({}, dict(mmproj_filename="vision.gguf")):
            with self.assertRaisesRegex(dspark.DSparkUnavailable, "DSpark"):
                await self.load(**kw)
        self.manager._kill_server.assert_not_awaited()
        self.manager._start_server.assert_not_awaited()
        self.assertEqual((await self.load(True))["speculative_method"], "ngram")
        self.assertEqual((await self.load(True, mmproj_filename="vision.gguf"))["speculative_method"], "off")

    async def test_forced_saved_request_and_effective_method_survive_reuse_and_resume(self):
        with self.hardware():
            result = await self.load()
            self.assertEqual((result["speculative_decoding"], result["speculative_method"]), ("dspark", "dspark"))
            await self.load()
            self.manager._start_server.assert_awaited_once()
            async def unload(model):
                self.manager._loaded.pop(model)
            self.manager.unload_model = unload
            await self.manager.resume(await self.manager.standby())
            self.assertEqual(self.manager._loaded[result["id"]].speculative_method, "dspark")

    async def test_dynamic_retry_drops_only_draft_and_reuses_requested_profile(self):
        self.record()
        self.manager._start_server.side_effect = [RuntimeError("out of memory"), None]
        with self.hardware():
            result = await self.load(True)
            await self.load(True)
        first, retry = self.manager._start_server.await_args_list
        self.assertIn("draft-dspark", first.kwargs["draft_args"])
        self.assertFalse(retry.kwargs["draft_args"])
        self.assertEqual(first.args[:7], retry.args[:7])
        self.assertEqual((result["token_prediction"], result["speculative_method"]), ("auto", "ngram"))

    async def test_dynamic_reports_dspark_only_when_admitted(self):
        self.record()
        with self.hardware():
            result = await self.load(True)
            self.assertEqual((result["token_prediction"], result["speculative_method"]), ("auto", "dspark"))
        self.manager._loaded.clear()
        with self.hardware(free=1):
            result = await self.load(True)
            self.assertEqual(result["speculative_method"], "ngram")
            self.assertFalse(self.manager._start_server.await_args.kwargs["draft_args"])

    async def test_explicit_oom_does_not_change_method_and_unrelated_errors_propagate(self):
        with self.hardware():
            self.manager._start_server.side_effect = RuntimeError("out of memory")
            with self.assertRaisesRegex(RuntimeError, "DSpark"):
                await self.load()
            self.manager._start_server.assert_awaited_once()
            self.manager._start_server.reset_mock()
            self.record()
            self.manager._start_server.side_effect = RuntimeError("address in use")
            with self.assertRaisesRegex(RuntimeError, "address in use"):
                await self.load(True)
            self.manager._start_server.assert_awaited_once()

    async def test_actual_server_argv_has_one_spec_method_and_one_slot(self):
        self.manager._get_log_path = lambda model: self.root / "test.log"
        self.manager._wait_for_server = AsyncMock()
        with self.hardware():
            args = self.plan(False)
        with patch.object(subprocess, "Popen", return_value=Mock()) as spawn:
            await self.ns["LocalModelManager"]._start_server(self.manager, self.target, -1, 8192, None, 8285,
                                                            "local/test", speculative_decoding="dspark", draft_args=args)
        argv = spawn.call_args.args[0]
        self.assertEqual(argv.count("--spec-type"), 1)
        self.assertEqual(argv[argv.index("--model-draft") + 1], str(self.draft))
        self.assertEqual(argv[argv.index("--parallel") + 1], "1")


if __name__ == "__main__":
    unittest.main()
