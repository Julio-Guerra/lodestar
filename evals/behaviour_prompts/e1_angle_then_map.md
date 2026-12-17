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

Split the behaviour's Then into its separate clauses. For each test method ({{TEST_NAMES}}), map each of its assertions to the Then clause it checks, and check that the assertion would actually fail if that clause were false (values compared exactly, boundaries named in the Then reached, nothing caught or mocked away). A test whose assertions map to no Then clause of this behaviour, or that cannot fail when its clause is false, does not protect the behaviour.

{{OUTPUT}}
