# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

## 5. Comments and Docstrings

**Comment only what the code can't say. State facts, not instructions.**

Write code comments, runtime messages, and commit messages in English.

Comments:
- Keep each comment to one line, on the line it applies to, phrased as a statement of fact.
- Valid subjects: library or platform constraints; why a value is needed when changing it would break something silently; where a constant or threshold came from (measurement, statistics, documentation).
- Don't restate what the code does, write comments as instructions, or leave commented-out code.
- Put rules that contributors must follow in the project instructions (CLAUDE.md or AGENTS.md), not in code comments.

```python
timeout = 20  # set timeout to 20                           <- Bad: restates the code
timeout = 20  # always keep this above 15!                  <- Bad: instruction
timeout = 20  # seconds; slowest measured startup was 14 s  <- Good: unit and source
```

Docstrings:
- State only the contract that the signature doesn't show: units, shapes, what `None` or `inf` means.

File headers (purpose, public interface with inputs and outputs, side effects):
- The header is only a description; the code is the source of truth. When you change the code, update the header to match.
- If the header and the code already disagree, fix the header to match the code. If the code looks like the one that is wrong, change neither and report it.
- Don't add a header to a small file whose name already makes its role clear.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.