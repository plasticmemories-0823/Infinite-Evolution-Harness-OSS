# 外置 IEH：核验、并存安装与回退

`ieh-bundle` 只处理 Linux 本地代码包，不执行待验包代码，不联网、不注册插件，也不启动工位或迁移 Goal。**先把新版本放在独立目录，再明确切入口。** 原版本一直保留。已启动的进程不会因入口改变而自动换版。

已有安装优先按[一句话原地更新与回滚](ieh-update.zh-CN.md)使用普通 IEH CLI；下列是底层离线核验命令。

## 先准备三项

如果由 Dot 自动安装，即使走下面的离线命令，也须先在原对话向本人发出[安装前告知](ieh-connect.zh-CN.md#before-install)，不能用只读核验或终端输出代替。

- 从你信任的工具副本运行 `ieh-bundle`，不要直接执行来源未核的待验目录里的脚本。需要 Linux、`/usr/bin/python3` 和支持目录锁、同目录原子改名的本地文件系统。
- `SOURCE` 指向待验 checkout 的 `ieh/`，`PIN` 是从独立可信记录取得的 `EXTERNAL-BUNDLE-MANIFEST.json` **原始字节**的 SHA-256（64 位小写十六进制）。现场给未知清单算摘要再相信它，不算验证来源。
- `PREFIX` 是当前用户独占的 0700 目录。两处路径都必须是无链接的绝对路径、互不包含。使用新前缀时可用 `PREFIX="$(mktemp -d)"` 做匿名试验；已有安装务必沿用原前缀。把状态放在代码目录之外。

以下变量应先按本次获准的版本赋值。每条命令都要核对退出码与状态再继续。

```sh
B="$TRUSTED/ieh/bin/ieh-bundle"
"$B" verify --source "$SOURCE" --manifest-sha256 "$PIN"
"$B" stage --source "$SOURCE" --prefix "$PREFIX" --manifest-sha256 "$PIN"
```

`verified` 是原包核验通过；`staged` 是新副本写入并复读通过；`already_staged` 是已存在同一份且重新核验通过。三者都不改变 `current`。输出的 `files` 为清单内文件数，另保留清单本身和版本目录下的安装回执。

## 第一次启用

仅在前缀里还没有 `current` 时：

```sh
"$B" activate --prefix "$PREFIX" --manifest-sha256 "$PIN" --expect-current none
"$B" status --prefix "$PREFIX" --manifest-sha256 "$PIN"
```

默认版本名就是清单摘要。`activated` 表示入口已切换；`current_verified` 表示重新核对了入口、回执和完整目标包。代码位于 `$PREFIX/releases/$PIN/ieh/`，稳定入口是 `$PREFIX/current/ieh/`。工具只创建或切换相对链接 `current → releases/版本`；不安装其他快捷方式。已有 `ieh → current/ieh` 的别名保留原状。

## 从已知版本切换或回退

先用新版本的 `SOURCE` 和 `PIN` 完成上面的核验与暂存。`OLD_PIN` 是原版本的清单摘要；下面假定原版本也以摘要命名。

```sh
"$B" activate --prefix "$PREFIX" --manifest-sha256 "$PIN" --expect-current "$OLD_PIN"
"$B" status --prefix "$PREFIX" --manifest-sha256 "$PIN"
```

确实需要回退时，明确指定保留的旧包和**目前**应当生效的版本：

```sh
"$B" rollback --prefix "$PREFIX" --manifest-sha256 "$OLD_PIN" --expect-current "$PIN"
"$B" status --prefix "$PREFIX" --manifest-sha256 "$OLD_PIN"
```

`rolled_back` 只表示入口已改回指定的已核版本。目标已经生效且当前预期匹配时返回 `unchanged`。回退不覆盖账本；旧代码能否写入新版状态须另行验证。

**旧目录以 40 位提交号命名时**，把该目录名作为 `--version` 传给目标命令。要从这样的旧版切走，须独立传入当前旧包摘要，不能拿目录名代替清单摘要。该标签本身不证明 Git 历史或签名。示例：

```sh
"$B" status --prefix "$PREFIX" --version "$OLD_COMMIT" --manifest-sha256 "$OLD_PIN"
"$B" activate --prefix "$PREFIX" --manifest-sha256 "$PIN" \
  --expect-current "$OLD_COMMIT" --expect-current-manifest-sha256 "$OLD_PIN"
```

仅在需要切回原提交目录时运行：

```sh
"$B" rollback --prefix "$PREFIX" --version "$OLD_COMMIT" --manifest-sha256 "$OLD_PIN" \
  --expect-current "$PIN"
"$B" status --prefix "$PREFIX" --version "$OLD_COMMIT" --manifest-sha256 "$OLD_PIN"
```

## 拒绝与恢复

- Git 只保留执行位。核验 checkout 时接受同一执行位的 0755/0700 或 0644/0600；新安装统一收紧到目录和可执行文件 0700、数据 0600。兼容旧式六字段 `receipt.json` 时逐一核对旧清单原权限、提交号、六条检查摘要的格式与文件数，不重跑回执里的命令。
- 拒绝额外或缺少的文件、路径逃逸、链接、异常权限、内容变化、未知回执、非受管入口和错误的当前版本。只接受 v1 清单，清单最多 2 MiB、至多 4096 条、单文件 16 MiB、清单内总量 64 MiB。
- 退出码 4 或 `unconfirmed` 时先停止。中断后分别用已知新旧摘要查 `status`，不能仅凭超时判断切换是否完成。未完成的版本目录不自动覆盖或删除，保留现场核对。不要绕过保护改动链接、改写清单或拼接其他目标的状态。工具用同一前缀目录锁串行化切换；同一系统用户必须可信，不要同时让其他工具改动该目录。

隔离复验（仅临时匿名包和临时前缀，测试不依赖当前源码清单已经重算）：

```sh
netns="$(readlink /proc/self/ns/net)" &&
unshare -Urn -- env -i PATH=/usr/bin:/bin LANG=C.UTF-8 IEH_QA_OUTER_NETNS="$netns" \
  python3 -I -B "$TRUSTED/ieh/tests/test_ieh_bundle.py" -v
```

测试通过不代表现有安装已切换或原生宿主已接通。更多条件见[成品验收五问](ieh-release-gates.zh-CN.md)。
