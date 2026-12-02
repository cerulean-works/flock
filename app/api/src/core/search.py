import re
from dataclasses import dataclass
from typing import Any

from app.api.src.core.store import RUN_COLUMNS, Org, Project, Run, Store

# The web's search, ported so the server ranks runs as the compare pickers do (035, D257):
# `app/web/src/lib/search.ts` and bits-ui 2.19.5's `computeCommandScore`, the cmdk command score.
SEPARATORS = re.compile(r"[-_.\s/]+")
# cmdk's word breaks: a jump after one of these scores as a new word.
GAPS = re.compile(r"[\\/_+.#\"@\[({&]")
SPACES = re.compile(r"[\s-]")


def command_score(command: str, search: str, keywords: list[str] | None = None) -> float:
    """bits-ui's ``computeCommandScore``: how well ``search`` abbreviates ``command`` (or its
    keywords), 0 to 1. A continuous match scores 1; a match at a word's start, a jump between
    words, a skipped or transposed letter and a case mismatch each cost a little more."""
    if keywords:
        command = f"{command} {' '.join(keywords)}"
    lower = SPACES.sub(" ", command.lower())
    lower_search = SPACES.sub(" ", search.lower())
    memo: dict[tuple[int, int], float] = {}

    def char(text: str, index: int) -> str:
        # JavaScript's charAt: an empty string out of range, a negative index included.
        return text[index] if 0 <= index < len(text) else ""

    def inner(at: int, typed: int) -> float:
        if typed == len(search):
            return 1.0 if at == len(command) else 0.99
        if (at, typed) in memo:
            return memo[(at, typed)]
        wanted = char(lower_search, typed)
        index = lower.find(wanted, at)
        high = 0.0
        while index >= 0:
            score = inner(index + 1, typed + 1)
            if score > high:
                if index == at:
                    score *= 1.0
                elif GAPS.match(char(command, index - 1)):
                    score *= 0.8
                    breaks = GAPS.findall(command[at : max(at, index - 1)])
                    if breaks and at > 0:
                        score *= 0.999 ** len(breaks)
                elif SPACES.match(char(command, index - 1)):
                    score *= 0.9
                    breaks = SPACES.findall(command[at : max(at, index - 1)])
                    if breaks and at > 0:
                        score *= 0.999 ** len(breaks)
                else:
                    score *= 0.17
                    if at > 0:
                        score *= 0.999 ** (index - at)
                if char(command, index) != char(search, typed):
                    score *= 0.9999
            next_typed = char(lower_search, typed + 1)
            if (score < 0.1 and char(lower, index - 1) == next_typed) or (
                next_typed == char(lower_search, typed) and char(lower, index - 1) != wanted
            ):
                transposed = inner(index + 1, typed + 2)
                score = max(score, transposed * 0.1)
            high = max(high, score)
            index = lower.find(wanted, index + 1)
        memo[(at, typed)] = high
        return high

    return inner(0, 0)


def near(a: str, b: str, most: int) -> bool:
    """At most ``most`` edits apart: insert, delete, change, or swap two neighbours."""
    if abs(len(a) - len(b)) > most:
        return False
    rows = [list(range(len(b) + 1))]
    for i in range(1, len(a) + 1):
        rows.append([i])
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            best = min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                best = min(best, rows[i - 2][j - 2] + 1)
            rows[i].append(best)
        if min(rows[i]) > most:
            return False
    return rows[len(a)][len(b)] <= most


@dataclass(frozen=True)
class SearchTerms:
    """What's typed: its quoted phrases and its other words, lower case, as ``parseSearch``."""

    phrases: list[str]
    words: list[str]

    @classmethod
    def parse(cls, search: str) -> SearchTerms:
        phrases: list[str] = []

        def take(match: re.Match[str]) -> str:
            if match[1].strip():
                phrases.append(match[1].strip().lower())
            return " "

        # An unclosed quote takes the rest as its phrase.
        rest = re.sub(r'"([^"]*)("|$)', take, search)
        return cls(phrases, rest.lower().split())


