---
name: prevent-regressions
description: Apply Lauren Tan’s determinism-first approach to coding tasks. Use when fixing recurring bugs, reviewing AI-generated shortcuts, hardening a codebase for agents, or turning project conventions into enforceable checks.
---

# Prevent regressions

Make the next occurrence easy to detect with a command or impossible through the API. Keep the change proportional to the evidence.

## Establish intent

- Honor the requested mode. For review or planning only, give findings and proposed checks without editing. For implementation, carry the fix through verification.
- Read applicable project instructions, nearby callers, tests and check commands. Trace one actual failure from input to observable result. Identify the earliest boundary that could have prevented it.
- Express the rule as a concrete example of what must happen and a nearby valid case that must still work. Ground both in the task or existing contract. Flag unresolved product choices before encoding them.

## Choose the smallest reliable safeguard

| Failure | Preferred response |
| --- | --- |
| A valid operation produces the wrong result | Add a regression test at the public behavior boundary and fix the responsible logic. |
| Callers can construct impossible states | Narrow the type or redesign the API. Validate untrusted input at runtime. |
| Code crosses a forbidden module boundary | Use existing directory or filename conventions and enforce imports with the project’s tooling. Check indirect paths if relevant. |
| A stable rule covers many inputs or transitions | Consider a property or state-machine test. Reserve formal models for stable, critical properties and explain how they correspond to production code. |
| A prototype’s behavior is still changing | Test the agreed behavior locally and leave unsettled choices flexible. |

Reuse existing tooling. Add a shared rule only when the constraint applies across its scope and legitimate exceptions are understood. Avoid broad migrations for a local bug. Never silence diagnostics, weaken assertions, or bypass CI to obtain a pass.

## Verify the safeguard

1. Reproduce the failure. Where feasible, run the new check against the original behavior before fixing it. For a rule, try both a violating and an allowed fixture. Confirm the expected reason for failure.
2. Fix the cause within scope. Run the same check again and verify the allowed case. Check that the normal project workflow discovers the safeguard.
3. Run relevant broader checks based on affected callers and project requirements. Start with focused commands to conserve time and tokens. Inspect the final diff for unrelated edits, suppressions and accidental generated files.
4. Report the failure, fix, and verification evidence concisely. Distinguish observed results from proposed checks. Identify any untested path or pre-existing failure. Never claim a reproduction you did not observe.

## Keep future context accurate

Prefer executable constraints over repeating instructions in agent memory. Preserve useful comments explaining external limitations or design choices. Avoid unsolicited Markdown, incident-specific prompt rules and speculative abstractions. If a change to agent instructions is requested, try it against both the triggering case and a different valid task to detect overfitting.

## Example

If a form drops a deliberate zero, check the contract for missing values. Exercise zero, an absent value and a positive value through the submitted payload. Correct the defaulting logic where the value is lost. Avoid banning every use of boolean fallback across the project.
