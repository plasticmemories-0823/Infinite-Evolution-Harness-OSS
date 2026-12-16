# Get started with IEH

**Using IEH in Dot?** See the [complete user guide in Simplified Chinese](ieh-user-guide.zh-CN.md). On the first successful installation, Dot should explain how to use IEH in the original chat. With permission, it should save the full guide in your Library and attach the same file to the message. If it cannot, it should say which steps are missing and where to read the local copy. Dot must explain the model and routing limits in the original chat before automatically installing or initializing; see the [pre-install instructions](ieh-connect.en.md#before-install).

The local installer and guide do not dispatch or wake workers or call a model. Request a connection separately if you want to verify the seats. The optional local `ieh-help start` command records a separate onboarding event. It is not needed for this message and is not a delivery receipt.

Infinite Evolution Harness (IEH) is Workbench under a new name. These commands run from the installed `ieh/` directory. Opening help does not start a Goal, create a worker, call a model, or connect to a chat. This package does not register a native `/help`.

```sh
./bin/ieh-help --lang en quick
./bin/ieh help --lang en plan
./bin/ieh-help --lang en manual
```

| What you want | First command | What it can tell you |
| --- | --- | --- |
| Goal | `./bin/ieh-goal --status` | Reads the saved Goal. It does not dispatch, wake a worker, or prove anyone is running. |
| Get back after a disconnect | `./bin/ieh-goal-recover --help` | Shows recovery options. Use the original scope; an unknown result needs reconciliation, not a repeat. |
| Plan | `./bin/ieh-plan-work --help` | Lists supported external operations. `./bin/ieh plan math` is a read-only preview. Real execution still requires trusted approval on the current original-room card. |
| Training | `./bin/ieh-training-mode preview` | Lists fixed training sources without enabling them. Autonomous Training needs explicit first enable and a local runner; it learns isolated advice, not model weights. |
| Chat 0 | `./bin/ieh-chat0 --text '0 进度' --plain` | Reads only authorized current status. An unbound lookup stays unconfirmed. It does not contact or wake a worker. This command's summary is currently Chinese. |
| Dashboard | `./bin/ieh-workspace --help` | Lists how to open your local workspace. To see the unbound state without a browser, use `./bin/ieh-frontend --snapshot`. |

**Set up six seats.** Run `./bin/ieh --state "$init_state" init` with an absolute path to a dedicated private directory. A new setup defaults to an explicit `gpt-6.3-astra` / `persistent` request for each seat. Add `--effort ultra` or another supported level on first use to override it. Existing selections are preserved. The `persistent` reasoning level does not wake workers automatically. See the [setup guide (Chinese)](ieh-init-parent6.zh-CN.md).

Parent 6 breaks down the goal, assigns work to five direct reports and makes the final acceptance decision. Their default roles are 1 architecture, 2 backend and data, 3 frontend and interaction, 4 testing and independent verification, and 5 integration and delivery. Adapt these roles for non-software work. They describe responsibilities, not activity. A local `host_unavailable` result (exit 4) does not prove launch. Check the host's launch receipt and current turn report separately.

**First use is separate from work.** To try onboarding offline, use a fresh private directory. `status` does not create a directory. `start --offline` records onboarding once and does not start any mode.

```sh
onboarding="$(mktemp -d)"
./bin/ieh-help --lang en --state "$onboarding" status
./bin/ieh-help --lang en --state "$onboarding" --offline start
./bin/ieh-help --lang en --state "$onboarding" status
```

Only the explicit first `start` without `--offline` can try to fetch the pinned denoise files. The default weight is roughly 18 MB; this does not install runtime dependencies, process images, or make an API request. Repeating `start` in the same directory does not retry downloads. Help, manuals and topic commands are always available separately.

[Full English manual](ieh-manual.en.md) · [中文快速说明](ieh-help.zh-CN.md) · [Project README](../README.md)
