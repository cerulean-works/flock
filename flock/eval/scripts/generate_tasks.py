"""Writes the generated exact-answer tasks: arithmetic, algebra, word problems and the output of short Python programs, each in English and Traditional Chinese, as one parquet file per family, language and split, with the dataset card that names them.

    uv run python flock/eval/scripts/generate_tasks.py OUT

A family's numbers come from `Random(f"{VERSION}:{family}:{split}")`, so a version always writes the same rows, and the two languages of a family hold the same problems in the same order: only the wording differs. Answers are computed here, never by running a program. The Traditional Chinese wording is written for this set, not translated.
"""

import random
from collections.abc import Callable
from pathlib import Path

import click
import pyarrow as pa
import pyarrow.parquet as pq

VERSION = "v0"
SPLITS = {"test": 1000, "train": 5}
LANGUAGES = ("en", "zh_hant")

# A problem is its wording in each language and its answer.
Problem = tuple[dict[str, str], str]


def add(rng: random.Random) -> Problem:
    digits = rng.choice((2, 3, 4))
    a, b = (rng.randrange(10 ** (digits - 1), 10**digits) for _ in range(2))
    return {"en": f"What is {a} + {b}?", "zh_hant": f"{a} 加 {b} 等於多少？"}, str(a + b)


def subtract(rng: random.Random) -> Problem:
    digits = rng.choice((2, 3, 4))
    a, b = sorted(rng.randrange(10 ** (digits - 1), 10**digits) for _ in range(2))
    return {"en": f"What is {b} - {a}?", "zh_hant": f"{b} 減 {a} 等於多少？"}, str(b - a)


def multiply(rng: random.Random) -> Problem:
    left, right = rng.choice(((2, 1), (2, 2), (3, 1)))
    a = rng.randrange(10 ** (left - 1), 10**left)
    b = rng.randrange(max(2, 10 ** (right - 1)), 10**right)
    return {"en": f"What is {a} * {b}?", "zh_hant": f"{a} 乘以 {b} 等於多少？"}, str(a * b)


def divide(rng: random.Random) -> Problem:
    b, quotient = rng.randrange(2, 20), rng.randrange(2, 100)
    a = b * quotient
    return {"en": f"What is {a} / {b}?", "zh_hant": f"{a} 除以 {b} 等於多少？"}, str(quotient)


def expression(rng: random.Random) -> Problem:
    a, b, c = (rng.randrange(1, 21) for _ in range(3))
    # Each form as English writes it, as a Taiwanese textbook writes it, and its value.
    forms = (
        (f"{a} + {b} * {c}", f"{a} + {b} × {c}", a + b * c),
        (f"{a} * {b} - {c}", f"{a} × {b} - {c}", a * b - c),
        (f"({a} + {b}) * {c}", f"({a} + {b}) × {c}", (a + b) * c),
        (f"{a} - {b} + {c}", f"{a} - {b} + {c}", a - b + c),
    )
    en, zh, value = rng.choice(forms)
    return {"en": f"What is {en}?", "zh_hant": f"計算 {zh} 的值。"}, str(value)


def linear(rng: random.Random) -> Problem:
    a, x, b = rng.randrange(2, 10), rng.randrange(-10, 21), rng.randrange(1, 31)
    equation = f"{a}x + {b} = {a * x + b}"
    return {
        "en": f"Solve {equation}. What is x?",
        "zh_hant": f"解方程式 {equation}，x 等於多少？",
    }, str(x)


def word(rng: random.Random) -> Problem:
    names = rng.choice((("Alice", "小明"), ("Ben", "小華"), ("Chloe", "阿美"), ("David", "志豪")))
    en_name, zh_name = names
    a, b = rng.randrange(10, 100), rng.randrange(2, 10)
    templates = (
        (
            f"{en_name} has {a} marbles and gets {b} more. How many marbles does {en_name} have now?",
            f"{zh_name}有 {a} 顆彈珠，又拿到 {b} 顆。{zh_name}現在有幾顆彈珠？",
            a + b,
        ),
        (
            f"A shop had {a} apples and sold {b} of them. How many apples are left?",
            f"水果店原本有 {a} 顆蘋果，賣掉了 {b} 顆，還剩下幾顆？",
            a - b,
        ),
        (
            f"Each box holds {a} pencils. How many pencils are in {b} boxes?",
            f"每盒有 {a} 枝鉛筆，{b} 盒一共有幾枝鉛筆？",
            a * b,
        ),
        (
            f"{en_name} has {a} dollars and buys a book for {b} dollars. How many dollars are left?",
            f"{zh_name}有 {a} 元，買了一本 {b} 元的書，還剩下多少元？",
            a - b,
        ),
    )
    en, zh, value = rng.choice(templates)
    return {"en": en, "zh_hant": zh}, str(value)


