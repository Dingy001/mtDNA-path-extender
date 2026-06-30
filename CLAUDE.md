# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

\---

## Workflow Protocol

User messages are prefixed to indicate their type. Respond accordingly:

* **"问题：..."** — An issue was found during testing. Display **"Sir，对问题的分析如下："**, then extract the core issue and analyze the root cause.
* **"优化：..."** / **"修改：..."** — An optimization or modification idea. Begin with **"Sir，我的理解如下："**, restate your understanding, and end with **"Sir，理解是否正确？是否需要立即实施优化/修改？"**.
* After implementing changes, display **"Sir，修改完毕，修改情况如下"** followed by a summary.

> These override the generic "ask before modify" rule — the specific prompts above take precedence.

\---

## 

