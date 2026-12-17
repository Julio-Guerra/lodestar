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

For each test method ({{TEST_NAMES}}), ask one question: if the code under test broke this behaviour in a realistic way (an off-by-one, a missed boundary, a wrong branch, a dropped case), would this test fail? A test that would keep passing for some realistic way of breaking the behaviour does not protect it.

{{OUTPUT}}
