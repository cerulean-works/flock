"""Scoring on stoop-eval, a forward-only engine on stoop's kernels, in place of PyTorch: [`~eval.model.ScoringModel`] still tokenizes, cuts windows and computes every metric, and the engine only returns each window's log-probabilities."""

import hashlib
import os
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch
from safetensors import safe_open
from safetensors.numpy import load_file, save_file
from transformers import AutoConfig

from flock.eval.requests import TokenValues

REQUESTS_FORMAT = "stoop-eval-requests/1"
RESULTS_FORMAT = "stoop-eval-results/1"


class StoopEngine:
    """
    One `stoop-eval serve` process holding one exported model on the GPU, which scores request files one at a time. It stands in for the PyTorch model of a [`~eval.model.ScoringModel`], which then loads no weights of its own: it has the `device`, `dtype` and `config` a scoring model reads, and its `config` names the engine's build as the attention, so a comparison refuses to mix its runs with PyTorch's or another build's.

    A request file holds token windows, each a context's last tokens and then its continuation, the window [`~eval.model.ScoringModel`] would put through PyTorch, and how many of each window's last tokens are scored. The engine writes a result file beside it: each window's summed log-probability, whether every scored token is the greedy one and, when asked, each scored token's values. Both are safetensors files with a `format` in their metadata.

    Args:
        binary (`Path`):
            The `stoop-eval` executable, built with its `gpu` feature.
        folder (`Path`):
            The exported model: `config.json` of a Llama model and one `model.safetensors`.
        batch_tokens (`int`):
            The most tokens in one forward pass.
        device (`torch.device`):
            The device scores are returned on; a CUDA device with an index is the one GPU the engine sees.
        keep (`Path`, *optional*):
            A new folder to keep every request and result file in, numbered in order, readable by its owner only, since a private task's token ids are its text. A temporary folder, removed by [`close`], if not given.

    Raises:
        `FileExistsError`: if `keep` exists, so two runs never share one.
        `RuntimeError`: if the engine exits before it says it is ready, as it does for a model it can't run.
    """

    def __init__(
        self,
        binary: Path,
        folder: Path,
        batch_tokens: int,
        device: torch.device,
        keep: Path | None = None,
    ) -> None:
        # The binary's digest names the build that scores, as `flock_commit` names flock's code.
        self.digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.device = device
        # The engine's matmuls are BF16, whatever the export holds.
        self.dtype = torch.bfloat16
        # As a transformers model's text config gives the length, and in the attribute
        # `ScoringModel.attention` reads.
        text = AutoConfig.from_pretrained(folder).get_text_config(decoder=True)
        self.config = SimpleNamespace(
            max_position_embeddings=getattr(text, "max_position_embeddings", None),
            _attn_implementation=f"stoop-eval@{self.digest[:12]}",
        )
        self._temporary = None
        if keep is None:
            self._temporary = tempfile.TemporaryDirectory(prefix="stoop-eval-")
            keep = Path(self._temporary.name)
        else:
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.mkdir(mode=0o700)
        self.folder = keep
        self.calls = 0
        # `cuda:1` is the second visible GPU, so the engine sees that one alone.
        env = dict(os.environ)
        if device.type == "cuda" and device.index is not None:
            visible = env.get("CUDA_VISIBLE_DEVICES")
            env["CUDA_VISIBLE_DEVICES"] = (
                visible.split(",")[device.index] if visible else str(device.index)
            )
        self.process = subprocess.Popen(
            [
                str(binary.resolve()),
                "serve",
                "--model",
                str(folder),
                "--batch-tokens",
                str(batch_tokens),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert self.process.stdout is not None  # Opened as a pipe above.
        ready = self.process.stdout.readline().strip()
        if ready != "ready":
            self.close()
            raise RuntimeError(f"stoop-eval exited before it was ready: {ready!r}")

    def score(
        self, windows: Sequence[list[int]], continuation: Sequence[int], tokens: bool
    ) -> tuple[torch.Tensor, torch.Tensor, TokenValues | None]:
        """Each window's summed continuation log-probability (FP32) and whether its continuation is the greedy one, on the engine's `device`, in order, and with `tokens` each continuation's per-token values, as [`~eval.model.ScoringModel`]'s PyTorch path returns them. `windows[i]` ends with its `continuation[i]` scored tokens."""
        if not windows:
            empty = torch.zeros(0, device=self.device)
            values = None
            if tokens:
                values = TokenValues(
                    (), empty.long().cpu(), empty, empty.long(), empty, empty, empty
                )
            return empty, empty.bool(), values
        self.calls += 1
        requests = self.folder / f"{self.calls:06d}.requests.safetensors"
        results = self.folder / f"{self.calls:06d}.results.safetensors"
        offsets = np.zeros(len(windows) + 1, dtype=np.int64)
        offsets[1:] = np.cumsum([len(window) for window in windows])
        save_file(
            {
                "tokens": np.fromiter(
                    (token for window in windows for token in window), np.int32, offsets[-1]
                ),
                "offsets": offsets,
                "continuation": np.asarray(continuation, dtype=np.int32),
            },
            str(requests),
            metadata={"format": REQUESTS_FORMAT, "values": "true" if tokens else "false"},
        )
        assert self.process.stdin is not None and self.process.stdout is not None
        try:
            self.process.stdin.write(f"{requests}\t{results}\n")
            self.process.stdin.flush()
            reply = self.process.stdout.readline()
        except BrokenPipeError:
            reply = ""
        status, _, detail = reply.strip().partition("\t")
        if status != "ok":
            code = self.process.poll()
            reason = detail or ("it exited" if code is None else f"it exited with {code}")
            raise RuntimeError(f"stoop-eval failed on {requests}: {reason}")

        # A result file of another layout or size would be read as scores without an error.
        with safe_open(str(results), "np") as file:
            layout = (file.metadata() or {}).get("format")
        scored = load_file(str(results))
        if layout != RESULTS_FORMAT:
            raise RuntimeError(f"{results} is {layout!r}, not {RESULTS_FORMAT}")
        expected = {"logprob": (len(windows), np.float32), "is_greedy": (len(windows), np.int32)}
        if tokens:
            for name in ("token_logprob", "entropy", "top1_logprob", "logprob_std"):
                expected[name] = (sum(continuation), np.float32)
            expected["rank"] = (sum(continuation), np.int64)
        for name, (count, dtype) in expected.items():
            if name not in scored or scored[name].shape != (count,) or scored[name].dtype != dtype:
                raise RuntimeError(f"{results}: {name} isn't {count} values of {dtype.__name__}")
        logprob = torch.from_numpy(scored["logprob"]).to(self.device)
        is_greedy = torch.from_numpy(scored["is_greedy"]).to(self.device).bool()
        values = None
        if tokens:
            # The scored tokens are each window's last ones, as the PyTorch path's buffer holds
            # each continuation's tokens one after another.
            token_ids = [
                window[len(window) - count :]
                for window, count in zip(windows, continuation, strict=True)
            ]
            values = TokenValues(
                lengths=tuple(continuation),
                token_ids=torch.tensor([t for ids in token_ids for t in ids], dtype=torch.int64),
                logprob=torch.from_numpy(scored["token_logprob"]).to(self.device),
                rank=torch.from_numpy(scored["rank"]).to(self.device),
                entropy=torch.from_numpy(scored["entropy"]).to(self.device),
                top1_logprob=torch.from_numpy(scored["top1_logprob"]).to(self.device),
                logprob_std=torch.from_numpy(scored["logprob_std"]).to(self.device),
            )
        if self._temporary is not None:
            requests.unlink()
            results.unlink()
        return logprob, is_greedy, values

    def close(self) -> None:
        """Ends the engine's process, killed if it hasn't exited a minute after its input closed, and removes the temporary folder."""
        try:
            if self.process.stdin is not None:
                try:
                    self.process.stdin.close()
                except BrokenPipeError:
                    pass  # It has already exited.
            try:
                self.process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        finally:
            if self._temporary is not None:
                self._temporary.cleanup()
