# pstack model configuration

This project's sheet. In this repository it replaces the user's pstack-models.md; ignore that sheet's lines.

Per-role model overrides for pstack skills. Each pstack SKILL.md names its defaults in a Models section; the values here override those defaults. Delete a line to fall back to the skill default. A value of `inherit-parent` or `auto` runs that role on the parent session's model (the `Agent` call omits `model`); an alias entry in a panel list still counts toward that panel's fan-out. A model may carry a reasoning effort, as in `opus @xhigh` (levels: low, medium, high, xhigh, max); the role's subagent then runs at that level, each entry of a panel list on its own. `default effort` sets the level for a value without one; `session` uses the runtime's platform mapping to start from the parent session's effort. `session hook: off` stops the pstack routing hook from injecting the poteto-mode mandate; any other value, or no line, leaves it on.

Tuned for a Pro plan: Sonnet does the volume, Opus only judges, smaller panels.

feature, refactoring: sonnet
bug-fix: sonnet
perf-issue: opus
hillclimb: opus
judgment and prose: opus
strongest judgment: opus
arena runners: opus, sonnet, haiku
arena cross-judge pool: sonnet, haiku, opus
swarm workers: sonnet
interrogate reviewers: opus, sonnet, haiku
thermos reviewers: sonnet
no-comments reviewer: haiku

default effort: session
session hook: on
