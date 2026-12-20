"""Scoring on stoop-eval, a forward-only engine on stoop's kernels, in place of PyTorch: [`~eval.model.ScoringModel`] still tokenizes, cuts windows and computes every metric, and the engine only returns each window's log-probabilities."""

import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import torch
from safetensors.numpy import load_file, save_file

from flock.eval.requests import TokenValues

REQUESTS_FORMAT = "stoop-eval-requests/1"
RESULTS_FORMAT = "stoop-eval-results/1"


class StoopEngine:
    """
    One `stoop-eval serve` process holding one exported model on the GPU, which scores request files one at a time.

    A request file holds token windows, each a context's last tokens and then its continuation, the window [`~eval.model.ScoringModel`] would put through PyTorch, and how many of each window's last tokens are scored. The engine writes a result file beside it: each window's summed log-probability, whether every scored token is the greedy one and, when asked, each scored token's values. Both are safetensors files with a `format` in their metadata.

    Args:
        binary (`Path`):
            The `stoop-eval` executable, built with its `gpu` feature.
        folder (`Path`):
            The exported model: `config.json` of a Llama model and one `model.safetensors`.
        batch_tokens (`int`):
            The most tokens in one forward pass.
        keep (`Path`, *optional*):
            A folder to keep every request and result file in, numbered in order. A temporary folder, removed by [`close`], if not given.

    Raises:
        `RuntimeError`: if the engine exits before it says it is ready, as it does for a model it can't run.
    """

    def __init__(
        self, binary: Path, folder: Path, batch_tokens: int, keep: Path | None = None
    ) -> None:
        self._temporary = None
        if keep is None:
            self._temporary = tempfile.TemporaryDirectory(prefix="stoop-eval-")
            keep = Path(self._temporary.name)
        self.folder = keep
        self.folder.mkdir(parents=True, exist_ok=True)
        self.calls = 0
        self.process = subprocess.Popen(
            [str(binary), "serve", "--model", str(folder), "--batch-tokens", str(batch_tokens)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert self.process.stdout is not None  # Opened as a pipe above.
        ready = self.process.stdout.readline().strip()
        if ready != "ready":
            self.close()
            raise RuntimeError(f"stoop-eval exited before it was ready: {ready!r}")

    def score(
        self,
        windows: Sequence[list[int]],
        continuation: Sequence[int],
        device: torch.device,
        tokens: bool,
    ) -> tuple[torch.Tensor, torch.Tensor, TokenValues | None]:
        """Each window's summed continuation log-probability (FP32) and whether its continuation is the greedy one, on `device`, in order, and with `tokens` each continuation's per-token values, as [`~eval.model.ScoringModel`]'s PyTorch path returns them. `windows[i]` ends with its `continuation[i]` scored tokens."""
        if not windows:
            empty = torch.zeros(0, device=device)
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
        self.process.stdin.write(f"{requests}\t{results}\n")
        self.process.stdin.flush()
        status, _, detail = self.process.stdout.readline().strip().partition("\t")
        if status != "ok":
            raise RuntimeError(f"stoop-eval failed on {requests}: {detail or 'it exited'}")

        scored = load_file(str(results))
        logprob = torch.from_numpy(scored["logprob"]).to(device)
        is_greedy = torch.from_numpy(scored["is_greedy"]).to(device).bool()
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
                logprob=torch.from_numpy(scored["token_logprob"]).to(device),
                rank=torch.from_numpy(scored["rank"]).to(device),
                entropy=torch.from_numpy(scored["entropy"]).to(device),
                top1_logprob=torch.from_numpy(scored["top1_logprob"]).to(device),
                logprob_std=torch.from_numpy(scored["logprob_std"]).to(device),
            )
        if self._temporary is not None:
            requests.unlink()
            results.unlink()
        return logprob, is_greedy, values

    def close(self) -> None:
        """Ends the engine's process and removes the temporary folder."""
        if self.process.stdin is not None:
            self.process.stdin.close()
        self.process.wait()
        if self._temporary is not None:
            self._temporary.cleanup()
