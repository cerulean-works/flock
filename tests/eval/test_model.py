from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
from collections.abc import Callable
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
import torch
from torch.nn.attention import SDPBackend, sdpa_kernel
from transformers import (
    Gemma4AudioConfig,
    Gemma4Config,
    Gemma4ForConditionalGeneration,
    Gemma4TextConfig,
    Gemma4VisionConfig,
    PreTrainedModel,
    PreTrainedTokenizerBase,
)

from flock.eval import model
from flock.eval.model import FlockCausalLM, ModelRef, ScoringModel
from flock.eval.requests import Request
from flock.training.core.attention import AttentionInterface, prepare_sdpa_mask, sdpa_attention
from flock.training.core.models import Olmo2, Olmo2Config

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Self

    from transformers import LlamaForCausalLM, PreTrainedTokenizerFast

    from flock.eval.model import Encoded


REQUESTS = [
    Request("Question: Which gas do plants take in?\nAnswer:", " carbon dioxide"),
    Request("Question: Which gas do plants take in?\nAnswer:", " oxygen"),
    Request("Question: 臺灣最高的山是哪一座？\nAnswer:", " 玉山"),
    Request("Answer:", " 繁體中文的評估。"),
    Request("The quick brown fox", " jumps over the lazy dog."),
    Request("", " fox"),
]


def reference(scorer: ScoringModel, request: Request) -> float:
    """The continuation's log-probability from one unbatched, unpadded forward pass."""
    context, continuation = scorer.encode(request)
    ids = (context + continuation)[-(scorer.max_length + 1) :]
    with torch.no_grad():
        logits = scorer.model(torch.tensor([ids[:-1]])).logits[0].float()
    logprobs = logits.log_softmax(-1)
    start = len(ids) - 1 - len(continuation)
    return sum(logprobs[start + i, t].item() for i, t in enumerate(continuation))


def greedy_reference(scorer: ScoringModel, request: Request) -> bool:
    """Whether one unbatched, unpadded forward pass predicts every continuation token as its argmax."""
    context, continuation = scorer.encode(request)
    ids = (context + continuation)[-(scorer.max_length + 1) :]
    with torch.no_grad():
        logits = scorer.model(torch.tensor([ids[:-1]])).logits[0]
    start = len(ids) - 1 - len(continuation)
    return all(logits[start + i].argmax().item() == t for i, t in enumerate(continuation))


def greedy_requests(scorer: ScoringModel) -> list[Request]:
    """`REQUESTS`, and after each non-empty context the text of the model's next one and two greedy tokens."""
    requests = list(REQUESTS)
    tokenizer = scorer.tokenizer
    assert isinstance(tokenizer, PreTrainedTokenizerBase)
    for context in dict.fromkeys(request.context for request in REQUESTS if request.context):
        ids = tokenizer.encode(context, add_special_tokens=False)
        start = len(ids)
        with torch.no_grad():
            for _ in range(2):
                ids.append(scorer.model(torch.tensor([ids])).logits[0, -1].argmax().item())
                generated = ids[start:]
                text = tokenizer.decode(generated)
                assert isinstance(text, str)  # one sequence of ids decodes to one string
                requests.append(Request(context, text))
    return requests


def test_model_ref_parse() -> None:
    ref = ModelRef.parse("allenai/OLMo-2-0425-1B@a1847dff")
    assert (ref.repo, ref.revision) == ("allenai/OLMo-2-0425-1B", "a1847dff")
    assert str(ref) == "allenai/OLMo-2-0425-1B@a1847dff"


@pytest.mark.parametrize(
    "model_id", ["allenai/OLMo-2-0425-1B", "allenai/OLMo-2-0425-1B@", "@abc", "org/repo@a@b"]
)
def test_model_ref_requires_one_revision(model_id: str) -> None:
    with pytest.raises(ValueError, match="repo@revision"):
        ModelRef.parse(model_id)


@pytest.mark.parametrize(
    ("model_id", "repo", "revision"),
    [
        ("flock:acme/olmo2-1b", "acme/olmo2-1b", "primary"),
        ("flock:acme/olmo2-1b@12", "acme/olmo2-1b", "12"),
        ("flock:acme/olmo2-1b@primary", "acme/olmo2-1b", "primary"),
        ("flock:acme/olmo2-1b@checkpoint-12000", "acme/olmo2-1b", "checkpoint-12000"),
    ],
)
def test_model_ref_parses_flock_models(model_id: str, repo: str, revision: str) -> None:
    ref = ModelRef.parse(model_id)
    assert (ref.repo, ref.revision, ref.kind, ref.digest) == (repo, revision, "flock", None)
    assert str(ref) == f"flock:{repo}@{revision}"


@pytest.mark.parametrize(
    "model_id",
    [
        "flock:",
        "flock:acme",
        "flock:acme/",
        "flock:/m",
        "flock:a/b:c",
        "flock:a/b@",
        "flock:a/b@1@2",
    ],
)
def test_model_ref_refuses_malformed_flock_models(model_id: str) -> None:
    with pytest.raises(ValueError, match=r"flock:org/path\[@version\]"):
        ModelRef.parse(model_id)


def test_model_ref_resolves_a_flock_version_to_its_number_and_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    def resolve(ref: str) -> SimpleNamespace:
        asked.append(ref)
        return SimpleNamespace(org="acme", name="olmo2-1b", number=12, digest="d" * 64)

    monkeypatch.setattr(model, "_flock_hub", lambda: SimpleNamespace(resolve=resolve))
    resolved = ModelRef.parse("flock:acme/olmo2-1b@checkpoint-12000").resolve()
    assert asked == ["acme/olmo2-1b@checkpoint-12000"]
    assert resolved == ModelRef("acme/olmo2-1b", "12", "flock", "d" * 64, org="acme")
    assert str(resolved) == "flock:acme/olmo2-1b@12"


def test_from_pretrained_refuses_a_flock_model_without_a_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    version = SimpleNamespace(org="acme", name="m", number=1, digest="d" * 64)
    loaded = SimpleNamespace(get_hf_tokenizer=lambda: None)
    hub = SimpleNamespace(resolve=lambda ref: version, load_from_hub=lambda ref, **kw: loaded)
    monkeypatch.setattr(model, "_flock_hub", lambda: hub)
    with pytest.raises(ValueError, match="flock:acme/m@1: config has no hf_repo"):
        ScoringModel.from_pretrained("flock:acme/m", device="cpu")