def search_score(search: str, label: str, keywords: list[str]) -> float:
    """A row's score for what's typed, 0 to 1 (0: no match), as the web's ``searchScore``: each
    word on its own and in any order, separators ignored inside a word, a quoted phrase whole,
    and a typo or two forgiven."""
    terms = SearchTerms.parse(search)
    if not terms.phrases and not terms.words:
        return 1.0
    text = " ".join([label, *keywords])
    if not terms.phrases:
        whole = command_score(label, search.strip(), keywords)
        if whole > 0:
            return whole
    spaced = f" {SEPARATORS.sub(' ', text.lower()).strip()} "
    for phrase in terms.phrases:
        if SEPARATORS.sub(" ", phrase).strip() not in spaced:
            return 0.0
    each = []
    for word in terms.words:
        score = command_score(label, word, keywords)
        bare = SEPARATORS.sub("", word.lower())
        if score == 0 and bare and bare in SEPARATORS.sub("", text.lower()):
            score = 0.85
        # A typo'd word matches a word of the row, or its start: none under 4 letters.
        typos = 2 if len(bare) >= 8 else 1 if len(bare) >= 4 else 0
        if score == 0 and typos:
            for part in SEPARATORS.split(text.lower()):
                if near(bare, part, typos) or near(bare, part[: len(bare)], typos):
                    score = 0.25
                    break
        if score == 0:
            return 0.0
        each.append(score)
    if not each:
        return 0.9
    product = 1.0
    for score in each:
        product *= score
    return 0.9 * product ** (1 / len(each))


def loose(word: str) -> str:
    """A word as a PostgreSQL regex allowing a separator between its letters (``filters.ts``)."""
    letters = SEPARATORS.sub("", word.lower()) or word.lower()
    return r"[-_./\s]?".join(re.escape(letter) for letter in letters)


async def search_runs(
    store: Store, org: Org, projects: list[Project], q: str, limit: int
) -> list[dict[str, Any]]:
    """Runs of ``projects`` (``org``'s, all readable by the caller) for what's typed, best
    match first, then the newest (D257). Each word, or quoted phrase, must match the run's
    name or id as Flock's own search does; they are then ranked by the web's score over the
    name, id, project and model. With nothing typed, the newest."""
    terms = SearchTerms.parse(q)
    patterns = [
        r"[-_./\s]+".join(re.escape(part) for part in SEPARATORS.sub(" ", phrase).split())
        for phrase in terms.phrases
    ]
    patterns += [loose(word) for word in terms.words]
    # Every run matching each pattern is a candidate, newest first, up to a bound a page of
    # results never needs past.
    records = await store.db.fetch(
        f"SELECT {RUN_COLUMNS}, (SELECT v.txt FROM run_values v WHERE v.run_pk = r.pk "
        "AND v.key = 'config.model') FROM runs r WHERE r.project_pk = ANY($1) "
        "AND r.deleted_at IS NULL AND NOT EXISTS (SELECT FROM unnest($2::text[]) p "
        "WHERE NOT (r.name ~* p OR coalesce(r.display_name, '') ~* p)) "
        "ORDER BY r.created_at DESC, r.pk DESC LIMIT $3",
        [project.pk for project in projects],
        patterns,
        2000 if patterns else limit,
    )
    by_pk = {project.pk: project for project in projects}
    found = []
    for record in records:
        run = Run.load(record, by_pk[record[1]])
        model = record[28]
        keywords = [run.name, run.project.name, *([model] if model else [])]
        score = search_score(q, run.display_name or run.name, keywords) if patterns else 1.0
        found.append((max(score, 1e-3), run, model))
    # Every candidate matched Flock's own search, so one the typo-forgiving score misses still
    # shows, last.
    found.sort(key=lambda item: (-item[0], -item[1].created_at))
    return [
        {
            "entity": org.name,
            "project": run.project.name,
            "id": run.name,
            "display_name": run.display_name,
            "created_at": run.created_at,
            "state": run.state,
            "job_type": run.job_type,
            "model": model,
            "score": score,
        }
        for score, run, model in found[:limit]
    ]