def program(code: str) -> dict[str, str]:
    """A program's question in each language."""
    fenced = f"```python\n{code}\n```"
    return {
        "en": f"What does this Python program print?\n{fenced}",
        "zh_hant": f"下面這段 Python 程式會印出什麼？\n{fenced}",
    }


def python_arithmetic(rng: random.Random) -> Problem:
    value = rng.randrange(1, 21)
    lines = [f"x = {value}"]
    for _ in range(rng.choice((2, 3))):
        op, operand = rng.choice("+-*"), rng.randrange(1, 10)
        lines.append(f"x = x {op} {operand}")
        value = {"+": value + operand, "-": value - operand, "*": value * operand}[op]
    lines.append("print(x)")
    return program("\n".join(lines)), str(value)


def python_list(rng: random.Random) -> Problem:
    xs = [rng.randrange(0, 50) for _ in range(rng.randrange(4, 7))]
    i = rng.randrange(len(xs))
    calls = (
        ("sum(xs)", sum(xs)),
        ("max(xs)", max(xs)),
        ("min(xs)", min(xs)),
        ("len(xs)", len(xs)),
        (f"xs[{i}]", xs[i]),
        (f"sorted(xs)[{i}]", sorted(xs)[i]),
    )
    call, value = rng.choice(calls)
    return program(f"xs = {xs}\nprint({call})"), str(value)


def python_string(rng: random.Random) -> Problem:
    s = "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randrange(4, 8)))
    i = rng.randrange(len(s) - 1)
    j = rng.randrange(i + 1, len(s) + 1)
    calls = (
        ("s[::-1]", s[::-1]),
        ("s.upper()", s.upper()),
        (f"s[{i}:{j}]", s[i:j]),
        ("len(s)", str(len(s))),
        ("s * 2", s * 2),
    )
    call, value = rng.choice(calls)
    return program(f's = "{s}"\nprint({call})'), value


# Each family by area, as its subset names it.
FAMILIES: dict[str, Callable[[random.Random], Problem]] = {
    "add": add,
    "subtract": subtract,
    "multiply": multiply,
    "divide": divide,
    "expression": expression,
    "linear": linear,
    "word": word,
    "py_arithmetic": python_arithmetic,
    "py_list": python_list,
    "py_string": python_string,
}


@click.command()
@click.argument("out", type=click.Path(path_type=Path))
def main(out: Path) -> None:
    """Write every family's splits in both languages, and README.md, under OUT."""
    configs = []
    for family, make in FAMILIES.items():
        for split, size in SPLITS.items():
            rng = random.Random(f"{VERSION}:{family}:{split}")
            problems = [make(rng) for _ in range(size)]
            for language in LANGUAGES:
                rows = {
                    "id": [f"{family}/{split}/{index}" for index in range(size)],
                    "question": [question[language] for question, _ in problems],
                    "answer": [answer for _, answer in problems],
                }
                path = out / f"{family}_{language}" / f"{split}.parquet"
                path.parent.mkdir(parents=True, exist_ok=True)
                pq.write_table(pa.table(rows), path)
        configs += [f"{family}_{language}" for language in LANGUAGES]

    card = ["---", "configs:"]
    for config in configs:
        card.append(f"- config_name: {config}\n  data_files:")
        card += [f"  - split: {split}\n    path: {config}/{split}.parquet" for split in SPLITS]
    card += [
        "---",
        "",
        f"# Generated exact-answer tasks, {VERSION}",
        "",
        (
            "Arithmetic, algebra, word problems and the output of short Python programs, written by"
            " flock's `flock/eval/scripts/generate_tasks.py` at this version. Each subset is one"
            " family in English (`_en`) or Traditional Chinese (`_zh_hant`); the two hold the same"
            " problems in the same order. `test` is scored, `train` holds the few-shot examples."
            " Screening candidates only: provisional, not part of any suite."
        ),
        "",
    ]
    (out / "README.md").write_text("\n".join(card))


if __name__ == "__main__":
    main()
