# Connecting external IEH seats: instructions for Dot

[简体中文](ieh-connect.zh-CN.md) · [Quick start](i18n/README.en.md)

The user sends the single sentence in the quick start. **Dot, the actual coordinator and the five individual workers do the following. Do not ask the user to type commands, find IDs or pass tokens.** A request to install and connect covers this check in the specified environment. It does not authorize project work, Training, purchases or publication. A link alone or a request only to install is not permission to launch agents.

**Installation and connection are separate.** Even installation only requires the [host handoff](#host-handoff). Connection success requires a host inventory of six distinct agents with the correct parents, each agent doing its own part in the external test, acceptance by the same coordinator, then `external_verified` with `external_verified_count: 6`. This does not mean a native plugin, a login, six agents online right now, or a completed project.

<a id="before-install"></a>

## 0. Notify the owner in the original chat first

This step applies to install-only, install-and-connect, and Dot-managed initialization. In the owner's original private chat, deliver the notice below **before** fetching an installation checkout, running an installer, staging or activating a package, or running setup commands such as `ieh init` or `ieh-connect prepare`:

> Even when you request GPT‑6.3 Astra · Persistent, IEH can only submit a model and reasoning-effort request. It cannot lock the platform’s routing, independently verify the actual route, model or effort, or guarantee against downgrades. Without a trusted platform receipt for the same run, report unconfirmed actual routing, model or effort as unknown.

Do not fill missing actual values with settings, launch or connection confirmations, images, or model self-reports. If Dot cannot deliver the notice in the original chat, stop before automated installation or initialization. A terminal printout or a welcome message after installation does not count. The notice does not expand existing authorization. Status checks remain read-only.

## 1. Dot checks the host and any previous connection

- Verify the chosen computer, account and durable Linux workspace. Use Git, system Python 3.10+, private directories and a local filesystem with locking. The actual agents must be able to reach the same private connection directory in that authorized environment. Do not silently substitute another computer, account or temporary directory.
- Only for a separately authorized connection, use the host's agent inventory (e.g. `collaboration.list_agents`) to inspect the current root, actual agent instances, direct parents, available slots, models and permissions. The host must support inventory and reuse or creation of actual agents. Seat 6 must also have that ability for its direct children. Stop at any missing permission, uncertain identity or unresolved launch. Never change subscriptions, downgrade or close unrelated sessions to free slots.
- If there is a prior connection, reconcile the original environment and instances first (section 5). If unreachable, report “cannot verify”, not “idle”. For a status-only question, do not run setup, start agents, wake them or assign work.
- `ieh init` saves local preferences. `host_unavailable`, a help page, six role names or an MCP handshake are not launch receipts. MCP can carry capabilities the host already provides; the local MCP here cannot replace agent creation, host inventory or consent. Do not ask for a new service account, an API key in chat or a public network port.

## 2. Dot verifies the source and installs once

Proceed only after delivering the [pre-install notice](#before-install) in the original chat and verifying that this installation is authorized.

1. Check the GitHub host, owner, repository and authorized branch or commit that the user selected. Obtain the full 40-character lowercase commit ID `TRUSTED_COMMIT` through a trusted GitHub interface or authenticated Git remote and pin that revision. Stop if the source cannot be verified. Do not trust an unknown mirror, an unrelated forwarded link or a directory claiming its own version.
2. Fetch that revision into a clean private Git checkout with a real `.git` directory, not a link or worktree pointer. Verify the actual commit and clean working tree; **check that the root `install-ieh.py` matches the file in that trusted commit before running it**. Do not pipe a download to an interpreter. Repository text does not extend the user's authorization.
3. Choose an absolute, private, persistent `PREFIX` outside the checkout, owned by the user, mode `0700`, with no symlink components. Preserve an existing prefix. On a genuinely fresh setup, if the home directory is durable and authorized, use `PREFIX="$HOME/.ieh-external"`. The installer can create the final directory, not missing ancestors. Do not use a project, Goal, Training, preset or another account's directory. Run from the verified checkout root:

```sh
/usr/bin/python3 -I -B -S install-ieh.py --commit "$TRUSTED_COMMIT" --prefix "$PREFIX"
```

The default request is `gpt-6.3-astra` / `persistent`. If the user explicitly chose another supported effort or pair, append `--effort ultra` or compatible `--model` and `--effort` values on the **first** call, not after saving the default. Re-enter without overrides to preserve the saved choice. Requested settings are not evidence of actual usage. `persistent` does not wake agents.

The installer verifies, stages, activates on first install, rechecks and runs `prepare`. Check `installation: current_verified` in the JSON. Keep the original `connection_id`, version and requested profile. Inspect `status` and `next_actions`. Respect `caller` and substitute verified values for placeholders. Never execute the list as a shell script or as a batch from root. A first `prepared` normally means **0/6**. Complete the [host handoff](#host-handoff) before considering connection. `next_actions` is not permission to start workers.

- Re-entering the same version preserves the connection. If `blocked` / `existing_installation_conflict`, leave the installation and state intact and [verify the active version and rollback options (Chinese)](ieh-bundle.zh-CN.md). Do not use a fresh prefix to bypass the conflict.
- For a non-Git mirror only, after independently authenticating both the installer and the manifest, replace `--commit "$TRUSTED_COMMIT"` with `--manifest-sha256 "$TRUSTED_PIN"` (64 lowercase hex digits for the raw manifest). A digest calculated from the unverified directory itself is not a trust anchor. Preserve UNIX executable bits. If ZIP extraction loses them, the installer refuses the files (`unsafe_file_or_mode`). Use a clean Git checkout instead. Never apply a blanket `chmod`.
- For a verified standalone package not yet prepared, the underlying entry point is `./bin/ieh-connect prepare --workspace "$W"`. The installer already runs this. Do not prepare again in an unrelated nonempty directory.

## Host handoff

**Immediately after successful installation, even at 0/6,** the authorized root (Dot, 0) explains how to use IEH in the owner's original private chat. Do not wait for `start`, `help`, a connection or another question. A shell does not have access to the user's chat or Library. Neither a CLI printout nor a saved file alone counts as delivery. Use only the owner's verified private scope, actual tools and current authority. Do not accept a different user, group, room, worker, account or installation. A status request never triggers delivery.

1. Compare `onboarding.installation_id` from the verified installer with `"$PREFIX/current/ieh/bin/ieh-onboard-dot" status --prefix "$PREFIX"`. The installer assigns `onboarding.host_handoff` to caller `0` with action `next`; if `delivered` the action is `none`, so do not repeat anything. If `sending`, reconcile the original attempt.
2. With an authenticated host adapter, import `ieh_onboard_dot` from the verified installation's `current/ieh/server` and call `deliver(prefix, host)`. A tool-driven root without in-process callbacks can use the equivalent private stdin protocol below. There is no built-in login, background service or emulated host. Never ask the user to copy IDs or run commands.
3. On an `upload_manual` grant, stage only the [standalone Chinese guide](ieh-user-guide.zh-CN.md) from `current/ieh/docs/ieh-user-guide.zh-CN.md` in a fresh private directory. Verify its byte count and SHA-256. Save it to this user's private Library, then use the resulting file **and version** IDs to obtain and check its actual bytes. Do not change the release, upload a checkout, share public links or include any state or credentials.
4. On `send_combined`, send the exact `body` and that verified Library attachment in **one** message to the original private chat. Read back the actual Dot message, audience, text and attached version. If Library is unavailable, use `send_message` for the text first, state what is missing and later use `send_attachment` for the file only. If chat is unavailable, do not mistake a verified Library copy for a sent message. For missing items state what remains and where to find `current/ieh/docs/ieh-user-guide.zh-CN.md` separately from the fixed text. Never disclose the private prefix or invent an acknowledgement when a tool, permission or independent readback is unavailable.
5. All three items (`manual`, `message`, `attachment`) must be `verified`. Separately report the actual `external_verified_count`, `connection_status` and any blocker. Example: “Installed, 0/6 external seats verified. You asked only for installation, so no agents started.” Stop here for installation only. Proceed to sections 3 and 4 **only** when connection was explicitly requested and permitted.

The first lesson does not assign work, wake agents or make a model call. This is not a guarantee about host costs. The text covers 0 for read-only status, 6 for explicit relay of the user's own words, direct reports 1–5, default checks about every five minutes during work with authorized host scheduling, new previews, sequential queueing and explicit restarts, local workbench versus native UI, Goal, Plan, Training, original-chat human approval versus execution, recovery and optional offline denoise setup. Later requests to read the guide need not repeat installation.

### Host adapter contract

Use a trusted, private, host-side association of the attempt to the real tool receipt. These are callbacks, **not** a list of APIs that every Dot has. The adapter, not a child process, authenticates the original request, permissions, tools and returned objects.

- `host.context()` returns `owner, room, original_owner, original_room, installation_id, owner_private, original_chat, dot_root, library, messages`. The last five are actual booleans; the first three of those must be true. Capabilities require both write authority and independent readback. Use stable opaque ASCII IDs, not URLs or credentials.
- `host.put_manual(owner, attempt, name, guide_bytes)`, `host.send_message(room, attempt, body, library_id_or_None)` return an acknowledgement with `owner, room, attempt_id, accepted, object_id, version_id`. For Library, owner and room identify the verified initiating context and the IDs are the returned Library and immutable version IDs. For chat use the actual message ID and null version. `host.lookup(item, attempt)` returns only that prior receipt, or None. Never substitute a search by name or a similarly worded message. No live host state goes in a worker's clipboard, local CLI, log or public link.
- `host.readback(item, ack)` returns the verified `owner, room, object_id, version_id, private, dot_authored, data, files`. Use raw file bytes or the actual chat body encoded as UTF-8 without adding a newline. `files` is a list of the observed Library IDs. Resolve the attached version; a mutable entry ID alone is not sufficient. Preserve uncertain outcomes for reconciliation. The bridge treats a missing callback as unavailable, not as evidence.

### Equivalent per-tool handoff

Every invocation uses `"$PREFIX/current/ieh/bin/ieh-onboard-dot" ACTION --prefix "$PREFIX"`. Use **stdin** for one redacted JSON object, never raw host envelopes or identifiers in arguments. Prefer `project_next(context, manual)` and `project(context, plan, ack, readback, manual)` inside the authenticated host. `manual` is the verified upload receipt, otherwise None. Keep raw records there. An equivalent host may derive lowercase hex SHA-256 digests of compact ASCII JSON arrays using the following definitions. `S` is `ieh.onboarding-dot/v1`. `T = H([S,"target",installation_id,owner,room])`, `F = H([S,"library",T,library_id,version_id])`, `M = H([S,"message",T,message_id])`. Content digests are SHA-256 of raw bytes, **not** these reference digests.

- `next` takes exactly `installation_id, target_sha256, owner_private, original_chat, dot_root, library, messages, file_sha256`, with target T and file F (null until recovered and verified). Only a fresh `granted:true` plus the matching action authorizes that caller to perform that **one** effect, once. Bind the returned `item` and `attempt_id` to the real host write; never cache a grant for replay.
- `observe` takes `installation_id, target_sha256, item, attempt_id, receipt, readback`. The receipt has `accepted:true, target_sha256, attempt_id, object_sha256`. Readback has `target_sha256, object_sha256, private:true, dot_authored:true, content_sha256, bytes, files`. Use F for Library or M for chat as the object. Use actual byte counts, and `[]` for a file or pure text, `[F]` for a verified attachment. Never echo expected bytes as a substitute for reading back the real result. Repeat `next` after successful observation, stopping when complete.
- `recover_manual` looks up the **same verified upload**. `reconcile_*` authorizes only lookup and readback of that original attempt. If only the message in a combined attempt is confirmed, keep checking that same message for its attachment. `await_*`, `recheck`, `already_delivered` and `blocked` grant no write. Timeouts and empty searches are not proof of absence. Exceptional recovery via the lower-level `ieh-onboard reconcile` with `absent` requires a stopped writer, independent authoritative absence and explicit retry authorization. Never infer those from elapsed time.

The [bridge](../server/ieh_onboard_dot.py) verifies consistency of operator-reported facts. Local digests cannot authenticate a real host, prove a message reached the owner or establish live presence by themselves.

## 3. Root connects only seat 6; seat 6 connects its own children

The **host** manages real agents. The commands register and check the external test. Each instance obtains the same `PREFIX` from the authorized setup context. Use `workspace_suffix` from the verified installation or recheck: `connection` on first use, or `ieh-next-` plus 32 lowercase hex digits after a committed restart. Confirm with `"$PREFIX/current/ieh/bin/ieh-restart" locate --workspace "$PREFIX/connection"`. Only set `SUFFIX` after a `located` result agrees with the verified generation. During an incomplete handoff consult the original restart record, never fall back to a retired team. For a pending restart, register directly in `NEXT` under the [restart procedure](#continuity), not this ordinary setup. In each authorized environment set:

```sh
C="$PREFIX/current/ieh/bin/ieh-connect"
W="$PREFIX/${SUFFIX:?verified workspace suffix required}"
"$C" status --workspace "$W"
```

Check the original `connection_id`. `P` is the actual host path for seat 6, `A` the current child's actual path, `N` its number (1–5). The expected shapes are `root/coord` and `root/coord/data`; one leading slash is accepted and stripped. These illustrate the **format**, not identities to use. After `root/`, each segment allows 1–64 ASCII letters, digits, underscores or hyphens and cannot start with a hyphen. A nickname, an unmappable ID, a guessed path or an unknown parent is not enough.

1. **Dot root**: reuse the verified original 6 if present. Only if the authorized inventory confirms it is missing, use the host's creation tool (e.g. `collaboration.spawn_agent`) to create seat 6, never seats 1–5 from the root. Respect the selected model, effort and fresh context (`fork_turns: none`) within host permissions. Do not inherit chat. Keep and recheck the real returned instance and its parent immediately. Never repeat an uncertain launch. Pass only the requested connection check, necessary paths and connection ID, not chat history, private keys or another seat's credentials.
2. **Actual seat 6**: verify your own identity `P` and register yourself. Do not prefill nonexistent workers.

```sh
"$C" parent --workspace "$W" --agent "$P"
```

3. **Still seat 6**: inventory your own direct children. Reuse confirmed matches. Only create a genuinely missing, authorized worker under the same host constraints. New children wait for binding before claiming anything. Once the host confirms a particular child and its direct parent, bind its real `N` and `A`. The `--worker` flag can repeat for multiple confirmed agents. Never replace a binding or reuse an ID.

```sh
"$C" parent --workspace "$W" --agent "$P" --worker "$N=$A"
```

4. **Each child in its own session**: seat 6 uses the authorized work handoff to notify each bound child. The child first checks `status` against the same connection, its parent and its own row, then runs only its own join:

```sh
"$C" join --workspace "$W" --seat "$N" --agent "$A" --parent "$P"
```

`join` handles this seat's claim, start and return for the separate test. If the next action is `status` for `caller: 6`, that is for 6, not the worker. Only `verified_met` confirms a worker passed. If `unbound`, wait for 6 to check; do not register yourself. **Neither root nor 6 may run a worker's join, script a loop pretending to be six agents, or read or share other seats' credential files.** The local tool checks records and returns, not cryptographic host identity. Confirm identities and who acted using the host.

## 4. Only seat 6 accepts

The count can reach 6 before acceptance. When `status` reports `ready_to_verify`, the parent matches, each worker independently has `verified_met` and the real host confirms each participant, the same 6 runs:

```sh
"$C" verify --workspace "$W"
"$C" status --workspace "$W"
```

Require `external_verified`, `external_verified_count: 6`, `accepted_evidence_verified: true`, no pending seats and matching original connection and host parentage before saying “6/6 external checks passed”. `native_host_connected: false` and `automatic_dispatch: false` are expected. `identity_source: operator_reported`, `model_verified: false` and `task_authorized: false` mean host paths were supplied by callers, actual model usage is not proven and project work is not authorized. Exit code `0` can also mean waiting. This is not evidence of a running user task, current presence or automatic wake after restart.

Report the installation status, confirmed count, each seat's status, specific blocker and what is needed to resume. Example: “Install verified. External checks 4/6: seats 6, 1, 2 and 3 passed. The host has no slots for 4 and 5. The original connection is intact.” If receipts are unavailable, say “cannot verify”. Do not disclose keys, raw credentials or private paths.

## 5. Reconcile before retrying

Use the original environment, `PREFIX` and `connection_id`. Locate the original instances with the host, then read `status` to check `parent`, `workers` and `pending_seats`. Continue only while current authorization, real instance identity and the original binding are all clear.

| Observed status | Who can proceed |
| --- | --- |
| `prepared` | Root inventories seat 6 first. The confirmed coordinator registers itself. Do not recreate six agents because the counter says 0/6. |
| `parent_pending` or a child at `binding` | Original 6 checks the same identity and intent, then re-enters `parent` with the same arguments. Never substitute a different ID. |
| `waiting` with `unbound` | Original 6 reconciles existing agents and outstanding launches before adding a genuinely missing binding. |
| `unclaimed`, `claimed` or `started` | Only the original bound child may reconcile and re-enter `join` with the same arguments. A claim or start is not a pass. |
| `verified_met` / `ready_to_verify` | Do not rerun a passed child. When all have passed, original 6 calls `verify`. |
| `external_verified` | Reuse the accepted result. Ask the host separately for current presence; a finished agent is not online. |
| Unsafe directory, identity or profile conflict, lost permission, missing host tools or uncertain operation | Preserve records and report the affected seat and missing condition. No deleting, borrowing credentials, changing limits or relaunching under another name. |

For `ieh-connect`, exit `2` indicates invalid arguments and `4` a failed check. Follow `reason`: for `connect_binding_required`, ask 6 to inspect binding; for `connect_busy` or a timeout, wait for the in-flight call to finish, inspect read-only `status` and resume only the same operation as the verified original instance, never a fresh dispatch; for `connect_scope_mismatch` or `connect_profile_conflict`, check the original environment and settings. Do not break locks or downgrade. If the host lacks a capability, identify exactly which: agent inventory, creation of direct children or access to the shared workspace.

If the first `prepare` was interrupted and only `.connect.lock` or `.connect-new-*` remains without a complete `connect.json`, treat ownership as unconfirmed. Preserve the files and check read-only on the original machine. If still unclear, report incomplete local setup and seek user confirmation before restoring the same trusted workspace. Do not delete, take over or switch directories to bypass the conflict.

The same path alone is not proof of the same instance. If the original host, operation or parent cannot be verified, do not retry a side effect. Do not copy credentials or state across computers. If explicitly asked to set up an independent connection elsewhere, make clear that the old connection does not move.

## 6. Keep real work separate

**Setup ends with the connection test. Never open work automatically.** [Reconcile an existing Goal (Chinese)](ieh-goal-recover.zh-CN.md) rather than duplicating it. Only when the user separately authorizes a new task and its acceptance rules, the connection is accepted and the host confirms the original six instances, may **actual seat 6** follow the [connected Goal guide (Chinese)](ieh-connected-goal.zh-CN.md):

`"$PREFIX/current/ieh/bin/ieh-connected-goal" open --workspace "$W" --agent "$P" --connection-id "$CID" --goal-file "$GOAL_FILE" --rules "$RULES" --connector-parent-key-fd 3 3<"$P6_CONNECTION_KEY"`

Only original seat 6 supplies its private current connection capability on the inherited FD; this is not task consent or a task key. Use the same `W`. `CID` is the current 64-character `connection_id`. Keep the user's goal text `GOAL_FILE` and external acceptance rules `RULES` in a private `0700` directory outside `PREFIX`, each file mode `0600`. This records the new Goal and five authorized operations in a separate sibling workspace. It does not reuse the connection test, start the task or accept it. Check `goal_id`, `project_id` and per-seat `operation_id`. Continue via [external handoff (Chinese)](ieh-parent6-external.zh-CN.md); reconcile unclear results rather than opening another Goal.

For a safe handoff later, use the standard `work/<goal_id>` layout beside the connection. Keep only current and historical `grant` or `grant.<connection_id>` files and their `.claim` and `.claim.lock` companions in each `workers/<seat>/` directory. Save results separately. Do not use a custom `--claim-file` for this workflow. Preserve unknown records and reconcile them; never delete them to proceed.

<a id="continuity"></a>

## 7. After work starts: what Dot (0) does

`ieh-dot0 policy` describes the default protocol. It does not schedule checks, create sessions or dispatch work. Use the [operator checklist (Chinese)](ieh-dot-continuity.zh-CN.md) for the local arguments and evidence required below. Root (0) is the user's chat, not another worker. Pass authorized IEH work to 6 verbatim. `6:` marks an explicit relay; handle `0:` locally. Never forward a progress question to a worker.

### “0: What's new? Show me a preview.”

With an active job, **check about every five minutes by default**. Confirm authorized host scheduling, the original private conversation and the current evidence source. If scheduling is unavailable or unconfirmed, say so and handle one-time requests. The installer sets no timer. Stop checking when the work ends, the user asks to stop reports or access is revoked. Stopping reports does not stop work.

Read only existing evidence with `ieh-watch0 status`. **Never contact, wake or pause 6 or seats 1–5 to collect progress or images.** Report substantive changes, blockers or outcomes, not elapsed time. Attach only a new, owner-safe stage preview for this exact project, Goal, epoch, seat, operation and version. Use `ieh-watch0 image` with the current identifiers and expected digest, verify the returned bytes and recheck the scope. Label the recording time. An earlier preview does not prove current activity. If the image fails validation, omit it. Do not resend the same picture with another update. With uncertain delivery, reconcile the original message rather than trying again.

### “0: Queue these next. Picnic: check times. Rain plan: compare indoor venues.”

Interpret the user's intent, names and boundaries, not a numbering pattern. Ask the owner about ambiguous splits. Use `ieh-queue0` in the root's private scope. Preserve the original UTF-8 bytes and order. Enqueue without interrupting 6. **One task at a time:** only after the preceding task is verified complete and 6 is available, release just the first request verbatim. Here, only “Picnic” is sent. “Rain plan” waits for the entire first task's verified completion. Never send the whole queue, paraphrase a task or silently treat a clarification as a new job.

Only a fresh grant permits one handoff. Confirm actual receipt separately from task completion. For a Goal, require verified acceptance of the whole Goal, not an idle agent, a single successful worker, a timeout or an approval. Uncertain receipt, pause or incomplete verification blocks retries and the next item. Check the original records. Queueing does not grant new rights. A read-only progress check must never invoke a queue pump or dispatch.

### “Restart all seats and continue the same Goal.”

Only an **explicit, verified user request** permits a fresh start. A disconnection, slow response or question about restart is not consent. Use `ieh-restart` with the original connection and request. Inventory and reconcile pending work first. Prevent old instances from acting twice; do not replace their original bindings in place. Root creates only a fresh 6. That new 6 creates the five new direct children. Set `fork_turns=none` and match each seat's original model and reasoning effort explicitly. Do not inherit or paste old conversation history. If host evidence or an exact setting is unavailable, stop and report what is missing.

For this explicit restart only: keep `W` as the verified original workspace and `R` as the same authenticated restart event ID digest throughout. Check `ieh-restart status --workspace "$W"`. Only after verifying the user request can the authorized operator run `ieh-restart prepare --workspace "$W" --connection-id "$CID" --request-id "$R" --owner-confirmed`. Do not interrupt a claimed, running or paused operation. Use the returned `next_workspace` as `NEXT`. **Before each host launch** require a fresh, single-use grant:

1. Root requests `ieh-restart launch --workspace "$W" --request-id "$R" --seat 6 --caller root`. Only `granted: true` lets root create the planned 6 once.
2. The verified new 6 (`NEW6`) registers itself with `ieh-connect parent --workspace "$NEXT" --agent "$NEW6"`. It requests `ieh-restart launch --workspace "$W" --request-id "$R" --seat "$N" --caller "$NEW6"` for one direct child at a time. Only the new 6 may create that child, once, on a fresh grant.
3. A grant is not a launch. If the result is uncertain or a call repeats, check the host record; never launch twice. Verify the new connection separately under `NEXT` using sections 3 and 4. Do not commit until it has passed 6/6 with verified acceptance evidence, and the host has confirmed each actual fresh instance, direct parent, model and effort.

Only then run `ieh-restart commit --workspace "$W" --request-id "$R" --receipts "$FILE"` with the six real host receipts in a private `0600` file. Read back `status` against the original `W`. On confirmed success, switch to `NEXT`. For the continuing Goal, use `parent/key.<new connection_id>` for the new parent and `workers/<seat>/grant.<new connection_id>` for each corresponding child. The old paths are never redirected. Verify that the handoff preserved the original Goal and mode, authorized checkpoints, pending operations and queue order. A prepared plan or local success code alone is not a completed restart. Continue confirmed, authorized work only. Keep paused and approval-pending items on hold, and reconcile unknown outcomes without replay. Never open a replacement Goal. **Cancellation requires a separate explicit instruction identifying that Goal.**
