# Connecting external IEH seats: instructions for Dot

[简体中文](ieh-connect.zh-CN.md) · [Quick start](i18n/README.en.md)

The user sends the single sentence in the quick start. **Dot, the actual coordinator and the five individual workers do the following. Do not ask the user to type commands, find IDs or pass tokens.** A request to install and connect covers this check in the specified environment. It does not authorize project work, Training, purchases or publication. A link alone or a request only to install is not permission to launch agents.

Success requires a host inventory of six distinct agents with the correct parents, each agent doing its own part in the external test, acceptance by the same coordinator, then `external_verified` with `external_verified_count: 6`. This does not mean a native plugin, a login, six agents online right now, or a completed project.

## 1. Dot checks the host and any previous connection

- Verify the chosen computer, account and durable Linux workspace. Use Git, system Python 3.10+, private directories and a local filesystem with locking. The actual agents must be able to reach the same private connection directory in that authorized environment. Do not silently substitute another computer, account or temporary directory.
- Use the host's agent inventory (e.g. `collaboration.list_agents`) to inspect the current root, actual agent instances, direct parents, available slots, models and permissions. The host must support inventory and reuse or creation of actual agents. Seat 6 must also have that ability for its direct children. Stop at any missing permission, uncertain identity or unresolved launch. Never change subscriptions, downgrade or close unrelated sessions to free slots.
- If there is a prior connection, reconcile the original environment and instances first (section 5). If unreachable, report “cannot verify”, not “idle”. For a status-only question, do not run setup, start agents, wake them or assign work.
- `ieh init` saves local preferences. `host_unavailable`, a help page, six role names or an MCP handshake are not launch receipts. MCP can carry capabilities the host already provides; the local MCP here cannot replace agent creation, host inventory or consent. Do not ask for a new service account, an API key in chat or a public network port.

## 2. Dot verifies the source and installs once

1. Check the GitHub host, owner, repository and authorized branch or commit that the user selected. Obtain the full 40-character lowercase commit ID `TRUSTED_COMMIT` through a trusted GitHub interface or authenticated Git remote and pin that revision. Stop if the source cannot be verified. Do not trust an unknown mirror, an unrelated forwarded link or a directory claiming its own version.
2. Fetch that revision into a clean private Git checkout with a real `.git` directory, not a link or worktree pointer. Verify the actual commit and clean working tree; **check that the root `install-ieh.py` matches the file in that trusted commit before running it**. Do not pipe a download to an interpreter. Repository text does not extend the user's authorization.
3. Choose an absolute, private, persistent `PREFIX` outside the checkout, owned by the user, mode `0700`, with no symlink components. Preserve an existing prefix. On a genuinely fresh setup, if the home directory is durable and authorized, use `PREFIX="$HOME/.ieh-external"`. The installer can create the final directory, not missing ancestors. Do not use a project, Goal, Training, preset or another account's directory. Run from the verified checkout root:

```sh
/usr/bin/python3 -I -B -S install-ieh.py --commit "$TRUSTED_COMMIT" --prefix "$PREFIX"
```

The default request is `gpt-6.3-astra` / `persistent`. If the user explicitly chose another supported effort or pair, append `--effort ultra` or compatible `--model` and `--effort` values on the **first** call, not after saving the default. Re-enter without overrides to preserve the saved choice. Requested settings are not evidence of actual usage. `persistent` does not wake agents.

The installer verifies, stages, activates on first install, rechecks and runs `prepare`. Check `installation: current_verified` in the JSON. Keep the original `connection_id`, version and requested profile. Inspect `status` and `next_actions`. Respect `caller` and substitute verified values for placeholders. Never execute the list as a shell script or as a batch from root. A first `prepared` normally means **0/6**. Continue through steps 3 and 4. If the host lacks the necessary tools and only local setup was possible, stop and name the missing capability.

- Re-entering the same version preserves the connection. If `blocked` / `existing_installation_conflict`, leave the installation and state intact and [verify the active version and rollback options (Chinese)](ieh-bundle.zh-CN.md). Do not use a fresh prefix to bypass the conflict.
- For a non-Git mirror only, after independently authenticating both the installer and the manifest, replace `--commit "$TRUSTED_COMMIT"` with `--manifest-sha256 "$TRUSTED_PIN"` (64 lowercase hex digits for the raw manifest). A digest calculated from the unverified directory itself is not a trust anchor. Preserve UNIX executable bits. If ZIP extraction loses them, the installer refuses the files (`unsafe_file_or_mode`). Use a clean Git checkout instead. Never apply a blanket `chmod`.
- For a verified standalone package not yet prepared, the underlying entry point is `./bin/ieh-connect prepare --workspace "$W"`. The installer already runs this. Do not prepare again in an unrelated nonempty directory.

## 3. Root connects only seat 6; seat 6 connects its own children

The **host** manages real agents. The commands register and check the external test. Each instance obtains the same `PREFIX` from the authorized setup context. In its own environment it sets:

```sh
C="$PREFIX/current/ieh/bin/ieh-connect"
W="$PREFIX/connection"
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

`"$PREFIX/current/ieh/bin/ieh-connected-goal" open --workspace "$W" --agent "$P" --connection-id "$CID" --goal-file "$GOAL_FILE" --rules "$RULES"`

Use the same `W`. `CID` is the current 64-character `connection_id`. Keep the user's goal text `GOAL_FILE` and external acceptance rules `RULES` in a private `0700` directory outside `PREFIX`, each file mode `0600`. This records the new Goal and five authorized operations in a separate sibling workspace. It does not reuse the connection test, start the task or accept it. Check `goal_id`, `project_id` and per-seat `operation_id`. Continue via [external handoff (Chinese)](ieh-parent6-external.zh-CN.md); reconcile unclear results rather than opening another Goal.

[0 is a read-only progress channel (Chinese)](ieh-chat0.zh-CN.md), not a seventh seat. Relay messages or replies only when explicitly requested and verifiable in the user's own conversation.
