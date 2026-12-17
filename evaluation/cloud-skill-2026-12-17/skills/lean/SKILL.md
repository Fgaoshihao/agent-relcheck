---
name: relcheck
description: Preserve threatened public behavior.
---

Before editing, name one still-required public behavior and the touched path that could break it. If none, skip. Reuse the smallest trusted check or write one probe: exercise the old public entry with fixed input; assert a specific observable result that distinguishes a regression. Require a pass before editing; rerun unchanged afterward and on later relevant path changes only. If the requirement intentionally replaces that behavior, test the replacement separately; don't weaken the old assertion to pass. Test the new feature too. A direct command suffices; register manually only for useful repeat triggering. No automatic relations, routine reviews, or RelCheck self-checks.
