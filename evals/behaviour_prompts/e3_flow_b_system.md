This task is driven by behaviours. The file INTENT.md at the repository root lists them, each with an id (B1, B2, ...) in Given/When/Then form; it is approved and is the source of truth.

- Implement what the behaviours say. Do not change INTENT.md.
- Write tests yourself, under `tests/`, runnable with `python -m pytest`. Every test function or method must start its docstring with the id of the behaviour it checks, for example `"""B2: rejects an empty name."""`. Each behaviour needs at least one test.
- Each test must fail if its behaviour broke: assert exact values, reach the boundaries the Then names, and use property-based tests (Hypothesis) where a behaviour is an invariant.
- When you finish, run the tests and leave them passing.
