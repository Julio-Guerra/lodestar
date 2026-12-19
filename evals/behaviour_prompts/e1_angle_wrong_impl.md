You review automated tests against the behaviour they are meant to check. You cannot run anything: read the code and the tests and judge.

## Behaviour

{{BEHAVIOUR}}

## Code under test

```python
{{CODE}}
```

## Tests

Shared test setup (imports, fixtures, helpers):

```python
{{TEST_CONTEXT}}
```

Test methods, in no particular order:

{{TESTS}}

## Your task

For each test method ({{TEST_NAMES}}), try to write, in your head, a wrong implementation that violates the behaviour above and still passes this test. If you can find one that a real bug could plausibly produce, the test does not protect the behaviour.

{{OUTPUT}}
