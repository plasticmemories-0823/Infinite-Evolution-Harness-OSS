# IEH user manual

**Using IEH in Dot?** See the [complete user guide in Simplified Chinese](ieh-user-guide.zh-CN.md). On the first successful installation, Dot should explain how to use IEH in the original chat. With permission, it should save the full guide in your Library and attach the same file to the message. If it cannot, it should say which steps are missing and where to read the local copy. Follow the [connection guide](ieh-connect.en.md) for host requirements.

The local installer and guide do not dispatch or wake workers or call a model. Request a connection separately if you want to verify the seats. The optional local `ieh-help start` command records a separate onboarding event. It is not needed for this message and is not a delivery receipt.

Infinite Evolution Harness (IEH) is the project formerly called Workbench. It can run as an external tool on a trusted Linux computer. Give the [Infinite Evolution Harness repository link](https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS) to a Dot that already has repository and computer access and ask it to [explain the model and routing limits in your original chat before installation](ieh-connect.en.md#before-install). The same notice comes before Dot-managed initialization. You can also run the included commands yourself. An external checkout does not register a marketplace plugin, a native `/help`, or automatic state sharing with your original chat.

## 1. Find the installed commands

All examples below start in the installed `ieh/` directory, which contains `bin/`. You need Python 3.10 or newer. Start with reads that can also run in a blank account:

```sh
./bin/ieh-help --lang en quick
./bin/ieh-help --lang en help goal
./bin/ieh help --lang en plan
./bin/ieh-help --lang en help training
./bin/ieh-help --lang en help chat0
./bin/ieh-help --lang en help frontend
./bin/ieh-help --lang en help goal-recovery
./bin/ieh-help --lang en manual
```

Omit `--lang en` for Chinese. `--json` is available for structured help. If a command is rejected, use `./bin/ieh-help --lang en quick` to find the entry rather than retrying arbitrary spellings. Help cannot dispatch, approve, start training, or contact a chat.

The following anonymous demo records onboarding in a new private folder. In daily use, keep the original owner-only folder; do not create a new one to reuse a real setup.

```sh
umask 077
onboarding="$(mktemp -d)"
./bin/ieh-help --lang en --state "$onboarding" status
./bin/ieh-help --lang en --state "$onboarding" --offline start
./bin/ieh-help --lang en --state "$onboarding" status
```

`status` only reads the marker. Explicit `start` writes the marker once; it never starts a task or calls a model. The first `start` without `--offline` may prepare pinned denoise sources and weights. It does not install dependencies, run downloaded code, generate images, or process existing images. A later `start` does not retry downloads. See [image delivery and originals](ieh-image-guide.zh-CN.md) for the separate image route. Local help, Goal, Plan and Training examples do not need an Image API key.

### Set up six seats or reuse a saved profile

Set `$init_state` to the absolute path of a dedicated private directory. Run `./bin/ieh --state "$init_state" init` to save a local profile. With no overrides, a fresh profile explicitly requests `gpt-6.3-astra` / `persistent` for each seat. To choose another supported level, add it on the first call, for example `init --effort ultra`. A complete CLI pair takes precedence. A private configuration (`--config` or `IEH_CONFIG`) must specify both model and effort for initialization. An effort-only override keeps that model. A model alone or an incompatible pair is rejected.

The `persistent` reasoning level does not wake workers automatically or guarantee continuous execution. A rerun without overrides reuses the original profile. A conflict does not overwrite it. Keep the original release and directory for local Goal checkpoints bound to an earlier policy. See the [setup and compatibility guide (Chinese)](ieh-init-parent6.zh-CN.md).

Parent 6 breaks down the goal, assigns work by role and makes the final acceptance decision. The five direct reports cover 1 architecture, 2 backend and data, 3 frontend and interaction, 4 testing and independent verification, and 5 integration and delivery. Adapt these responsibilities to non-software tasks. A preset is not evidence that anyone is working. With `local_initialized:true` and `host_unavailable` (exit 4), the local profile exists but this command did not launch any workers. Verify the launch receipt and current turn report separately.

## 2. Goal: keep one work objective and its evidence

```sh
./bin/ieh-goal --status
./bin/ieh-parent6-external --help
./bin/ieh-goal-recover --help
```

The saved text is not an execution receipt. An existing online external worker needs the original authorization to claim work. A queued or claimed item is not active work; look for a valid `STARTED` receipt on the same operation. A historical reply does not prove current activity. Parent 6 checks evidence from its five direct workers (1–5) before accepting a Goal. An authorized [resident worker](ieh-parent6-worker-handoff.zh-CN.md) may wait for distinct approved work without repeating an old operation. Help, read-only checks, and local tests do not create native workers or wake an offline host.

If the connection drops, use the [recovery guide](ieh-goal-recover.zh-CN.md) with the original Goal, project, scope, and version. Check before resuming. An unknown submission must be reconciled by its original operation and round; do not claim or replay it. A persistent stop remains in effect. See the [external work loop](ieh-parent6-external.zh-CN.md) for startup and handoff requirements.

## 3. Plan: approve exactly one current revision before work

```sh
./bin/ieh plan math
./bin/ieh-plan-work --help
./bin/ieh-plan-room-relay --help
```

The `math` example only previews a Plan. Read-only recipes can fingerprint files, check text or add integers. For repository work, review the exact Git commit, branch and each literal replacement first. After approval, the original worker can change up to three named text files in a separate Git worktree. Use `verify-worktree` to check the current diff, not just a historical receipt. This does not run project code, write to the original repository, commit, push, or start another worker.

For real work, the trusted host must verify that the same owner explicitly approved the current card in the original room. Revising the Plan invalidates the earlier approval. Only the already authorized original worker can pull the matching work once. Showing a card, recording approval, and claiming work are separate from a real, same-operation `STARTED` receipt. Anonymous adapter tests do not prove that a real user saw or approved a card. This package does not confirm end-to-end native Dot/Codex Plan approval.

If the operator has already given you the matching private directory and current revision SHA, these are read-only:

```sh
./bin/ieh-plan-work --plan-state "$PLAN_STATE" status --expect "$PLAN_REVISION_SHA"
./bin/ieh-plan-room-relay --plan-state "$PLAN_STATE" --expect "$PLAN_REVISION_SHA" status
```

See [external Plan work](ieh-plan-work.zh-CN.md) and the [trusted room relay](ieh-plan-room-relay.zh-CN.md). A missing or mismatched receipt stays unconfirmed; it does not authorize a new attempt.

## 4. Training: improve reusable rules within a private scope

```sh
./bin/ieh-training-mode preview
./bin/ieh-training-auto --help
```

The preview lists the fixed Gregorian, external recovery and SemVer sources. Regular evaluation creates a candidate; it does not update the live installation. For autonomous Training, explicitly enable an exact approved release once in an owner-only directory separate from Goal, onboarding, or manual review. Use the [autonomous Training guide](ieh-training-auto.zh-CN.md) to run, inspect and stop it. With your already configured original scope, check it without starting the runner:

```sh
./bin/ieh-training-auto --state "$AUTO_STATE" status --scope-id "$AUTO_SCOPE_ID"
```

Use `evidence` with the original scope, version and source to distinguish a current `verified_active` advisory from a historical evaluation. A previous score is not a new run. Supplemental material cannot restore withdrawn advice. Only independently verified improvements without regressions can update the isolated advice catalog. If there is no newly authorized input, it waits. A present runner or lock does not mean it is calculating. Exiting the process does not durably disable the scope; `stop` does. It does not fetch arbitrary material, change model weights or the installed version, open a PR, or publish. [Manual signed review](ieh-training-review.zh-CN.md) is optional; the separate Plan approval rules still apply.

## 5. Check progress without waking anyone

```sh
./bin/ieh-chat0 --text '0 进度' --plain
./bin/ieh-frontend --snapshot
```

These are real local reads. The first command uses the current Chinese progress phrase and may return a Chinese summary even in English help. With no authorized source, Chat 0 says it cannot confirm; the dashboard snapshot has unknown seats, not idle seats. Chat 0 is not a workstation and cannot dispatch, pause, or ask a worker what happened. A native chat integration must be verified separately.

On the same computer, if your current private external project is already ACTIVE, use its original path:

```sh
./bin/ieh-workspace open --state "$EXTERNAL_STATE" --snapshot
```

Remove `--snapshot` to request a local browser on a desktop. On a headless machine, the loopback link only works on that machine. Use `--watch` for a terminal view; stopping the view does not stop workers. The frontend does not approve plans or send messages. Authorized, fresh receipts still determine what can be shown, including any conversation text. An open panel is not a receipt from the original chat.

[Dashboard and binding guide](ieh-frontend-start.zh-CN.md) · [Chat 0](ieh-chat0.zh-CN.md) · [中文使用说明书](ieh-manual.zh-CN.md) · [Project README](../README.md)
