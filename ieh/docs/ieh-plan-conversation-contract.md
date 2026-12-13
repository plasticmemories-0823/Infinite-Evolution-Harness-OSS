# Local Plan conversation rehearsal

This is a **synthetic, non-executing** layer for the local Plan draft logic. One temporary private Linux directory holds one synthetic conversation and its draft history. The fixed project is an anonymous card dashboard. “Investigate” returns only facts built into the experiment. It does not inspect a repository, call a model, read chat history, or use the network. Clarifying answers record typed choices in this private state only; they are not project edits. The former Plan prototype and its state directory are unchanged.

The rehearsal follows the [Codex Plan interaction](https://learn.chatgpt.com/docs/developer-commands): inspect before changes, ask for missing choices, revise and present within the same conversation, then let the user explicitly choose whether to implement. The valid refinement utterances are a small fixed Chinese/English vocabulary in this one example, not arbitrary natural-language planning. Neither simulated choice starts or transfers to a real conversation.

## Operator path

Use the same `--conversation` value returned by `open` and the same dedicated private `--state` directory for every command. The prefix in subsequent commands is `./ieh/bin/ieh-plan-conversation --state PRIVATE --conversation CONVERSATION_ID`.

1. Start with `./ieh/bin/ieh-plan-conversation --state PRIVATE open`. Then run `investigate` to see the fixed evidence and `ask` for the next question.
2. Answer the actual pending question, e.g. `answer --question coverage --choice mobile`. Ask again, then use `answer --question focus --choice readability`. Until both have been answered, `present` will refuse to create a proposal.
3. Run `present` and read the draft. Try `printf '也检查桌面' | <prefix> refine --expect CURRENT_SHA`. That updates the checklist and presents a **new** version. An unknown sentence is not executed, retained, or treated as approval; it opens a clarification gate. A recognized change or explicit `keep --expect CURRENT_SHA` clears that gate.
4. One explicit `choose --decision implement --expect CURRENT_SHA` records the choice for the **currently reviewed** revision and emits the same non-running proposal on a retry. This is the confirmation in the rehearsal; there is no additional Plan confirmation click. The default choice is `same-chat`. `--context new-chat` records a proposed fresh context only. A fresh context is never created here.
5. Re-read the exact handoff with `handoff --expect CURRENT_SHA`; `history --revision OLD_SHA` is for reference only. You cannot choose an old version, change a recorded context implicitly, or consume a handoff by rerunning the command.

## Integration and security boundaries

- The private record uses owner-only file permissions, a bounded durable event sequence, a local lock, and atomic replacement. Each presentation pins the whole draft revision. Changing a previous revision or supplying a different conversation ID fails closed. Local directory ownership is the authority for this rehearsal; the random ID and owner-scope SHA are correlation values, **not** authentication or trust across processes running as that owner.
- The handoff is `ieh.plan-conversation.handoff/v1`. Its deterministic `proposal_id` binds the local owner scope, conversation ID, Plan revision and context preference. Approval of this proposal cannot substitute for a Goal's identity, generation, operation ID, or independent dispatch authorization. It must not be forwarded as proof that a user authorized execution on another host.
- A result labeled `not_running` has `is_execution_authority`, `goal_created`, `goal_started`, `budget_started`, `dispatched`, and `external_session_created` all false. This module never invokes the Goal CLI (including the misleading `goal-start --pending`, which would start a budget), a provider, shell commands from draft text, or a network endpoint. A genuine live execution requires a separate authorized and independently verified bridge.
- A future UI can render the embedded Plan projection as literal text. Do not use this experiment as an automated parser for actual customer messages or a public form. Keep this synthetic route distinct from actual conversations, actual local repositories, and production state.

Replay with disposable test data:

```sh
python3 -B -m unittest discover -s tests -p 'test_ieh_plan_conversation.py'
```
