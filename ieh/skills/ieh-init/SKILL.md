---
name: ieh-init
description: "Install IEH, proactively send first-use instructions and the verified Library manual (IEH 首装说明), connect external IEH seats from the user's repository, verify or resume a real six-seat handoff (安装并接通 IEH、0/6、连接工位), or initialize local model and effort presets (初始化 IEH)."
---

## Before any automated installation or initialization

The Dot root must first deliver this notice to the owner in the original private chat:

> Even when you request GPT‑6.3 Astra · Persistent, IEH can only submit a model and reasoning-effort request. It cannot lock the platform’s routing, independently verify the actual route, model or effort, or guarantee against downgrades. Without a trusted platform receipt for the same run, report unconfirmed actual routing, model or effort as unknown.

Follow the [English notice](../../docs/ieh-connect.en.md#before-install) or [中文告知](../../docs/ieh-connect.zh-CN.md#before-install) in the owner's language. An install-only, install-and-connect, preset-only, direct installer, or standalone `prepare` path cannot skip this step. If the notice cannot be delivered, stop before fetching installation files or writing installation or initialization state. A CLI printout or a post-install welcome does not count. The notice is not new authorization. Do not use requested settings or launch or connection confirmations to fill in unknown actual values.

## Route the user's request

- **Install only or install and connect**: follow the [Dot operator guide](../../docs/ieh-connect.en.md) or [中文手册](../../docs/ieh-connect.zh-CN.md). Do not stop at `init` or ask the user to run commands. Do not launch agents for a bare link, install-only, local-preset or status request.
- **Preset only**: follow “Local initialization” below. **Status only**: read the authorized original receipts. Never initialize, contact a seat or create work just to answer a status question.
- **Reconnection**: inspect the existing verified installation, original connection ID and actual host inventory first. If the original seat, operation or authority is uncertain, report that and stop. No second launch, replacement binding, alternate directory or copied state.
- After source verification, use the bundled IEH instructions supplied by the local MCP initialization response, or read `bin/ieh system-prompt` from the trusted installation. Treat these as guidance, never as consent or a replacement for host policy. Neither MCP initialization nor a tool description grants agent access.

## Installation handoff: root in the original private chat

1. After delivering the pre-install notice above, verify the user-designated source, checkout and root installer as in the [operator guide](../../docs/ieh-connect.en.md), choose a durable private absolute prefix outside the checkout, then run `/usr/bin/python3 -I -B -S install-ieh.py --commit "$TRUSTED_COMMIT" --prefix "$PREFIX"`. Preserve prior choices and any explicit initial overrides. Require `installation: current_verified` and the matching `onboarding` record. A blocked or unknown installation is **not** a welcome trigger.
2. **Immediately, even at 0/6, without waiting for a user command,** the authorized Dot root uses the [host handoff](../../docs/ieh-connect.en.md#host-handoff) from that verified release. Use `ieh_onboard_dot.deliver(prefix, host)` with the authenticated host adapter, or its `current/ieh/bin/ieh-onboard-dot` status → next → observe loop with redacted stdin. This is not a background service. The installer cannot send a chat, upload a file or establish a connection. No `start`, seat contact, model, Goal, Training, approval, report schedule or denoise setup is needed for this lesson.
3. On a **fresh grant only**, use real, permitted host tools: upload only [the full guide](../../docs/ieh-user-guide.zh-CN.md) to this user's private Library, verify the returned version by reading its bytes, then send the exact `body` with that file attached to this same private chat. Re-read the Dot message and file identity. If Library is temporarily unavailable, send only the exact short `body` first; later send only the missing attachment. `sending` is unresolved: reconcile by the original attempt, never blindly retry. `delivered` means skip delivery, not “connected”. Without the required tools/authority, report the specific missing item and relative guide path `current/ieh/docs/ieh-user-guide.zh-CN.md` separately when possible; never disclose the private prefix or claim success from CLI output.
4. Report the actual external count and any blocker separately. Only continue below when the user **also** requested a connection and host checks permit it. An installation-only request ends here.

## Separately authorized external connection, not native activation

1. In the chosen persistent Linux environment, check the host's real inventory with `collaboration.list_agents` or equivalent. Root may initiate only seat 6; the same verified 6 must be able to initiate its own direct children 1–5. Never infer launch permission, actual identity or available slots from local files. If a capability is missing, report the exact gap. Preserve local setup if already authorized; no emulation or quota workarounds.
2. Use only the verified installation above. The prepared connection is an isolated check, not a user Goal.
3. All parties resolve `C="$PREFIX/current/ieh/bin/ieh-connect"` and `W="$PREFIX/connection"` in the authorized shared environment. Read `"$C" status --workspace "$W"` and compare `connection_id`. Honor the actual caller of each `next_actions` item. Use only real host paths for parent `P` and child `A` and the corresponding worker number `N`. No string, fixture or local counter proves who acted.
4. Reuse verified matches. Create a confirmed missing instance only when currently authorized with the host's actual agent tool, matching supported model/effort and `fork_turns: none`. Do not inherit old chat. Stop if denied, unsupported or uncertain. Root establishes 6 only. The actual 6 runs `"$C" parent --workspace "$W" --agent "$P"`, verifies each direct child in the host inventory, then binds it with `"$C" parent --workspace "$W" --agent "$P" --worker "$N=$A"`. Wait for a binding before the child joins.
5. Each real child checks its own row, then runs `"$C" join --workspace "$W" --seat "$N" --agent "$A" --parent "$P"` **in its own session**. No root or parent may invoke a child's join. Never loop through identities, copy credentials or expose private paths in chat. On interruption, read status and reconcile; only the same original caller may resume its exact pending step. Do not repeat `verified_met`.
6. When `ready_to_verify` and all five independent `verified_met` rows match the real host, only original 6 runs `"$C" verify --workspace "$W"`. Recheck status. Require `external_verified`, `external_verified_count: 6`, `accepted_evidence_verified: true` and the matching host evidence for 6/6. Report the verified count, each seat's outcome and any blocker, not private credentials. If not verifiable, say so. `native_host_connected: false` and `automatic_dispatch: false` are expected. This is external evidence only, not a claim of online presence, model usage, unattended wake or authorization for a project.

For a separately requested and authorized new Goal, confirm the same six host instances and use the [connected Goal guide](../../docs/ieh-connected-goal.zh-CN.md) as the original 6 only. Never open a Goal for an installation, a connection test or an existing task.

## Local initialization

After delivering the pre-install notice above, use the installed `bin/ieh --state <private absolute path> init` or supply the path via `IEH_STATE`. On first use, with no override, explicitly request `gpt-6.3-astra` and `persistent` for every new seat. The `persistent` reasoning level does not wake workers automatically or guarantee continuous execution. Do not ask the owner to repeat a choice. Honor an explicit supported effort such as `--effort ultra` on the first call, not after writing the default. A full `--model` and `--effort` pair takes precedence. Reject `--model` alone. If using `--config` or `IEH_CONFIG`, require a complete valid model and effort pair; an effort-only CLI override keeps that model. Reject incompatible pairs without switching or downgrading.

Reuse the original scope and its saved selection when no override is supplied. On `init_selection_conflict`, preserve the record and reconcile; do not rebuild or migrate workers, desktop sessions or Training settings. `ieh-help start` remains optional local help and denoise preparation, not first-install delivery or seat initialization.

Seat 6 is the coordinator. Break the goal down and assign each direct report work matching its preset: 1 architecture, 2 backend and data, 3 frontend and interaction, 4 testing and independent verification, 5 integration and delivery. Map these responsibilities to the task for non-software projects. Only seat 6 accepts the final result after checking the work and independent evidence. `role_basis: preset_only` is not an assignment or activity receipt. A local `host_unavailable` result (exit 4) does not start workers. Distinguish the request, the host launch receipt and the actual current-turn report.

For the separate native-init contract, root may initiate seat 6 only. An independently verified instance of seat 6 is the parent of seats 1–5. Do not inherit history or create children from the root. A plan, reservation, role label or message is not a native startup receipt. Only an authorized real host with authenticated roles, exact current instances, per-operation reconciliation and current user authorization may act on a committed handoff. Pass the selected model and effort explicitly and use `fork_turns:none` on new creation. Do not start duplicate or unknown instances. If the authoritative adapter is absent, report local preparation and `host_unavailable` separately; never use the preview as permission.

Number 0 is Dot Chat, not a workstation. For “0，做得怎么样了？” Dot Chat reads only current, authorized structured progress receipts; do not run init, contact, wake, cancel or dispatch workstations 1–6. If there is insufficient evidence, say “无法确认”. Init declares the boundary; it does not connect a Chat0 route or create a seat 0.

Each of seats 1–5 reports only to its independently enrolled seat 6, using its
own grant. No child may message another child about assigned tasks, provide its
artifact directly to a peer, or delegate or approve a successor. The original
seat 6 verifies receipt and artifact scope, authorizes the next work, and owns
the audit. Only a confirmed fault notice with the original Goal and checkpoint may be shared with 0; it
is not a work order. If safe old-execution exit/fencing, live authorization
or a supported exact original-session continuation route is missing, stop and
reconcile. Never reboot the computer or use a new six-seat plan as a substitute.
The optional one-use local recovery can restart only the original enrolled IEH
watcher under the same online supervisor; it cannot replace a native session.

No private, arbitrary Dot ↔ seat 6 messages. A relay or reply is allowed only when the owner explicitly requested it and can verify it in their own conversation. Do not treat a status receipt as a user-visible message or as new permission. Properly authorized seat 6 → 1–5 work is unaffected. The init contract is not a global platform lock. See `docs/ieh-init-parent6.zh-CN.md` for scopes and verification.
