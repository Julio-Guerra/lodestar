#!/usr/bin/env python3
"""Merges pasted Lodestar insights digests and prints the median and mean of each measure, by flow.

Usage: python3 evals/compare_insights.py FILE [FILE...]

Each file holds one or more digests as `intent.py insights` (or /lodestar:insights, or /lodestar:close) prints
them: whatever prose around them, the JSON block that follows the line `--- insights json ---` is read. Every
numeric measure of a flow (approvals, restarts, review rounds, tokens, time to green, agreement per model
pair...) is compared under a dotted name such as `agents.tokens` or `agreement.haiku/sonnet.share`. A measure
missing or null in a digest is left out of that measure's count, never read as zero.

Exit codes: 0 compared; 2 an input can't be read, holds no digest, or holds a digest whose JSON is broken.
Standard library only, no network.
"""
import json, statistics, sys
from pathlib import Path

MARK = "--- insights json ---"


def digests_in(text):
    """The JSON objects that follow each marker line in `text`. A code fence opening right after the marker is
    skipped. Raises ValueError on a marker not followed by a JSON object."""
    out, decoder, pos = [], json.JSONDecoder(), 0
    while True:
        i = text.find(MARK, pos)
        if i < 0:
            return out
        j = i + len(MARK)
        rest = text[j:].lstrip()
        if rest.startswith("```"):
            rest = rest.split("\n", 1)[1].lstrip() if "\n" in rest else ""
        start = len(text) - len(rest)
        value, end = decoder.raw_decode(text, start)
        if not isinstance(value, dict) or not isinstance(value.get("flows"), dict):
            raise ValueError(f"the block after the marker at offset {i} is not a digest (no \"flows\" object)")
        out.append(value)
        pos = end


def flatten(value, prefix=""):
    """{dotted name: number} for every numeric leaf of `value` (booleans and nulls left out)."""
    out = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        out[prefix] = value
    return out


def fmt(x):
    """A number without trailing zeros: 2, 0.5, 1.33."""
    return f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def main(argv):
    """Prints the comparison of the digests in the files `argv`; returns the exit code."""
    if not argv:
        sys.stderr.write("usage: compare_insights.py FILE [FILE...] (files holding pasted insights digests)\n")
        return 2
    digests = []
    for name in argv:
        try:
            found = digests_in(Path(name).read_text(errors="replace"))
        except OSError as e:
            sys.stderr.write(f"{name}: can't be read ({e.strerror or e})\n")
            return 2
        except ValueError as e:
            sys.stderr.write(f"{name}: broken digest JSON after `{MARK}`: {e}\n")
            return 2
        if not found:
            sys.stderr.write(f"{name}: no digest (no line `{MARK}` followed by its JSON)\n")
            return 2
        digests += found
    values = {}   # flow -> measure -> [numbers]
    for d in digests:
        for flow, stats in d["flows"].items():
            for measure, v in flatten(stats).items():
                values.setdefault(str(flow), {}).setdefault(measure, []).append(v)
    print(f"{len(digests)} digest(s) from {len(argv)} file(s).")
    for flow in sorted(values):
        n_flow = sum(1 for d in digests if flow in d["flows"])
        print(f"\nFlow {flow} ({n_flow} digest{'s' if n_flow != 1 else ''}):")
        width = max(len(m) for m in values[flow])
        for measure in sorted(values[flow]):
            xs = values[flow][measure]
            n = len(xs)
            print(f"  {measure.ljust(width)} : median {fmt(statistics.median(xs))}, mean {fmt(statistics.mean(xs))}"
                  f" ({n} digest{'s' if n != 1 else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