def test_a_multimodal_model_takes_max_length_from_its_text_config(
    tokenizer: PreTrainedTokenizerFast,
) -> None:
    # As Gemma 4's: no top-level max_position_embeddings, a vision config with its own, and an
    # audio tower. The text config's length is short enough to cut some requests.
    text_config = Gemma4TextConfig(
        vocab_size=len(tokenizer),
        vocab_size_per_layer_input=len(tokenizer),
        hidden_size=32,
        hidden_size_per_layer_input=8,
        intermediate_size=64,
        num_hidden_layers=2,
        layer_types=["sliding_attention", "full_attention"],
        sliding_window=8,
        num_kv_shared_layers=0,
        num_attention_heads=4,
        num_key_value_heads=2,
        head_dim=8,
        max_position_embeddings=24,
    )
    vision_config = Gemma4VisionConfig(
        hidden_size=16,
        intermediate_size=32,
        num_hidden_layers=1,
        num_attention_heads=2,
        num_key_value_heads=2,
        head_dim=8,
    )
    audio_config = Gemma4AudioConfig(
        hidden_size=16, num_hidden_layers=1, num_attention_heads=2, output_proj_dims=32
    )
    config = Gemma4Config(
        text_config=text_config, vision_config=vision_config, audio_config=audio_config
    )
    assert not hasattr(config, "max_position_embeddings")
    assert config.vision_config.max_position_embeddings != 24
    torch.manual_seed(0)
    multimodal = Gemma4ForConditionalGeneration(config).eval()
    towers_ran = []
    for tower in (multimodal.model.vision_tower, multimodal.model.audio_tower):
        tower.register_forward_hook(lambda *args: towers_ran.append(True))

    scorer = ScoringModel(multimodal, tokenizer, name="tiny-gemma4@0")
    assert scorer.max_length == 24

    # Cut to the text config's length, scored as the model's own unbatched forward pass, with
    # neither tower running.
    scores = scorer.loglikelihood(REQUESTS)
    expected = torch.tensor([reference(scorer, request) for request in REQUESTS])
    torch.testing.assert_close(scores.logprob, expected, atol=1e-4, rtol=0)
    assert scores.tokens_cut.max() > 0
    assert towers_ran == []


@pytest.mark.parametrize("attn_implementation", ["sdpa", "custom"])
def test_a_wrapped_flock_model_scores_as_its_own_forward_pass(
    tokenizer: PreTrainedTokenizerFast,
    monkeypatch: pytest.MonkeyPatch,
    attn_implementation: str,
) -> None:
    if attn_implementation == "custom":
        monkeypatch.setattr(
            AttentionInterface, "_global_mapping", AttentionInterface._global_mapping.copy()
        )
        AttentionInterface.register("custom", sdpa_attention, mask_preparer=prepare_sdpa_mask)
    flock_model = Olmo2(
        Olmo2Config(
            vocab_size=len(tokenizer),
            hidden_size=32,
            intermediate_size=64,
            num_hidden_layers=2,
            num_attention_heads=4,
            num_key_value_heads=2,
            max_position_embeddings=128,
            attn_implementation=attn_implementation,
        )
    )
    scorer = ScoringModel(FlockCausalLM(flock_model), tokenizer, name="flock:acme/m@1")
    assert (scorer.max_length, scorer.attention, scorer.dtype) == (
        128,
        attn_implementation,
        torch.float32,
    )
    assert scorer.device == torch.device("cpu")
    scores = scorer.loglikelihood(REQUESTS)

    for i, request in enumerate(REQUESTS):
        context, continuation = scorer.encode(request)
        ids = torch.tensor([context + continuation])
        mask = torch.ones_like(ids)
        with torch.no_grad():
            logits = flock_model(
                {
                    "input_ids": ids[:, :-1],
                    "attention_mask": mask[:, :-1],
                    "labels": ids,
                    "position_ids": torch.arange(ids.shape[1] - 1)[None],
                }
            )
        logprobs = logits[0].float().log_softmax(-1)
        start = len(context) - 1
        expected = sum(logprobs[start + j, t].item() for j, t in enumerate(continuation))
        assert scores.logprob[i].item() == pytest.approx(expected, abs=1e-4)
    assert flock_model.training  # given back the mode it had


class FakeHub:
    def __init__(self, sha: str | None) -> None:
        self.sha = sha

    def model_info(self, repo: str, revision: str) -> Self:
        return self


@pytest.fixture
def export(tmp_path: Path, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast) -> Path:
    """A tiny model saved as a training run exports one, weights, config and tokenizer."""
    folder = tmp_path / "export-000040"
    lm.save_pretrained(folder)
    tokenizer.save_pretrained(folder)
    return folder


def test_folder_digest_is_the_registrys_digest_of_every_file(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "c").write_bytes(b"weights")
    (tmp_path / "a-b").write_bytes(b"")
    # The registry's digest (D98) over the same list, sorted as strings: "a-b" before "a/c".
    lines = "".join(
        f"{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n"
        for name, data in [("a-b", b""), ("a/c", b"weights")]
    )
    assert model.folder_digest(tmp_path) == hashlib.sha256(lines.encode()).hexdigest()


@pytest.mark.parametrize("target", ["shards", "shards/model-00001.safetensors"])
def test_folder_digest_refuses_a_link(tmp_path: Path, target: str) -> None:
    (tmp_path / "shards").mkdir()
    (tmp_path / "shards" / "model-00001.safetensors").write_bytes(b"one")
    (tmp_path / "export").mkdir()
    (tmp_path / "export" / "config.json").write_text("{}")
    (tmp_path / "export" / "linked").symlink_to(tmp_path / target)
    with pytest.raises(ValueError, match="is a link"):
        model.folder_digest(tmp_path / "export")


