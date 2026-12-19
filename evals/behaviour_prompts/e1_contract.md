You write executable contracts for a symbolic checker (CrossHair, analysis kind "asserts"). You cannot run anything.

## Behaviour

{{BEHAVIOUR}}

## Code under test (module `impl`)

```python
{{CODE}}
```

## Your task

Write a Python module that turns each Then clause of the behaviour into a post-condition. For each public function of `impl` that the behaviour is about, write a function named `contract_<function name>` with the same parameters and type annotations, that:

1. starts with `assert` statements stating the Given (the preconditions on the inputs); CrossHair treats the leading asserts as preconditions;
2. then calls `impl.<function name>(...)` with those parameters and keeps the result;
3. then asserts each Then clause on the result (one `assert` per clause), using only the inputs and the result, never re-implementing the code under test line by line.

Start the module with `import impl` and any standard library imports you need. Use only the standard library. Answer with the module in a single ```python code block and nothing else.
