"""A stand-in for `stoop-eval serve` in tests: it scores request files with the folder's model in FP32 through transformers, one window at a time, as the real engine scores them on stoop's kernels."""

import sys
from pathlib import Path

import numpy as np
import torch
from safetensors import safe_open
from safetensors.numpy import load_file, save_file
from transformers import AutoModelForCausalLM


def score(model: torch.nn.Module, requests: Path, results: Path) -> None:
    """Scores one request file into one result file."""
    with safe_open(str(requests), "np") as file:
        values = file.metadata()["values"] == "true"
    data = load_file(str(requests))
    offsets = data["offsets"].tolist()
    logprob, is_greedy, stats = [], [], {}
    for i, count in enumerate(data["continuation"].tolist()):
        window = torch.from_numpy(data["tokens"][offsets[i] : offsets[i + 1]]).long()
        logits = model(input_ids=window[None, :-1]).logits[0, -count:].float()
        logprobs = logits.log_softmax(-1)
        targets = window[-count:]
        target = logprobs.gather(-1, targets[:, None]).squeeze(-1)
        logprob.append(target.double().sum().item())
        is_greedy.append(int(bool((logits.argmax(-1) == targets).all())))
        probs = logprobs.exp()
        entropy = -(probs * logprobs).sum(-1)
        for name, value in {
            "token_logprob": target,
            "rank": (logprobs > target[:, None]).sum(-1) + 1,
            "entropy": entropy,
            "top1_logprob": logprobs.amax(-1),
            "logprob_std": (probs * (logprobs + entropy[:, None]).square()).sum(-1).sqrt(),
        }.items():
            stats.setdefault(name, []).append(value)
    out = {
        "logprob": np.asarray(logprob, dtype=np.float32),
        "is_greedy": np.asarray(is_greedy, dtype=np.int32),
    }
    if values:
        out |= {name: torch.cat(parts).numpy() for name, parts in stats.items()}
    save_file(out, str(results), metadata={"format": "stoop-eval-results/1"})


def main() -> None:
    """`fake_stoop.py serve --model FOLDER --batch-tokens N`, answering as the engine does."""
    model = AutoModelForCausalLM.from_pretrained(sys.argv[3], dtype=torch.float32).eval()
    print("ready", flush=True)
    for line in sys.stdin:
        requests, _, results = line.rstrip("\n").partition("\t")
        try:
            with torch.no_grad():
                score(model, Path(requests), Path(results))
            print("ok\t0.0", flush=True)
        # The engine answers every failure on its line.
        except Exception as error:  # noqa: BLE001
            print(f"error\t{error}", flush=True)


if __name__ == "__main__":
    main()
