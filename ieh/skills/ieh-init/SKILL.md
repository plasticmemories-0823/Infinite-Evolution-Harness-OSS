---
name: ieh-init
description: "Initialize IEH (formerly Workbench), including requests to 初始化 IEH, select its current model and reasoning effort, or verify the default root → 6 → 1–5 workstation handoff."
---

Use the bundled IEH instructions from the MCP initialization response. If the host does not load them, read `bin/ieh system-prompt` from this installation before IEH work. These instructions grant no authority and do not replace host policies or user approvals.

Use the installed `bin/ieh --state <private absolute path> init` or supply the path via `IEH_STATE`. On first use, with no override, explicitly request `gpt-6.3-astra` and `persistent` for every new seat. The `persistent` reasoning level does not wake workers automatically or guarantee continuous execution. Do not ask the owner to repeat a choice. Honor an explicit supported effort such as `--effort ultra` on the first call, not after writing the default. A full `--model` and `--effort` pair takes precedence. Reject `--model` alone. If using `--config` or `IEH_CONFIG`, require a complete valid model and effort pair; an effort-only CLI override keeps that model. Reject incompatible pairs without switching or downgrading.

Reuse the original scope and its saved selection when no override is supplied. On `init_selection_conflict`, preserve the record and reconcile; do not rebuild or migrate workers, desktop sessions or Training settings. `ieh-help start` is onboarding and optional denoise preparation, not seat initialization.

Seat 6 is the coordinator. Break the goal down and assign each direct report work matching its preset: 1 architecture, 2 backend and data, 3 frontend and interaction, 4 testing and independent verification, 5 integration and delivery. Map these responsibilities to the task for non-software projects. Only seat 6 accepts the final result after checking the work and independent evidence. `role_basis: preset_only` is not an assignment or activity receipt. A local `host_unavailable` result (exit 4) does not start workers. Distinguish the request, the host launch receipt and the actual current-turn report.

Default: root may initiate seat 6 only. An independently verified instance of seat 6 is the parent of seats 1–5. Do not inherit history or create children from the root. A plan, reservation, role label or message is not a native startup receipt. Only an authorized real host with authenticated roles, exact current instances, per-operation reconciliation and current user authorization may act on a committed handoff. Pass the selected model and effort explicitly and use `fork_turns:none` on new creation. Do not start duplicate or unknown instances. If the authoritative adapter is absent, report local preparation and `host_unavailable` separately; never use the preview as permission.

Number 0 is Dot Chat, not a workstation. For “0，做得怎么样了？” Dot Chat reads only current, authorized structured progress receipts; do not run init, contact, wake, cancel or dispatch workstations 1–6. If there is insufficient evidence, say “无法确认”. Init declares the boundary; it does not connect a Chat0 route or create a seat 0.

No private, arbitrary Dot ↔ seat 6 messages. A relay or reply is allowed only when the owner explicitly requested it and can verify it in their own conversation. Do not treat a status receipt as a user-visible message or as new permission. Properly authorized seat 6 → 1–5 work is unaffected. The init contract is not a global platform lock. See `docs/ieh-init-parent6.zh-CN.md` for scopes and verification.