@pytest.mark.parametrize("shard", ["../model-00001.safetensors", "/work/model-00001.safetensors"])
def test_folder_digest_refuses_an_index_naming_a_shard_outside(tmp_path: Path, shard: str) -> None:
    (tmp_path / "model-00001.safetensors").write_bytes(b"one")
    index = {"weight_map": {"lm_head.weight": shard}}
    (tmp_path / "model.safetensors.index.json").write_text(json.dumps(index))
    with pytest.raises(ValueError, match="outside the folder"):
        model.folder_digest(tmp_path)

    index = {"weight_map": {"lm_head.weight": "./model-00001.safetensors"}}
    (tmp_path / "model.safetensors.index.json").write_text(json.dumps(index))
    model.folder_digest(tmp_path)


def test_folder_digest_refuses_a_tokenizer_file_outside(tmp_path: Path) -> None:
    # A listed version the tokenizer never saved is the loader's to skip, not a refusal.
    config = {"fast_tokenizer_files": ["tokenizer.99.0.json", "../tokenizer.json"]}
    (tmp_path / "tokenizer_config.json").write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match=r"\['../tokenizer.json'\]"):
        model.folder_digest(tmp_path)

    config["fast_tokenizer_files"] = ["tokenizer.99.0.json"]
    config["eos_token"] = "<|結束|>"  # saved as UTF-8 whatever the locale
    (tmp_path / "tokenizer_config.json").write_text(
        json.dumps(config, ensure_ascii=False), encoding="utf-8"
    )
    model.folder_digest(tmp_path)


def test_folder_digest_hashes_another_index_as_bytes(tmp_path: Path) -> None:
    (tmp_path / "docs.index.json").write_text("[1, 2]")
    model.folder_digest(tmp_path)


def test_folder_digest_refuses_an_adapter(tmp_path: Path) -> None:
    (tmp_path / "adapter_config.json").write_text('{"base_model_name_or_path": "/work/base"}')
    with pytest.raises(ValueError, match="is an adapter"):
        model.folder_digest(tmp_path)


def test_folder_digest_refuses_a_pipe(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(ValueError, match="isn't a regular file"):
        model.folder_digest(tmp_path)


def test_folder_digest_refuses_an_unreadable_folder(tmp_path: Path) -> None:
    (tmp_path / "config.json").write_text("{}")
    (tmp_path / "hidden").mkdir()
    (tmp_path / "hidden").chmod(0)
    if os.access(tmp_path / "hidden", os.R_OK):  # root reads any folder
        pytest.skip("this user can read a folder with no permissions")
    try:
        with pytest.raises(PermissionError):
            model.folder_digest(tmp_path)
    finally:
        (tmp_path / "hidden").chmod(0o700)


def test_folder_digest_refuses_control_characters_in_names_only(tmp_path: Path) -> None:
    (tmp_path / "a\u00a0b").write_bytes(b"")  # a no-break space is a name like any other
    model.folder_digest(tmp_path)
    (tmp_path / "a\tb").write_bytes(b"")
    with pytest.raises(ValueError, match="control character"):
        model.folder_digest(tmp_path)


def test_folder_digest_refuses_an_empty_folder(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="holds no files"):
        model.folder_digest(tmp_path)


def test_model_ref_parses_a_local_folder_and_prints_only_its_digest() -> None:
    ref = ModelRef.parse(f"local:/work/run@1/export-000040@{'d' * 64}")
    assert (ref.repo, ref.revision, ref.kind) == ("/work/run@1/export-000040", "d" * 64, "local")
    assert str(ref) == f"local:{'d' * 64}"


@pytest.mark.parametrize(
    "model_id",
    ["local:", "local:folder", f"local:@{'d' * 64}", "local:f@abc", f"local:f@{'D' * 64}"],
)
def test_model_ref_refuses_a_local_folder_without_a_full_digest(model_id: str) -> None:
    with pytest.raises(ValueError, match="local:folder@digest"):
        ModelRef.parse(model_id)


def test_a_local_folder_resolves_to_the_same_id_every_time(export: Path, tmp_path: Path) -> None:
    digest = model.folder_digest(export)
    resolved = ModelRef.parse(f"local:{export}@{digest}").resolve()
    assert resolved == ModelRef(str(export.resolve()), digest, "local", digest)
    # The same files elsewhere are the same model.
    copy = shutil.copytree(export, tmp_path / "copy")
    assert str(ModelRef.parse(f"local:{copy}@{digest}").resolve()) == str(resolved)


def test_a_link_resolves_to_the_folder_it_points_to(export: Path, tmp_path: Path) -> None:
    (tmp_path / "latest").symlink_to(export)
    digest = model.folder_digest(export)
    assert ModelRef.parse(f"local:{tmp_path / 'latest'}@{digest}").resolve().repo == str(
        export.resolve()
    )


def test_a_folder_changed_while_it_loads_is_refused(
    export: Path, lm: LlamaForCausalLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    def rewrite_and_load(*args: Any, trust_remote_code: bool, **kwargs: Any) -> LlamaForCausalLM:
        assert trust_remote_code is False  # code another repo names is never run
        (export / "config.json").write_text("{}")
        return lm

    monkeypatch.setattr(
        model, "AutoModelForCausalLM", SimpleNamespace(from_pretrained=rewrite_and_load)
    )
    with pytest.raises(ValueError, match="changed while it loaded"):
        ScoringModel.from_pretrained(f"local:{export}@{model.folder_digest(export)}", device="cpu")


def test_a_changed_weight_file_is_refused(export: Path) -> None:
    digest = model.folder_digest(export)
    weights = export / "model.safetensors"
    data = bytearray(weights.read_bytes())
    data[-1] ^= 1
    weights.write_bytes(data)
    with pytest.raises(ValueError, match=f"not {digest}"):
        ModelRef.parse(f"local:{export}@{digest}").resolve()


def test_a_local_folder_named_as_a_hub_repo_is_refused(export: Path) -> None:
    digest = model.folder_digest(export)
    with pytest.raises(ValueError, match=f"score it as local:{export}@{digest}"):
        ModelRef(str(export), "a" * 40).resolve()


@pytest.mark.parametrize("sharded", [False, True])
def test_from_pretrained_loads_a_local_folder_under_its_digest(
    export: Path, lm: LlamaForCausalLM, sharded: bool
) -> None:
    if sharded:
        (export / "model.safetensors").unlink()
        lm.save_pretrained(export, max_shard_size="20KB")
        assert (export / "model.safetensors.index.json").exists()
    digest = model.folder_digest(export)
    scorer = ScoringModel.from_pretrained(f"local:{export}@{digest}", device="cpu")
    assert (scorer.name, scorer.digest) == (f"local:{digest}", digest)
    for loaded, saved in zip(scorer.model.parameters(), lm.parameters(), strict=True):
        assert torch.equal(loaded.float(), saved.to(torch.bfloat16).float())


def test_model_ref_resolve_keeps_commit_hash_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "HfApi", None)
    ref = ModelRef("allenai/OLMo-2-0425-1B", "a" * 40)
    assert ref.resolve() is ref


def test_model_ref_resolve_asks_hub_for_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "HfApi", lambda: FakeHub("b" * 40))
    assert ModelRef("org/repo", "main").resolve() == ModelRef("org/repo", "b" * 40)


