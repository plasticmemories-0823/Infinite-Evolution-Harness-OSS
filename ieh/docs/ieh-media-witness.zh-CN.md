# 本地 MP4 技术见证

用 `ieh-media-witness` 复核已锁定的成片和原报告。它读完整文件、实际解码并输出一份新的 JSON 见证；不覆盖 MP4 或报告，不发送素材，也不给动作、表演、剪辑或声音听感打分。

## 核对已有报告

在已获准的**隔离 Linux 环境**中解析媒体，断开网络后再运行。需要支持 `fd:` 协议的本机 `/usr/bin/ffmpeg` 和 `/usr/bin/ffprobe`。从包内 `ieh/` 执行下面的命令。 `MP4`、`REPORT` 是普通文件的绝对路径；两个完整 SHA-256 取上一阶段已锁定的原始文件摘要。不要给一份临时替换的成片重算摘要后当成原版本。

```sh
unshare -Urn -- ./bin/ieh-media-witness \
  --artifact "$MP4" --artifact-sha256 "$APPROVED_MP4_SHA256" \
  --report "$REPORT" --report-sha256 "$APPROVED_REPORT_SHA256"
```

原报告的 `schema` 为 `ieh.media-review-report/v1`，含 `artifact_sha256`、`frames_decoded`、`video_ms`、`audio_ms`、`fps_num`、`fps_den` 和 `review_windows`。帧率用最简分数，计数和时间都用整数。每个窗口用 `id`、`start_frame`、`end_frame_exclusive`；帧索引从 0 开始，结束帧不含在窗口内。

## 匿名试跑

下面只生成两秒左右的合成图案和正弦音，不读任何现有资产。试跑结束自动清除临时文件。

```sh
unshare -Urn -- sh -eu <<'SH'
demo=$(mktemp -d)
trap 'rm -rf -- "$demo"' EXIT
mp4="$demo/sample.mp4"
report="$demo/original-report.json"
/usr/bin/ffmpeg -v error -nostdin -f lavfi -i testsrc2=s=96x64:r=24000/1001 \
  -f lavfi -i sine=frequency=440:sample_rate=48000 -t 2.002 -threads 1 \
  -c:v libx264 -c:a aac -ac 2 "$mp4"
mp4_sha=$(sha256sum "$mp4" | cut -d ' ' -f 1)
cat >"$report" <<JSON
{"schema":"ieh.media-review-report/v1","artifact_sha256":"$mp4_sha","frames_decoded":48,"video_ms":2002,"audio_ms":2002,"fps_num":24000,"fps_den":1001,"review_windows":[{"id":"middle","start_frame":10,"end_frame_exclusive":14}]}
JSON
report_sha=$(sha256sum "$report" | cut -d ' ' -f 1)
./bin/ieh-media-witness --artifact "$mp4" --artifact-sha256 "$mp4_sha" \
  --report "$report" --report-sha256 "$report_sha"
SH
```

## 怎样读结果

- `technical_verified: true` 表示确切字节、解码和申报参数都核对成功。保存 `ieh.media-witness/v1` 输出时用与原报告不同的文件。报告被替换、参数不符或解码出错会拒绝，不生成通过的见证。
- `frames_decoded` 是实际解码计数，`fps_num / fps_den` 来自实际帧的时间戳间隔。毫秒取最近整数。审片窗带实际已解码帧数、首尾时间和帧数据摘要；这些字段不说明画面好坏。
- `audio_ms` 是与真实解码交叉核验的呈现长度，`audio_decoded_ms` 是解码得到的长度。AAC 的最后一帧可能带少量填充；工具分开报告两者，而不是把尾部填充当成额外正片。
- `visual_review_performed` 和 `visual_review_passed` 始终为 `false`。还要打开成片查看关键帧和前后过渡，试听后再判定视觉和混音。自动验收时，要由获准验收端把见证与同一成片 SHA 和对应审片规则绑定。

当前只核验单视频、单音轨的恒定帧率 MP4；文件限 16 GiB，报告限 64 KiB，窗口最多 16 个。不读取符号链接、外部轨道或网络地址；这些限制也不替代隔离环境。已另外在隔网用完整四分钟合成片验证：5760 帧、24/1 fps、音视频各 240000 毫秒、48 kHz 双声道，三个窗口都实际解码。没有查看真实作品。
