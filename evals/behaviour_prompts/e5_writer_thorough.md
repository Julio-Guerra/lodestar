You write automated tests for one behaviour of a Python module. You cannot run anything.

## Behaviour

{{BEHAVIOUR}}

## Implementation

```python
{{CODE}}
```

## How the tests import it

The tests run with Python's `unittest`. They import the code under test like this, and only like this:

```python
{{IMPORT}}
```

## Your task

Write a test module for this behaviour. Test every clause of the behaviour: each Given, When and Then, every boundary and every example it names.

Answer with the whole test module in one ```python block and nothing else. Put the tests in `unittest.TestCase` classes, one method per test, each method name starting with `test_`.