def test_model_ref_resolve_requires_commit_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "HfApi", lambda: FakeHub(None))
    with pytest.raises(ValueError, match="no commit hash for org/repo@main"):
        ModelRef("org/repo", "main").resolve()


@pytest.mark.parametrize("batch_tokens", [0, -5])
def test_rejects_non_positive_batch_tokens(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, batch_tokens: int
) -> None:
    with pytest.raises(ValueError, match="batch_tokens must be at least 1"):
        ScoringModel(lm, tokenizer, name="tiny@0", batch_tokens=batch_tokens)


def test_from_pretrained_rejects_batch_tokens_before_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(model, "load_tokenizer", None)  # any load would fail on None
    with pytest.raises(ValueError, match="batch_tokens must be at least 1"):
        ScoringModel.from_pretrained("org/repo@" + "a" * 40, batch_tokens=0)


def test_encode_splits_at_context_tokens(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    request = Request("Question: Which gas do plants take in?\nAnswer:", " carbon dioxide")
    context, continuation = scorer.encode(request)
    whole = tokenizer.encode(request.context + request.continuation, add_special_tokens=False)
    assert context == tokenizer.encode(request.context, add_special_tokens=False)
    assert context + continuation == whole
    assert tokenizer.decode(continuation) == " carbon dioxide"


def test_encode_moves_trailing_whitespace_to_continuation(scorer: ScoringModel) -> None:
    assert scorer.encode(Request("Answer: ", "fox")) == scorer.encode(Request("Answer:", " fox"))


def test_encode_empty_context_uses_eos_without_bos(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    assert tokenizer.bos_token_id is None
    context, continuation = scorer.encode(Request("", " fox"))
    assert context == [tokenizer.eos_token_id]
    assert continuation == tokenizer.encode(" fox", add_special_tokens=False)
    # A whitespace-only context is empty once its whitespace moves to the continuation.
    assert scorer.encode(Request("  ", "fox")) == (context, tokenizer.encode("  fox"))


def test_empty_context_scores_after_eos_without_bos(
    scorer: ScoringModel, tokenizer: PreTrainedTokenizerFast
) -> None:
    # Qwen's tokenizers, like this one, have no BOS token (Qwen3's `bos_token` is null).
    assert tokenizer.bos_token_id is None
    ids = [tokenizer.eos_token_id, *tokenizer.encode(" fox", add_special_tokens=False)]
    with torch.no_grad():
        logits = scorer.model(torch.tensor([ids[:-1]])).logits[0].float()
    expected = logits.log_softmax(-1)[range(len(ids) - 1), ids[1:]].sum().item()

    assert scorer.loglikelihood([Request("", " fox")]).logprob[0].item() == pytest.approx(
        expected, abs=1e-4
    )


def test_encode_empty_context_without_bos_or_eos_raises(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    bare = copy.deepcopy(tokenizer)
    bare.eos_token = None
    with pytest.raises(ValueError, match="neither"):
        ScoringModel(lm, bare, name="tiny@0").encode(Request("", " fox"))


def test_loglikelihood_matches_unbatched_reference(scorer: ScoringModel) -> None:
    scores = scorer.loglikelihood(REQUESTS)
    expected = torch.tensor([reference(scorer, r) for r in REQUESTS])
    torch.testing.assert_close(scores.logprob, expected, atol=1e-4, rtol=1e-5)
    assert scores.logprob.dtype == torch.float32
    assert scores.num_tokens.tolist() == [len(scorer.encode(r)[1]) for r in REQUESTS]


@pytest.mark.parametrize("batch_tokens", [1, 40, 100, 10_000])
def test_loglikelihood_is_batch_size_and_padding_invariant(
    scorer: ScoringModel, batch_tokens: int
) -> None:
    # The default budget puts every request in one batch. batch_tokens=1 scores each request
    # alone, and the budgets between left-pad short requests next to long ones.
    one_batch = scorer.loglikelihood(REQUESTS)
    scorer.batch_tokens = batch_tokens
    torch.testing.assert_close(
        scorer.loglikelihood(REQUESTS).logprob, one_batch.logprob, atol=1e-4, rtol=1e-5
    )


@pytest.mark.parametrize("batch_tokens", [1, 40, 100, 10_000])
def test_is_greedy_matches_an_unbatched_argmax_at_every_batch_budget(
    scorer: ScoringModel, batch_tokens: int
) -> None:
    requests = greedy_requests(scorer)
    expected = [greedy_reference(scorer, request) for request in requests]
    assert any(expected) and not all(expected)  # both outcomes are checked

    scorer.batch_tokens = batch_tokens
    assert scorer.loglikelihood(requests).is_greedy.tolist() == expected


def test_loglikelihood_keeps_request_order(scorer: ScoringModel) -> None:
    forward = scorer.loglikelihood(REQUESTS).logprob
    backward = scorer.loglikelihood(REQUESTS[::-1]).logprob
    torch.testing.assert_close(backward, forward.flip(0), atol=1e-4, rtol=1e-5)


def test_empty_continuation_raises(scorer: ScoringModel) -> None:
    with pytest.raises(ValueError, match="no tokens"):
        scorer.loglikelihood([Request("Answer:", ""), REQUESTS[0]])


def test_loglikelihood_restores_each_module_mode(scorer: ScoringModel) -> None:
    scorer.model.train()
    assert isinstance(scorer.model, PreTrainedModel)
    frozen = cast(torch.nn.Embedding, scorer.model.get_input_embeddings()).eval()
    try:
        scorer.loglikelihood(REQUESTS)
        assert scorer.model.training
        assert not frozen.training
    finally:
        # The model is shared by the whole session, so later tests must get it back in eval mode.
        scorer.model.eval()


@pytest.mark.parametrize(
    ("device", "attention", "backend"),
    [("cuda", "sdpa", "EFFICIENT_ATTENTION"), ("cuda", "eager", None), ("cpu", "sdpa", None)],
)
def test_sdpa_backend_is_set_on_cuda_with_sdpa_attention_only(
    scorer: ScoringModel,
    monkeypatch: pytest.MonkeyPatch,
    device: str,
    attention: str,
    backend: str | None,
) -> None:
    # On the CPU there is no efficient kernel and no cuDNN to pin away, so CPU scores, which CI
    # checks against unbatched references, run unpinned as before.
    monkeypatch.setattr(ScoringModel, "device", property(lambda self: torch.device(device)))
    monkeypatch.setattr(ScoringModel, "attention", property(lambda self: attention))

    assert scorer.sdpa_backend == backend


def sdpa_flags() -> tuple[bool, bool, bool, bool]:
    """Which SDPA kernels PyTorch may pick: efficient, cuDNN, flash and math."""
    return (
        torch.backends.cuda.mem_efficient_sdp_enabled(),
        torch.backends.cuda.cudnn_sdp_enabled(),
        torch.backends.cuda.flash_sdp_enabled(),
        torch.backends.cuda.math_sdp_enabled(),
    )


def test_every_forward_pass_runs_pinned_and_the_flags_come_back(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ScoringModel, "sdpa_backend", property(lambda self: "EFFICIENT_ATTENTION"))
    forward = cast(Callable[..., Any], scorer.model.forward)
    seen = []

    def recording_forward(**kwargs: Any) -> Any:
        seen.append(sdpa_flags())
        # The CPU has no efficient kernel, so the pass itself runs on the math one. This inner
        # pin gives the outer one back on exit.
        with sdpa_kernel(SDPBackend.MATH):
            return forward(**kwargs)

    monkeypatch.setattr(scorer.model, "forward", recording_forward)
    before = sdpa_flags()
    scorer.loglikelihood(REQUESTS)
    scorer.rolling_loglikelihood(TEXTS, 8)
    # Prepared inputs, as a training loop passes them, take the same path.
    scorer.loglikelihood(REQUESTS, scorer.encode_requests(REQUESTS))
    scorer.rolling_loglikelihood(TEXTS, 8, scorer.tokenize(list(TEXTS)))

    assert len(seen) >= 4
    assert set(seen) == {(True, False, False, False)}  # only the efficient kernel, in both paths
    assert sdpa_flags() == before  # a training step after scoring gets its own choice back


@pytest.mark.skipif(not torch.cuda.is_available(), reason="the pin applies on CUDA only")
@pytest.mark.parametrize("flock", [False, True], ids=["transformers", "flock"])
def test_on_cuda_scoring_runs_pinned_and_repeats_in_bf16(
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
    monkeypatch: pytest.MonkeyPatch,
    flock: bool,
) -> None:
    # Both models have grouped-query attention (4 heads, 2 key-value heads), which Flock's
    # attention hands to SDPA as `enable_gqa`: the pinned kernel must run it.
    if flock:
        config = Olmo2Config(
            vocab_size=len(tokenizer),
            hidden_size=32,
            intermediate_size=64,
            num_hidden_layers=2,
            num_attention_heads=4,
            num_key_value_heads=2,
            max_position_embeddings=128,
        )
        cuda_model = FlockCausalLM(Olmo2(config).to("cuda", torch.bfloat16))
    else:
        cuda_model = copy.deepcopy(lm)
        cast(torch.nn.Module, cuda_model).to(device="cuda", dtype=torch.bfloat16)
    scorer = ScoringModel(cuda_model, tokenizer, name="tiny@0")
    forward = cuda_model.forward
    seen = []

    def recording_forward(**kwargs: Any) -> Any:
        seen.append(sdpa_flags())
        return forward(**kwargs)

    monkeypatch.setattr(cuda_model, "forward", recording_forward)
    first = scorer.loglikelihood(REQUESTS).logprob
    second = scorer.loglikelihood(REQUESTS).logprob
    # The rolling path too: full windows, no padding.
    rolling = [scorer.rolling_loglikelihood(TEXTS, 8).logprob for _ in range(2)]

    assert scorer.sdpa_backend == "EFFICIENT_ATTENTION"
    assert set(seen) == {(True, False, False, False)}
    assert torch.equal(first, second)
    assert torch.equal(rolling[0], rolling[1])
    assert first.isfinite().all() and rolling[0].isfinite().all()


@pytest.mark.skipif(not torch.cuda.is_available(), reason="pinning applies on CUDA only")
def test_pinned_copies_score_bit_identically_to_pageable_copies(
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cuda_model = copy.deepcopy(lm)
    cast(torch.nn.Module, cuda_model).to(device="cuda", dtype=torch.bfloat16)
    scorer = ScoringModel(cuda_model, tokenizer, name="tiny@0")
    pinned = scorer.loglikelihood(REQUESTS, tokens=True)
    pinned_rolling = scorer.rolling_loglikelihood(TEXTS, 8)
    with monkeypatch.context() as patch:
        patch.setattr(
            model, "_host_to_device", lambda tensor, device: tensor.to(device, non_blocking=True)
        )
        pageable = scorer.loglikelihood(REQUESTS, tokens=True)
        pageable_rolling = scorer.rolling_loglikelihood(TEXTS, 8)

    assert torch.equal(pinned.logprob, pageable.logprob)
    assert torch.equal(pinned.is_greedy, pageable.is_greedy)
    assert torch.equal(pinned_rolling.logprob, pageable_rolling.logprob)
    assert pinned.continuation_tokens is not None and pageable.continuation_tokens is not None
    for name in ("token_ids", "logprob", "rank", "entropy", "top1_logprob", "logprob_std"):
        assert torch.equal(
            getattr(pinned.continuation_tokens, name), getattr(pageable.continuation_tokens, name)
        )


def test_score_rejects_a_model_that_ignores_logits_to_keep(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    forward = cast(Callable[..., Any], scorer.model.forward)
    monkeypatch.setattr(
        scorer.model, "forward", lambda **kwargs: forward(**kwargs | {"logits_to_keep": 0})
    )
    with pytest.raises(ValueError, match="ignored logits_to_keep"):
        scorer.loglikelihood(REQUESTS)


@pytest.mark.parametrize("max_length", [0, -1])
def test_scoring_model_rejects_max_length_below_one(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, max_length: int
) -> None:
    with pytest.raises(ValueError, match="max_length must be at least 1"):
        ScoringModel(lm, tokenizer, name="tiny@0", max_length=max_length)


def test_long_inputs_truncate_from_the_left(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=8)
    request = Request("The quick brown fox jumps over the lazy dog.", " fox")
    assert sum(map(len, scorer.encode(request))) > 9
    assert scorer.loglikelihood([request]).logprob[0].item() == pytest.approx(
        reference(scorer, request), abs=1e-4
    )


def test_requests_that_fit_record_no_cut(scorer: ScoringModel) -> None:
    assert scorer.loglikelihood(REQUESTS).tokens_cut.tolist() == [0] * len(REQUESTS)


def test_tokens_cut_counts_what_left_truncation_drops(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=8)
    requests = [Request("The quick brown fox jumps over the lazy dog.", " fox"), Request("A", " b")]
    window = sum(map(len, scorer.encode(requests[0])))

    # The window keeps `max_length + 1` tokens: the model's input, then the last target.
    assert scorer.loglikelihood(requests).tokens_cut.tolist() == [window - 9, 0]


def test_truncation_is_logged(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, caplog: pytest.LogCaptureFixture
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=8)
    requests = [Request("The quick brown fox jumps over the lazy dog.", " fox"), Request("A", " b")]

    scorer.loglikelihood(requests)

    assert "1 of 2 requests exceed 8 tokens" in caplog.text


def test_continuation_longer_than_max_length_raises(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=2)
    with pytest.raises(ValueError, match="longer than 2 tokens"):
        scorer.loglikelihood([Request("Answer:", " jumps over the lazy dog.")])


@pytest.mark.parametrize("chunk_positions", [1, 5, 11, 4096])
def test_target_logprobs_is_the_same_in_any_chunks(chunk_positions: int) -> None:
    # 3 rows of 5 positions: chunks of 1 row, 1 row, 2 rows (uneven last chunk) and all rows.
    torch.manual_seed(0)
    logits = torch.randn(3, 5, 7, dtype=torch.bfloat16)
    targets = torch.randint(7, (3, 5))
    targets[0, 0] = logits[0, 0].argmax()

    chunked, is_argmax, _ = model._target_logprobs(logits, targets, chunk_positions=chunk_positions)

    whole = logits.float().log_softmax(-1).gather(-1, targets[..., None]).squeeze(-1)
    assert chunked.dtype == torch.float32
    torch.testing.assert_close(chunked, whole)
    assert torch.equal(is_argmax, logits.argmax(-1) == targets)
    assert is_argmax[0, 0]
    whole_chunk, whole_is_argmax, _ = model._target_logprobs(logits, targets, chunk_positions=15)
    assert torch.equal(chunked, whole_chunk)
    assert torch.equal(is_argmax, whole_is_argmax)


def test_target_logprobs_breaks_argmax_ties_to_the_first_token() -> None:
    # As `torch.argmax` in OLMES: a target tied with an earlier token is not the argmax.
    logits = torch.tensor([[[1.0, 3.0, 3.0]]])
    _, is_argmax, _ = model._target_logprobs(logits, torch.tensor([[2]]))
    assert not is_argmax.item()
    _, is_argmax, _ = model._target_logprobs(logits, torch.tensor([[1]]))
    assert is_argmax.item()


def test_batched_rows_do_not_see_each_other(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The gradient of one request's score reaches only its own row's real tokens, so nothing
    # leaks across rows or from padding through the attention mask or position ids.
    inputs = []
    forward = cast(Callable[..., Any], scorer.model.forward)

    def embedded_forward(
        input_ids: torch.Tensor, attention_mask: torch.Tensor, **kwargs: Any
    ) -> Any:
        assert isinstance(scorer.model, PreTrainedModel)
        embedded = scorer.model.get_input_embeddings()(input_ids).detach().requires_grad_()
        inputs.append((embedded, attention_mask))
        return forward(inputs_embeds=embedded, attention_mask=attention_mask, **kwargs)

    monkeypatch.setattr(scorer.model, "forward", embedded_forward)
    # `_score` runs one forward pass over all the requests, so there is exactly one input.
    logprob, _, _ = scorer._score(scorer.encode_requests(REQUESTS))
    [(embedded, attention_mask)] = inputs

    for i in range(len(REQUESTS)):
        [grad] = torch.autograd.grad(logprob[i], embedded, retain_graph=True)
        reaches = grad.ne(0).any(-1)
        own_tokens = torch.zeros_like(reaches)
        own_tokens[i] = attention_mask[i].bool()
        assert torch.equal(reaches, own_tokens)


# Long enough for several windows of `WINDOW` tokens, with Chinese and an emoji for multi-byte
# UTF-8.
TEXTS = [
    "The quick brown fox jumps over the lazy dog. 繁體中文的評估。 " * 2,
    "Question: 臺灣最高的山是哪一座？\nAnswer: 玉山 🏔",
    "fox",
]


def lm_eval_windows(
    token_list: list[int], prefix_token: int | None, max_seq_len: int
) -> list[tuple[list[int], list[int]]]:
    """lm-evaluation-harness 0.4.3's `get_rolling_token_windows` with `context_len=1`, each window passed through `make_disjoint_window` (`lm_eval/utils.py`), copied as the reference."""
    assert prefix_token is not None
    first_seq_len = min(max_seq_len, len(token_list))
    windows = [([prefix_token] + token_list[: first_seq_len - 1], token_list[:first_seq_len])]
    predicted = first_seq_len
    while predicted < len(token_list):
        window_pred_len = min(len(token_list) - predicted, max_seq_len)
        window_end = predicted + window_pred_len
        windows.append(
            (
                token_list[window_end - max_seq_len - 1 : window_end - 1],
                token_list[window_end - window_pred_len : window_end],
            )
        )
        predicted += window_pred_len

    return [(a[: len(a) - (len(b) - 1)], b) for a, b in windows]


def rolling_reference(scorer: ScoringModel, text: str, window: int) -> float:
    """A text's summed log-probability over lm-evaluation-harness's windows, one unbatched forward pass each."""
    assert isinstance(scorer.tokenizer, PreTrainedTokenizerBase)
    ids = scorer.tokenizer.encode(text, add_special_tokens=False)
    total = 0.0
    for context, continuation in lm_eval_windows(ids, scorer.tokenizer.eos_token_id, window):
        window_ids = context + continuation
        assert len(window_ids) - 1 <= window
        with torch.no_grad():
            logits = scorer.model(torch.tensor([window_ids[:-1]])).logits[0].float()
        logprobs = logits.log_softmax(-1)
        start = len(window_ids) - 1 - len(continuation)
        total += sum(logprobs[start + i, t].item() for i, t in enumerate(continuation))

    return total


def text_lengths(scorer: ScoringModel) -> list[int]:
    assert isinstance(scorer.tokenizer, PreTrainedTokenizerBase)
    return [len(scorer.tokenizer.encode(text, add_special_tokens=False)) for text in TEXTS]


def recorded_windows(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch, texts: list[str], window: int
) -> list[tuple[list[int], list[int]]]:
    """The (context, continuation) windows `rolling_loglikelihood` scores, in order."""
    windows = []

    def record(encoded: Sequence[Encoded]) -> tuple[torch.Tensor, torch.Tensor, None]:
        windows.extend(encoded)
        return torch.zeros(len(encoded)), torch.ones(len(encoded), dtype=torch.bool), None

    monkeypatch.setattr(scorer, "_logprobs", record)
    scorer.rolling_loglikelihood(texts, window)

    return windows


@pytest.mark.parametrize("window", [1, 3, 7, 8, 9, 64])
def test_rolling_windows_are_lm_eval_windows(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch, window: int
) -> None:
    assert isinstance(scorer.tokenizer, PreTrainedTokenizerBase)
    expected = []
    for text in TEXTS:
        ids = scorer.tokenizer.encode(text, add_special_tokens=False)
        text_windows = lm_eval_windows(ids, scorer.tokenizer.eos_token_id, window)
        # Every token is predicted exactly once.
        assert [t for _, continuation in text_windows for t in continuation] == ids
        expected.extend(text_windows)

    assert recorded_windows(scorer, monkeypatch, TEXTS, window) == expected


def test_a_text_is_greedy_only_if_every_window_is(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    def score(encoded: Sequence[Encoded]) -> tuple[torch.Tensor, torch.Tensor, None]:
        is_greedy = torch.ones(len(encoded), dtype=torch.bool)
        is_greedy[1] = False  # the first text's second window: windows run text by text
        return torch.zeros(len(encoded)), is_greedy, None

    monkeypatch.setattr(scorer, "_logprobs", score)

    # The first text spans many windows of 3 tokens, and "fox" fits in one.
    assert scorer.rolling_loglikelihood(TEXTS, 3).is_greedy.tolist() == [False, True, True]


@pytest.mark.parametrize("offset", [None, 3, 0, -1])
def test_rolling_loglikelihood_matches_unbatched_windows(
    scorer: ScoringModel, offset: None | int
) -> None:
    # The window is set from the longest text: a third of it (over two windows), or that text's
    # length plus 3 (shorter), plus 0 (exactly one window), or minus 1 (one token longer).
    longest = max(text_lengths(scorer))
    window = longest // 3 if offset is None else longest + offset
    scores = scorer.rolling_loglikelihood(TEXTS, window)

    expected = torch.tensor(
        [rolling_reference(scorer, text, window) for text in TEXTS], dtype=torch.float64
    )
    torch.testing.assert_close(scores.logprob, expected, atol=1e-4, rtol=1e-5)
    assert scores.logprob.dtype == torch.float64
    assert scores.num_tokens.tolist() == text_lengths(scorer)
    assert scores.tokens_cut.tolist() == [0, 0, 0]


@pytest.mark.parametrize("batch_tokens", [1, 40, 10_000])
def test_rolling_loglikelihood_is_batch_size_and_order_invariant(
    scorer: ScoringModel, batch_tokens: int
) -> None:
    window = max(text_lengths(scorer)) // 3
    one_batch = scorer.rolling_loglikelihood(TEXTS, window).logprob
    scorer.batch_tokens = batch_tokens
    backward = scorer.rolling_loglikelihood(TEXTS[::-1], window).logprob
    torch.testing.assert_close(backward, one_batch.flip(0), atol=1e-4, rtol=1e-5)


def test_add_bos_starts_every_non_empty_context_with_bos(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    with_bos = copy.deepcopy(tokenizer)
    with_bos.bos_token = "<|pad|>"
    plain = ScoringModel(lm, with_bos, name="tiny@0")
    bos = ScoringModel(lm, with_bos, name="tiny@0", add_bos=True)

    # Trailing whitespace moves to the continuation, and a whitespace-only context counts as empty.
    requests = [*REQUESTS, Request("Answer: ", "Paris"), Request(" \n", " fox")]
    for request in requests:
        context, continuation = plain.encode(request)
        if request.context.strip():  # an empty context is one prefix token already, BOS here
            context = [with_bos.bos_token_id, *context]
        assert bos.encode(request) == (context, continuation)

    # The two requests of one context share one list, so a few-shot context is held once.
    encoded = bos.encode_requests(requests)
    assert encoded[0].context is encoded[1].context

    expected = torch.tensor([reference(bos, request) for request in requests])
    torch.testing.assert_close(bos.loglikelihood(requests).logprob, expected, atol=1e-4, rtol=1e-5)
    # A rolling text's first window starts from BOS with or without it.
    assert torch.equal(
        bos.rolling_loglikelihood(TEXTS, 8).logprob, plain.rolling_loglikelihood(TEXTS, 8).logprob
    )


def test_a_context_with_no_ids_never_scores_from_a_padding_logit(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokenize = scorer.tokenize
    monkeypatch.setattr(
        scorer,
        "tokenize",
        lambda texts: [
            tokenize([t.removeprefix("\u200b")])[0] if t != "\u200b" else [] for t in texts
        ],
    )

    # Beside a longer request, left padding would put a padding position where its logit is read.
    no_ids, longer = Request("\u200b", " fox"), Request("The quick brown fox", " jumps")
    assert scorer.encode(no_ids).context == [scorer.tokenizer.eos_token_id]
    expected = torch.tensor([reference(scorer, no_ids), reference(scorer, longer)])
    torch.testing.assert_close(
        scorer.loglikelihood([no_ids, longer]).logprob, expected, atol=1e-4, rtol=1e-5
    )


def test_add_bos_needs_a_bos_token(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    with pytest.raises(ValueError, match="add_bos is set, but the tokenizer has no BOS token"):
        ScoringModel(lm, tokenizer, name="tiny@0", add_bos=True)


def test_from_pretrained_refuses_add_bos_before_the_weights_load(
    tokenizer: PreTrainedTokenizerFast, monkeypatch: pytest.MonkeyPatch
) -> None:
    loaded = []
    monkeypatch.setattr(model, "load_tokenizer", lambda ref: tokenizer)
    monkeypatch.setattr(
        model.AutoModelForCausalLM, "from_pretrained", lambda *args, **kwargs: loaded.append(1)
    )

    # A full commit hash resolves offline.
    with pytest.raises(ValueError, match="add_bos is set, but the tokenizer has no BOS token"):
        ScoringModel.from_pretrained(f"acme/tiny@{'0' * 40}", device="cpu", add_bos=True)
    assert loaded == []


def test_rolling_loglikelihood_starts_from_bos_when_there_is_one(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_bos = copy.deepcopy(tokenizer)
    with_bos.bos_token = "<|pad|>"
    scorer = ScoringModel(lm, with_bos, name="tiny@0")
    windows = recorded_windows(scorer, monkeypatch, ["fox"], 8)
    assert windows == [([with_bos.bos_token_id], with_bos.encode("fox"))]


@pytest.mark.parametrize("window", [0, 129])
def test_rolling_loglikelihood_rejects_a_window_outside_max_length(
    scorer: ScoringModel, window: int
) -> None:
    with pytest.raises(ValueError, match="window must be from 1 to max_length 128"):
        scorer.rolling_loglikelihood(TEXTS, window)


def test_rolling_loglikelihood_rejects_an_empty_text(scorer: ScoringModel) -> None:
    with pytest.raises(ValueError, match="text has no tokens"):
        scorer.rolling_loglikelihood(["fox", ""], 8)


def test_target_values_skip_a_masked_token_but_keep_a_nan_position_undefined() -> None:
    # Row 0, position 0 is a valid distribution with one token masked to -inf; position 1 has a
    # NaN logit.
    logits = torch.tensor([[[0.5, -float("inf"), 1.0, -2.0], [0.5, float("nan"), 1.0, -2.0]]])
    _, _, stats = model._target_logprobs(logits, torch.tensor([[0, 0]]), True)
    assert stats is not None

    logprobs = logits[0, 0, [0, 2, 3]].log_softmax(-1)
    probs = logprobs.exp()
    entropy = -(probs * logprobs).sum()
    torch.testing.assert_close(stats["entropy"][0, 0], entropy)
    spread = (probs * (logprobs + entropy).square()).sum().sqrt()
    torch.testing.assert_close(stats["logprob_std"][0, 0], spread)
    assert stats["entropy"][0, 1].isnan() and stats["logprob_std"][0, 1].isnan()


@pytest.mark.parametrize("chunk_positions", [1, 2, 4096])
def test_target_values_are_the_same_in_any_chunks_of_positions(chunk_positions: int) -> None:
    # One row of 5 positions: chunks of 1 and 2 positions split it, 4096 keeps it whole.
    torch.manual_seed(0)
    logits = torch.randn(1, 5, 7)
    targets = torch.randint(7, (1, 5))
    _, _, chunked = model._target_logprobs(logits, targets, True, chunk_positions)
    _, _, whole = model._target_logprobs(logits, targets, True, 4096)
    assert chunked is not None and whole is not None
    for name, value in whole.items():
        torch.testing.assert_close(chunked[name], value)


def test_padding_at_once_builds_what_padding_row_by_row_built() -> None:
    # The padding as it was first written, in Python lists row by row: the tensors built at
    # once must be these, value for value, or the model would score other inputs.
    def row_by_row(encoded: list[Encoded], max_length: int) -> list[Any]:
        windows = [
            (context + continuation)[-(max_length + 1) :] for context, continuation in encoded
        ]
        width = max(len(window) - 1 for window in windows)
        keep = max(len(continuation) for _, continuation in encoded)
        input_ids, attention_mask, position_ids, targets, scored = [], [], [], [], []
        for window, (_, continuation) in zip(windows, encoded, strict=True):
            length = len(window) - 1
            padding = width - length
            input_ids.append([0] * padding + window[:-1])
            attention_mask.append([0] * padding + [1] * length)
            position_ids.append([0] * padding + list(range(length)))
            target_padding = keep - len(continuation)
            targets.append([0] * target_padding + window[-len(continuation) :])
            scored.append([False] * target_padding + [True] * len(continuation))
        return [input_ids, attention_mask, position_ids, targets, scored, keep]

    generator = torch.Generator().manual_seed(0)
    for _ in range(200):
        encoded: list[Encoded] = []
        for _ in range(int(torch.randint(1, 6, (1,), generator=generator))):
            context_length, continuation_length = torch.randint(0, 12, (2,), generator=generator)
            context = torch.randint(1, 300, (int(context_length),), generator=generator)
            continuation = torch.randint(
                1, 300, (int(continuation_length) + 1,), generator=generator
            )
            encoded.append(model.Encoded(context.tolist(), continuation.tolist()))
        # Short enough that some windows lose context tokens from the left, never so short that
        # a continuation is cut, which `encode_requests` never asks for.
        max_length = int(torch.randint(13, 24, (1,), generator=generator))

        batch = model._pad_batch(encoded, max_length)
        built = [
            batch.input_ids,
            batch.attention_mask,
            batch.position_ids,
            batch.targets,
            batch.scored,
        ]
        expected = row_by_row(encoded, max_length)
        for tensor, rows in zip(built, expected[:5], strict=True):
            assert torch.equal(tensor, torch.tensor(rows))
        assert batch.keep == expected[5]
