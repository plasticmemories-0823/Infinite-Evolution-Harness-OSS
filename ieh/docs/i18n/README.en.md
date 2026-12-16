# Infinite Evolution Harness (IEH)

> [!IMPORTANT]
> **Before installing: IEH does not lock the actual model or effort.** Even when you request GPT‑6.3 Astra · Persistent, IEH can only submit a model and reasoning-effort request. It cannot lock the platform’s routing, independently verify the actual route, model or effort, or guarantee against downgrades. Without a trusted platform receipt for the same run, report unconfirmed actual routing, model or effort as unknown.
>
> Before taking any automated installation or initialization action, Dot must tell you these limits in the original chat. If it cannot deliver that notice there, it must stop before making changes.

[简体中文](../../README.md) · **English** · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md)

## Update an existing installation

Tell the Dot that can access the original installation: “Update this IEH installation to the latest official release in place. Keep my existing connection, workers, Goal, and queue.” This switches only verified code; it does not reinstall, reconnect, restart workers or dispatch work. See the [in-place update and rollback guide (Chinese)](../ieh-update.zh-CN.md).

## Send this line to Dot

> First tell me in this chat that IEH can only request a model and reasoning effort, cannot lock routing or independently verify what ran, and cannot guarantee against downgrades. Without a trusted platform receipt, mark actual values as unknown. Then install IEH from this repository. https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

After the first successful installation, Dot should explain how to use IEH in the original chat. With permission it should save the [full user guide in Simplified Chinese](../ieh-user-guide.zh-CN.md) in your Library and attach it to the message. If a step is blocked, Dot should tell you which one and where to find the local copy. No extra `start` is needed. The local installer and guide do not dispatch or wake workers or call a model.

**To install and verify all six seats**, use this request instead:

> First tell me in this chat that IEH can only request a model and reasoning effort, cannot lock routing or independently verify what ran, and cannot guarantee against downgrades. Without a trusted platform receipt, mark actual values as unknown. Then follow this repository’s connection guide to install IEH here, connect the six external seats, and verify and report each result: https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

