## Answer format

Answer with one JSON object and nothing else, keyed by test method name, covering every test listed above:

```json
{"tests": {"<test method name>": {"verdict": "tests_behaviour", "summary": "<one sentence>"}}}
```

- `verdict` is one of:
  - `tests_behaviour`: the test checks what the behaviour's Then promises, so an implementation that breaks the behaviour would make it fail;
  - `weak`: the test is linked to this behaviour but an implementation that breaks the behaviour could still pass it (for example it asserts too little, only the easy case, mocks the unit away, or hides a failure);
  - `off_target`: the test checks something other than this behaviour.
- `summary` is one plain sentence saying what the test actually checks, for a human who will not read the test.
