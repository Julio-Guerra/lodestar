You write executable contracts for a symbolic checker (CrossHair). You cannot run anything.

## Behaviours

{{BEHAVIOURS}}

## Signature of the function they describe

```python
{{SIGNATURE}}
```

## Your task

For each behaviour id ({{IDS}}), write two pure functions using only the standard library:

- `pre_<id>({{PARAMS}}) -> bool`: true when the behaviour's Given and When apply to these inputs;
- `post_<id>({{PARAMS}}, result) -> bool`: true when `result` satisfies the behaviour's Then for these inputs.

Do not implement the function itself. Write only what each behaviour says; do not settle what it leaves open. Answer with the module in a single ```python code block and nothing else.
