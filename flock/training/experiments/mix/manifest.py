import hashlib
import json
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from flock.training.core.datasets.utils import DatasetConfig
from flock.training.experiments.mix.recipe import MixSource


class ManifestSource(BaseModel):
    """One source of a pinned recipe: the rows it holds at one version, their tokens and how often a run reads them.

    Args:
        uri (`str`): Local path or Lance object-storage URI.
        tag (`str`, *optional*): Tag the recipe reads, which must still name `version`; `None` reads `version` itself.
        version (`int`): Lance version the rows were counted at.
        rows (`int`): Kept rows at that version.
        passes (`int`, *optional*, defaults to `1`): Times each row is read.
        column (`str`, *optional*, defaults to `"text"`): The source's text column.
        tokens (`dict[str, int]`): Tokens of all kept rows with no special tokens, per tokenizer (`"repo@revision"`); at least one tokenizer.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    uri: str
    tag: str | None = None
    version: int = Field(ge=1)
    rows: int = Field(ge=0)
    passes: int = Field(default=1, ge=1)
    column: str = "text"
    tokens: dict[str, Annotated[int, Field(ge=0)]] = Field(min_length=1)


class MixManifest(BaseModel):
    """A recipe pinned to counted versions of its sources, with the targets and shares its passes give.

    A row of `n` tokens gives `n + 1` targets (BOS and EOS around the text, less one), so a source gives `passes * (tokens + rows)`. `targets` and `shares` are derived from the sources: build a manifest with [`MixManifest.pin`], and a file whose totals or shares differ from its counts is refused on load. Open the recipe with [`open_stream`] and `manifest=`, which refuses sources that moved; [`StreamTrainer`] records `digest` in the checkpoint and the tracker config.

    Args:
        sources (`tuple[ManifestSource, ...]`): Non-empty sources, in recipe order, all counted with the same tokenizers.
        targets (`dict[str, int]`): Targets of all passes of all sources, per tokenizer.
        shares (`dict[str, tuple[float, ...]]`): Each source's share of `targets`, in source order, per tokenizer.
        counts (`str`): Where the token counts come from, for example the SHA-256 of their receipts.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    sources: tuple[ManifestSource, ...] = Field(min_length=1)
    targets: dict[str, int]
    shares: dict[str, tuple[float, ...]]
    counts: str

    @staticmethod
    def _derive(
        sources: tuple[ManifestSource, ...],
    ) -> tuple[dict[str, int], dict[str, tuple[float, ...]]]:
        """Targets and shares per tokenizer, from each source's tokens, rows and passes."""
        if not sources:
            raise ValueError("a manifest needs at least one source")
        tokenizers = sources[0].tokens.keys()
        if any(source.tokens.keys() != tokenizers for source in sources):
            raise ValueError("every source of a manifest needs counts for the same tokenizers")
        targets, shares = {}, {}
        for tokenizer in tokenizers:
            per_source = [s.passes * (s.tokens[tokenizer] + s.rows) for s in sources]
            targets[tokenizer] = sum(per_source)
            if not targets[tokenizer]:
                raise ValueError("a manifest's sources hold no targets, so shares are undefined")
            shares[tokenizer] = tuple(t / targets[tokenizer] for t in per_source)
        return targets, shares

    @classmethod
    def pin(cls, sources: tuple[ManifestSource, ...], counts: str) -> Self:
        """Build a manifest whose targets and shares are those its sources give."""
        targets, shares = cls._derive(sources)
        return cls(sources=sources, targets=targets, shares=shares, counts=counts)

    @classmethod
    def load(cls, path: str | Path) -> Self:
        """Read a manifest from a JSON file."""
        return cls.model_validate_json(Path(path).read_text())

    @model_validator(mode="after")
    def _match_counts(self) -> Self:
        if (self.targets, self.shares) != self._derive(self.sources):
            raise ValueError("manifest targets or shares differ from what its sources give")
        return self

    @property
    def recipe(self) -> tuple[MixSource, ...]:
        """The sources as a recipe reads them, each at its tag or else its version."""
        return tuple(
            MixSource(
                dataset=DatasetConfig(uri=s.uri, version=s.tag if s.tag is not None else s.version),
                passes=s.passes,
                column=s.column,
            )
            for s in self.sources
        )

    @property
    def digest(self) -> str:
        """SHA-256 of the manifest's content, whatever the key order of the file it came from."""
        return hashlib.sha256(
            json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()
