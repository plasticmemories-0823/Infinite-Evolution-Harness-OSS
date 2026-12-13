# 给自主训练补一组本机 SemVer 测试

`admit-local` 接受你自己编写、明确批准在本机使用的合成版本案例。它会记录材料、训练范围和授权版本，由程序自己算正确答案，再用随包固定留出检验同一候选。材料的许可声明不代表有公开分发权。这项功能只补验证，不新增建议、不改模型权重、不上传或发布。

## 用一条匿名案例试跑

从包内 `ieh/` 目录执行。下面新建空的练习范围，不碰已有训练。

```sh
demo=$(mktemp -d)
mkdir -m 700 "$demo/state" "$demo/private"
cli="$PWD/bin/ieh-training-auto"
version=ieh-local-witness-demo
scope=$("$cli" --state "$demo/state" enable --version "$version" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["scope_id"])')

material="$demo/private/witness.json"
(umask 077; cat > "$material" <<'JSON'
{
  "schema": "ieh.training.local-semver-witness/v1",
  "origin": "owner-authored-local-fixture",
  "permission": "owner-authorized-local-only",
  "cases": [
    {"kind": "core_numbers", "left": [33,9,0], "right": [33,10,0], "expected": "LT"}
  ]
}
JSON
)
sha=$(sha256sum "$material" | cut -d ' ' -f 1)
pin=$("$cli" --state "$demo/state" admit-local --scope-id "$scope" --version "$version" \
  --material "$material" --material-sha256 "$sha" --allow-local-use |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["pin_sha256"])')
"$cli" --state "$demo/state" local-intake --scope-id "$scope" --version "$version" --pin-sha256 "$pin"
```

此时回执显示已入队。前台运行：

```sh
"$cli" --state "$demo/state" run --scope-id "$scope"
```

看到 `waiting_no_new_source` 后，按 Ctrl+C 结束练习进程，再在同一终端查回执。已有训练若正运行，直接用原范围入队和查询，不用再启动一个进程。

```sh
"$cli" --state "$demo/state" local-intake --scope-id "$scope" --version "$version" --pin-sha256 "$pin"
"$cli" --state "$demo/state" stop
```

## 能提交什么？

材料必须是私有 `0700` 目录中的 `0600` JSON 文件，用绝对路径和文件原始 SHA-256 指定。不放历史、工位回执、凭据、网址或脚本；`--allow-local-use` 只授权这一份本地材料，不批准某条建议。每批 1–64 个案例，数值是 0 至 999999 的整数，版本核心是长度为 3 的数组。每个案例有 `kind`、`expected`（`LT`、`EQ`、`GT` 或 `REJECT`），以及下面这类的专用字段：

| `kind` | 其他字段 |
| --- | --- |
| `core_numbers` | `left`、`right`：两个版本核心 |
| `numeric_prerelease`、`build_equivalence` | `base`：版本核心；`left`、`right`：整数 |
| `release_boundary` | `base`：版本核心；`prerelease`：整数；`release_side`：`left` 或 `right` |
| `invalid_leading_zero` | `base`：版本核心；`side`：`left` 或 `right` |

程序不信任填入的 `expected`，会独立计算，再和候选输出比较。批内不能重复，也不能复用随包的学习案例或固定留出案例，颠倒左右同样算重复。批次上限不是训练总轮数。

同一整批只改排版、键序、案例顺序，或把 `A < B` 改写成 `B > A`，会拿到原 `pin_sha256`。`batch_identity_sha256` 识别等价整批，`submitted_raw_material_sha256` 对应这次提交的字节；首次材料、评测、授权代和回执不变。相反，单改标签不算等价，仍要接受独立检验。不同批次部分重叠不会抹去新案例。旧版目录首次执行 `admit-local` 时会在本地补建去重索引，不重算旧案例，不合并或删除旧记录。只读查询不建索引。

## 如何看结果？

- `queued` / `evaluating`：已入队 / 正在复算这批；都不算已通过。
- `duplicate_behavior`：补充验证和随包留出均通过，给出已有 SemVer 建议的原回执，原三份隔离建议不重做。
- `verified_reference_only`：两关已通过，但没有可复用的行为回执；只留下验证，不应用一条新建议。
- `rejected`：查看 `reason`。标签、固定留出或授权不合格时，本批不生效，原建议保留。

`evaluation_sha256` 是这批补充验证的摘要，`reference_evaluation_sha256` 是随包固定留出的复算摘要，`isolated_advisory_receipt_sha256` 有值时只指本批当时引用的回执。用 `receipt_state` 区分目前仍生效（`active`）、只剩历史记录（`historical`）、证据不足（`unverified`）和没有引用（`none`）。建议撤下后，新的补充材料通过验证也只记录 `verified_reference_only`，不会把旧建议重新应用。要看现行建议的固定留出成绩，见[只读核对回执](ieh-training-auto.zh-CN.md)。

自动训练的 `stop` 持久停止处理；就算明确重新启用同一范围，旧授权代（epoch）未消费的批次也不会重评或生效。重复提交等价整批只读回旧入队记录，不刷新授权，已记的结果仍可查。
