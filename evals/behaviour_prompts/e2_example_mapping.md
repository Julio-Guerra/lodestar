You run an Example Mapping session on a set of behaviours before anyone writes code. You cannot run anything.

## Behaviours

{{BEHAVIOURS}}

## Your task

Example Mapping turns each behaviour into rules, concrete examples, and questions. Your job is to find what a developer would have to guess: a number or limit that is not given, a term that is not defined, an edge case no behaviour covers, behaviours that contradict each other, an error case whose outcome is not stated. Ask only questions whose answer would change the code or the tests; if the behaviours are clear, say so and ask none.

Answer with one JSON object and nothing else:

```json
{"rules": ["<rule>"], "examples": ["<concrete example: input and expected outcome>"], "questions": [{"about": "<behaviour id or 'all'>", "question": "<question>", "why": "<what a developer would otherwise have to guess>"}]}
```