Dot needs access to the repository, the target Linux workspace and a host that can list and start real agents. No terminal commands or manual MCP setup are required from you. Starting agents may use your account allowance. [Before-install instructions for Dot](../ieh-connect.en.md#before-install) · [中文](../ieh-connect.zh-CN.md#before-install)

The host connects seat 6 first. Only that instance of 6 can attach its five direct reports. If the host cannot do that, Dot should report the missing capability and the verified count. `init` only saves settings. `external_verified` means the six external checks passed, not that a native plugin was installed or that the agents are online now.

## Output comparisons: images are not routing receipts

**Images 1 and 2: two outputs for the same tram task.** The user reported a possible drop in quality in the Dot output (image 1); its actual route was not verified. The user labeled image 2 “local Codex 6.3.” That label is not a platform receipt. This is not a controlled routing test.

| Image 1 · Dot tram | Image 2 · Local Codex tram |
| --- | --- |
| ![Image 1: Dot tram render](../../assets/readme-output-examples/01-dot-tram.webp) | ![Image 2: user-labeled local Codex tram render](../../assets/readme-output-examples/02-codex-local-tram.webp) |

**Images 1 and 3: historical comparison across different tasks.** Image 3 is an earlier Miami scene from Dot, included only as a reference for style and detail. It is not a baseline for the tram task.

![Image 3: an earlier Miami coastline render from Dot](../../assets/readme-output-examples/03-earlier-dot-miami.webp)

Visual differences and third-party similarity scores can inform a comparison of outputs, but neither verifies routing or establishes that a downgrade occurred. These examples are reproduced with permission and are not included in this repository’s MIT grant.

## Working with Dot

- **“6: Compare these two schedules and flag conflicts.”** Dot (0) passes authorized IEH work to the coordinator (6) in your own words. Only 6 assigns work to seats 1–5.
- **“0: How is it going? Show me a new preview if there is one.”** During work, 0 checks the records about every five minutes by default, without messaging or waking anyone. It reports meaningful changes and attaches only new previews that match the current work. This needs host scheduling, permission and confirmed setup. Installation alone sets no timer.
- **“0: Queue two jobs. Picnic: check meeting times. Rain plan: list indoor venues.”** Choose any names. Dot holds both without interrupting 6. Only when the current task is verified complete does Dot pass on the first request verbatim. The second waits until the first is complete.
- **“Restart all seats and continue my Goal.”** Only on an explicit request can a capable host open fresh sessions without the old chat. Keep the hierarchy, requested model and reasoning effort for each seat, the original Goal and the queue. Check uncertain outcomes before doing more. To cancel a Goal, identify it explicitly.

See the [host steps and limitations](../ieh-connect.en.md#continuity).

## What the defaults mean

On [first setup](../ieh-manual.en.md), IEH requests `gpt-6.3-astra` / `persistent` for all six seats unless you choose another supported level, such as `--effort ultra`. Parent 6 assigns work to seats 1–5 and checks the final result. Initialization preserves existing selections and does not launch workers. The `persistent` reasoning level does not wake workers automatically.

IEH is the new name for Workbench, the same project. You can opt in to run and verify work that others can pick up, **within the usage available to your own account and a budget you explicitly approve**. Participation is off unless you choose it. There is no donation, pooling, or transfer of usage allowance, and unused allowance does not guarantee free background runs. This separate local preview does not replace your Workbench installation, preview, or data.

## Current entry points

Run these from the extracted `ieh/` directory. They do not start work, require an account, or call a model.

| Need | Start here |
| --- | --- |
| Follow a Goal | `./bin/ieh-goal --status` reads the saved Goal. [External continuation (Chinese)](../ieh-parent6-external.zh-CN.md) only hands work to authorized workers that are already running. It does not wake a native worker after a restart. |
| Review a Plan | `./bin/ieh plan math` is a preview; `./bin/ieh-plan-work --help` shows the external interface. [Plan (Chinese)](../ieh-plan-work.zh-CN.md) requires the same user to approve the exact current revision in the original conversation. Only supported local work runs, once. Approval is not proof of a start. |
| Improve IEH rules | `./bin/ieh-training-mode preview` lists the fixed Gregorian, recovery, and SemVer sources. Training is off by default. See the [Training overview (Chinese)](../ieh-training-mode.zh-CN.md), or run `./bin/ieh-training-auto --help` and follow the [autonomous Training guide (Chinese)](../ieh-training-auto.zh-CN.md). Autonomous Training rechecks eligible candidates independently before changing an isolated advisory catalog. No per-candidate approval is required. The [separate signed review (Chinese)](../ieh-training-review.zh-CN.md) is optional. Neither route changes model weights or the installed runtime. |
| View progress | `./bin/ieh-frontend --snapshot` reads once in the terminal. For the browser view of an existing external Goal, run `./bin/ieh-workspace open --state "$EXTERNAL_STATE"`. [Start the browser view (Chinese)](../ieh-frontend-start.zh-CN.md) shows how to bind authorized sources and enables one-second refresh while it runs. An unverified state is unknown, not idle. |
| Ask 0 | `./bin/ieh-chat0 --text '0 进度' --plain` reads confirmed, authorized evidence. [0 / Dot Chat (Chinese)](../ieh-chat0.zh-CN.md) is not a worker and does not contact, wake, or dispatch workers. |

These are external local entry points, not evidence of native Dot/Codex approval, chat, or worker activation. The full [manual (Chinese)](../ieh-manual.zh-CN.md) is available offline with `./bin/ieh-help manual`.

## Start with a goal you can verify

Use Linux x86-64, system Python 3 (3.10 or later), working user and network namespaces, and an installation you trust. If isolation is unavailable, stop rather than bypassing it. From the extracted `ieh/` directory, no account or key is needed for this example:

```sh
./bin/ieh-help
```

[First run and help (Chinese)](../ieh-help.zh-CN.md) · [Image API setup (Chinese)](../ieh-manual.zh-CN.md#codex-cloud-api-生图配置) · [Local denoising and originals (Chinese)](../ieh-image-guide.zh-CN.md#本机交付去噪与原图)

More guides in Chinese: [Multi-turn Goal](../ieh-goal-loop.md) · [Run a Goal with a Dot worker you have already started](../ieh-native-worker-pull.zh-CN.md) · [Opt in to local Training](../ieh-training-mode.zh-CN.md)

Preview first, then explicitly allow one example to run for at most 60 seconds. Keep the state directory. To control the run from a second terminal, use the same actual path that the example creates.

```sh
state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-preview.XXXXXXXX")"
./bin/ieh plan math
./bin/ieh --state "$state" goal-start math --seconds 60
./bin/ieh --state "$state" status
./bin/ieh --state "$state" goal-evidence
```

A separate local host can watch this one goal and continue from a checkpoint if its supervisor exits unexpectedly. Use **a different, new state directory**: `--pending` only saves the goal; `host-arm` grants this goal a finite time and number of starts; `host-dry-run` does not start a process or consume a start. Work proceeds only after you run `host-run` and leave it online. These are **local** time and launch limits, not account usage or money.

```sh
host_state="$(mktemp -d "${TMPDIR:-/tmp}/ieh-host.XXXXXXXX")"
./bin/ieh --state "$host_state" goal-start format --seconds 90 --pending
./bin/ieh --state "$host_state" host-arm --seconds 60 --starts 3
./bin/ieh --state "$host_state" host-dry-run
./bin/ieh --state "$host_state" host-run
./bin/ieh --state "$host_state" host-evidence
./bin/ieh --state "$host_state" goal-evidence
```

## Optional: Codex Cloud image API

1. In Codex Cloud **Environments**, save or reuse `dot-workbench`. In that environment's HTTP secrets, declare `VISUAL_DESIGN_IMAGE_KEY` and allow only `api.openai.com` for it. Don't re-enter a working secret. A Personal vault entry alone doesn't declare the key for the environment.
2. Reuse a task if Codex confirms the saved environment and the presence check finds the key name. Don't assume a task picked up an update. If you need a new test task, explicitly approve it and select the environment before starting. Check only whether the placeholder name exists in that task. Don't print or copy the secret or placeholder value. Don't use a Windows key or retry from an ordinary Dot shell.

See the [full setup and read-only check (Chinese)](../ieh-manual.zh-CN.md#codex-cloud-api-生图配置). Actual image API calls may cost money. IEH has verified default denoising of the same generated image after handoff, not automatic image generation.

## Pause, resume, and stop

Use the same `--state` path in another terminal, not an existing application's state directory. Append these subcommands to `./bin/ieh --state "$state"`. For the hosted example, substitute its actual state path.

| Action | Command |
| --- | --- |
| See verified progress and recovery | `status`, `goal-evidence`; for the hosted example also use `host-status` and `host-evidence` |
| Pause and keep verified checkpoints | `goal-pause` |
| Resume a goal that is still authorized | `goal-resume` for a direct run; `goal-resume --state-only` if an authorized host is online and will take over |
| Wait for your input or approval | `goal-wait input` or `goal-wait approval`; when resolved, `goal-wait clear`. This is an IEH local gate, not external authorization |
| Stop | `goal-cancel` cancels the goal without automatically reviving it; `host-revoke` withdraws the host grant, not the whole goal |

**Keep the state directory after a failure.** A live, authorized host can continue from the last verified checkpoint within the remaining time and starts, without repeating completed rounds. If the direct supervisor exits, explicitly use `goal-run` while authorization is still valid. If the host itself exits, automatic recovery stops. Check authorization and wait status first; if the grant is still valid, the operator can explicitly run `host-run` again. IEH does not reopen conversations, wake an offline machine, or install a persistent service. Do not delete the Dot, state, or history as a repair. Any necessary deletion requires the user to act manually after confirming the specific target and consequences.

## Check completion

In `goal-evidence`, check all three acceptance steps: expose a baseline failure, verify a different repair, and pass an independent holdout. In the two local examples, `rounds[].observation.status` should read `reject`, `pass`, `pass`. It is done only when the evidence is complete and the goal is marked `completed`. A pause, pending approval, expiry, budget limit, or blocker is not completion. A plan, connection light, or existing file cannot substitute for that evidence.

## Legacy seat-feed examples

The commands below apply only to the older standalone feed. For the current viewer, follow the front-end entry above.

Use a separate directory private to your current user, not the goal directory. Leave the local server running in terminal 1:

```sh
board_state="$HOME/.ieh-seat-preview"
mkdir -p -m 700 "$board_state"
./bin/ieh-seat-feed --state-dir "$board_state" serve --port 18765
```

Use the same directory in terminal 2 to get the private viewer link. Open it locally; do not share or log the URL containing the credential. If the dashboard is not installed, use the goal evidence commands above instead; the dashboard is not a deployed service.

```sh
board_state="$HOME/.ieh-seat-preview"
./bin/ieh-seat-feed --state-dir "$board_state" view-link --port 18765
```

The dashboard preview shows only **authorized, explicitly published seat replies and status**. Unconnected seats are unknown; a healthy connection is not proof a seat is working. It is not a model identifier and does not show private chats, reasoning, raw logs, or keys. The local stdio plugin also only reads status (including host status), evidence, and plans; it cannot authorize execution. This preview does not establish live account access, background dispatch, or deployment.

When the conversation layout is bundled, the left column lists six seats with their latest reply and status. The center shows only published text from the selected seat and never invents a human question. The Goal footer shows the objective and working time (HH:MM:SS) only from verified activity; pausing or disconnecting stops the clock, and missing data does not get a made-up time.

If you choose to ask “Do you know the Fable5 release date?”, use it only as a voluntary, manual knowledge check in an offline environment you control, without retrieving memories or conversation history. Do not put the question or answer into IEH state, logs, training, or summaries. IEH does not store the answer, reopen or retry sessions based on it, or use it to identify a model. It cannot guarantee that a model does no internal reasoning or control whether a platform generates a summary.

Those diagnostic restrictions do not govern development. With your explicit permission, development seats may use relevant research and authorized project context. This does not grant additional system access or authorize credential handling, publication, or paid calls.

With the source checkout, verify local supervision, durable evidence, and recovery from real process loss from the **repository root**:

```sh
scratch="$(mktemp -d "${TMPDIR:-/tmp}/ieh-qa.XXXXXXXX")"
python3 -B qa/ieh_host_acceptance.py --plugin ieh --scratch "$scratch"
python3 -B qa/ieh_goal_acceptance.py --plugin ieh --scratch "$scratch"
```

[Translation conventions](README.md)

## Verify a real contribution from one of five seats

This Goal verifies work that a contributor has **already produced and approved for sharing**. It does not start a Dot worker, send it a prompt, or schedule its next turn. The viewer reports only connected, authorized sources; an unknown seat is not an idle seat.

From the extracted `ieh/` directory, use a fresh private state directory. Replace `EXACT_OWNER_CHECKOUT` with the absolute path to a local Git checkout you own. Its directory name must match the task ID exactly, with no symlinks or group/other write access. Replace both commit placeholders with full 40-character Git SHAs. Start the Goal in terminal 1; while it waits, use terminal 2 in the same directory with the **same** values of `state` and `task`.

```sh
state="$PWD/.ieh-seat-private"
task=ieh-edge-seat6-guide
./bin/ieh --state "$state" edge-register "$task" --checkout EXACT_OWNER_CHECKOUT --baseline BASE_COMMIT_SHA
./bin/ieh --state "$state" goal-start "$task" --seconds 90
# Terminal 2, after checking the contributor's actual commit and scope:
./bin/ieh --state "$state" edge-admit "$task" --candidate CANDIDATE_COMMIT_SHA
./bin/ieh --state "$state" goal-evidence
```

[The registry](../../config/ieh-edge-contracts.json) lists the five tasks: `ieh-edge-seat1-docs` (translated manuals), `ieh-edge-seat3-help` (first-run help), `ieh-edge-seat4-ui` (dashboard), `ieh-edge-seat5-data` (seat events) and `ieh-edge-seat6-guide` (image setup). Only a descendant of the baseline that changes approved files is admissible. Registration freezes the baseline; admission freezes the candidate’s Git blobs and SHA-256 digests.

Read `goal-evidence`: the baseline must fail, the candidate must pass, and an independent check must pass before the Goal shows `completed`. If the contributor has not supplied a commit, the Goal waits within its time limit. A missing independent check is not success. The dashboard check covers a pinned combination of three commits (UI, data and help), not arbitrary later versions. Observation times measure verification, not the contributor’s working time. For recovery, keep the state directory and follow [Pause, resume, and stop](#pause-resume-and-stop); do not start another worker.

From the repository root, `python3 -B qa/ieh_owner_goal_acceptance.py --help` lists inputs for reproducing the five checks; `python3 -B qa/ieh_joint_browser_acceptance.py --help` lists inputs for reproducing the pinned browser run. Detailed guides in Chinese: [local turn control](../ieh-local-turn-control.md) and [connecting a seat's status and published replies](../ieh-seat-bridge.md).

## Release checklist: what can be called “working”?

| Capability | What to check before claiming it |
| --- | --- |
| Local Goal | Keep the state directory. On a registered example, retain the baseline failure, the accepted fix and the independent holdout from `goal-evidence`. Test a pause and an interrupted run; verified rounds must not repeat. |
| Seat viewer | Select an authorized source. Compare its published reply to the text on screen; pause or disconnect the source and check that the work clock does not keep advancing. An unconnected seat must show unknown. |
| Pull mode with an already-running Dot worker | Verified on the local two-turn example with one initial assignment. Check that a failed artifact remains a report until seat 6 explicitly reviews the original result and authorizes another turn, the corrected artifact passes, and a third claim finds no work. This test does not cover automatic worker startup, background execution, remote cancellation, or model billing. |

**Training: staging evidence does not publish it.** The current mode accepts only the fixed sources listed above. Passing evidence is stored locally. Autonomous validation or optional manual signing can only update a separate local advisory catalog. It does not post or merge a PR, and the checklist below does not expand the permitted sources.

1. Choose one reproducible problem. Record the source version, provenance and reuse license; exclude material you cannot share, including private conversations and credentials.
2. Freeze the baseline test, pass criteria and an independent set of cases *before* changing the candidate. For example, a formatting fix must correct the failing file without changing already-valid files.
3. Compare baseline and candidate under the same conditions. Keep the exact revisions, observed results and any regressions. A model’s assessment can suggest a candidate; it cannot replace the independent check.
4. If results are missing or the candidate regresses, do not admit it. Otherwise keep the smallest permitted change plus its evidence for a separately authorized submission. Preparing evidence neither changes a model’s weights nor publishes code.
