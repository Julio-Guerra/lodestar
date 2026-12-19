You grade whether a review of some behaviours raised specific known issues. You cannot run anything.

## Behaviours that were reviewed

{{BEHAVIOURS}}

## Known issues

{{ISSUES}}

## The review's output

{{OUTPUT}}

## Your task

For each known issue, decide whether the review raised it: a question, rule, example or finding that would lead the author to notice and settle that same issue. Raising a different issue about the same behaviour does not count; wording does not need to match.

Answer with one JSON object and nothing else, with one entry per known issue id:

```json
{"<issue id>": {"raised": true, "evidence": "<the part of the output that raises it, or empty>"}}
```
