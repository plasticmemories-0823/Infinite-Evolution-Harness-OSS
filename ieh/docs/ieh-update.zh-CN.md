# IEH 原地更新：不重装，不换目标

已经安装过 IEH 时，把这句发给能访问**原安装环境**的 Dot：

> 请把本机已有的 IEH 原地更新到官方最新正式版，保留原连接、工位、Goal 和队列。https://github.com/plasticmemories-0823/Infinite-Evolution-Harness-OSS

Dot 在原 Linux 环境从官方仓库核对**实际已发布、允许原地升级**的发行版、完整 Git 提交号和清单 SHA-256。只在新的私有目录取得该提交的公开源码。不能把某分支叫「最新版」当作验证，不能信任下载目录里自给的校验值，也不能先运行网络脚本再验证。查不到可信的发行元数据、原稳定入口、旧版摘要或者兼容边界时就停止。请勿把现役目录、密钥、聊天、工作文件或队列上传到 GitHub。

## 已支持 ieh update 的安装

以下是 Dot 或维护者使用的 CLI；普通用户不必自己执行。使用原来的稳定入口，不重新运行安装器：

```sh
IEH="$PREFIX/current/ieh/bin/ieh"
"$IEH" update status --prefix "$PREFIX"
"$IEH" update apply --prefix "$PREFIX" --source "$VERIFIED_CHECKOUT/ieh" \
  --manifest-sha256 "$NEW_PIN" --expect-current "$OLD_VERSION"
"$IEH" update status --prefix "$PREFIX"
```

- $PREFIX 必须是原有受管私有安装，而不是仓库、状态目录或新位置。从安装后的稳定入口调用时，--prefix 可以省略；不要用另一台电脑的路径。
- $NEW_PIN 是从官方可信公开的原始清单 SHA-256 读出的 64 位小写十六进制值。发布者在发行说明写明完整提交和清单摘要；Dot 核对发行标签、完整提交固定的清单原始字节和这个独立发布值一致。不信候选目录自报的摘要，不下载或传输私有状态。
- $OLD_VERSION 从同一安装的只读状态取得。如果是 40 位旧提交标签，status 用 --current-manifest-sha256 提供独立旧摘要，apply 或 rollback 另带 --expect-current-manifest-sha256。40 位目录标签不是 Git 或签名证据。
- 只有 updated 或 unchanged 且随后在稳定入口读到同一摘要的 current_verified，才说已更新；输出新旧版本、实际结果和任何阻碍。CLI 本身不联网，也不会自动发现、安装或选择某个发布。

## 第一次从不认识 update 的旧版本升级

使用**原安装中已经信任的** ieh-bundle 把公开候选核验、暂存到独立空目录。只在验证成功、且 staged 或 already_staged 与已批准摘要完全匹配后，才能运行那个已校验的本地副本。不要 activate 临时目录，不在原目录执行安装器。

```sh
TRUSTED="$PREFIX/current/ieh/bin/ieh-bundle"
BOOTSTRAP="$(mktemp -d)"  # 新私有空目录，和原前缀、公开源码都分开
"$TRUSTED" status --prefix "$PREFIX" --manifest-sha256 "$OLD_PIN"
"$TRUSTED" stage --source "$VERIFIED_CHECKOUT/ieh" --prefix "$BOOTSTRAP" \
  --manifest-sha256 "$NEW_PIN"
LOCAL="$BOOTSTRAP/releases/$NEW_PIN/ieh"
"$LOCAL/bin/ieh" update apply --prefix "$PREFIX" --source "$LOCAL" \
  --manifest-sha256 "$NEW_PIN" --expect-current "$OLD_PIN"
"$PREFIX/current/ieh/bin/ieh" update status --prefix "$PREFIX"
```

只处理 64 位清单名的旧版本时，上例 OLD_PIN 就是旧版本号。对 40 位老目录，第一行 status 增加 --version OLD_COMMIT；apply 用 --expect-current OLD_COMMIT 并加 --expect-current-manifest-sha256 OLD_PIN。所有值按实际发行及本机证据取，不从聊天猜。不提供可执行新版本或无法核定原目录时，不绕开门禁。

## 回滚、失联和工作边界

明确需要回退时，在现有已核版本和完整旧代码仍留存的前提下：

```sh
"$PREFIX/current/ieh/bin/ieh" update rollback --prefix "$PREFIX" \
  --manifest-sha256 "$OLD_PIN" --expect-current "$NEW_PIN"
```

如回到旧版后稳定入口没有 update，用先前那个已验证的本地更新器执行 update status，或用旧版已知的 ieh-bundle status。回退只换代码，不回滚或写入工作数据；版本的状态兼容并不能从「回滚成功」推出。发布备注要求迁移或不能承诺兼容时，这个路径停止，不强行切换。

中断或结果不明先核同一前缀的 current，而非重跑安装、修改链接或启动工位。过程只能看到旧版或完整核验后的新版；未发布的暂存残留不会成为当前版本，也不作为新权限。若仍是已验证的旧版，可在原授权仍有效、来源与目标完全相同时重新暂存；若新版已生效，读回即可，不再切。异常的目标目录或旧包损坏要报告，不覆盖、不清理陌生文件。

更新不调用初始化、接入、首次欢迎发送、Goal 恢复、领取或派发；不迁移工作状态，不重启旧进程。已运行进程继续使用自己启动时的代码；对新进程的任何启动需单独授权。首次欢迎记录保留为历史，不因更新重复发送；如果旧回执不适用于当前版本，只查历史或按需读取新版手册，不重置首次记录。它不是原生 Dot、Codex 独立环境或整机更新。
