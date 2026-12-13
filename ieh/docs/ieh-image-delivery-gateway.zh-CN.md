# IEH 生成图交付：默认降噪、保留原图

新生成或按要求改好的图片，从 IEH **私有交付入口**出来时统一判断。兼容的单帧 PNG、JPEG、WebP 默认用已准备好的 CXP-2024 固定本地方法 esrgan60_l0；原件字节不覆盖。输出核对尺寸、逐像素透明度、色彩配置及粗粒度颜色/边缘变化，通过后优先交处理版 PNG。验收保护图像结构，不是美术评分；pixels_changed=false 表示确实运行，并且有效像素未改变。

- **明确要原图**时在本次交付指定 --raw，不为这次请求执行降噪。事后索取原件不影响之前的处理记录。
- **无法处理**（资源、依赖或禁网保护不可用，输入无法核实，更改过大，运行未确认）就选字节不变的原图；回执写 original_fallback 和具体原因。不无提示地复制成处理版，不换其它滤镜，不尝试远端模型。
- SVG 与 GIF 不光栅化、不压成单帧、不删已有帧。APNG、动画 WebP 或其它不能安全处理的格式也按原件交付。每张输出只走一次默认处理；并发、重复取件或处理结果没落盘均不重复运行或再次生图。
- 原稿必须是本次明确选定的**生成结果**。用户上传、参考图、工作区已有图、任意下载、代码截图、训练数据、浏览器缓存和聊天附件都不会被扫描或纳入。这个入口没有网络传输、自动上传、密钥读取和计费调用。

## 已接入口和还没接的入口

现有 IEH 没有原生图片回调：这不是对整个 ChatGPT/Dot 内置生图的拦截。旧 Workbench 概念图脚本在成功后交回 PNG 和同名 .png.source.json。下面是**经操作者授权的显式交接**，核对固定提供者、格式、配对记录和文件摘要，随后立即走默认交付策略。旧脚本直接在宿主里生成或自行发出的图不会自行进入这条线；原生 Dot、API 包装器和其它生成器只有主动将已获准的一次生成结果交给入口才在覆盖范围内。

~~~sh
umask 077
# 设置已有 IEH 0700 私有目录，可共享首次准备的资源。
ieh/bin/ieh-image-deliver --state "$IEH_STATE" init

# 仅由已获准的产生器或负责交接的操作者执行，不传密钥、提示语或参考原图。
ieh/bin/ieh-image-deliver --state "$IEH_STATE" accept-workbench \
  --image /selected/output.png --receipt /selected/output.png.source.json \
  --producer-file "$IEH_STATE/ieh-image-delivery-v1/producer.grant"

# 重取同一生成结果的原件，不重新生成或去噪：
ieh/bin/ieh-image-deliver --state "$IEH_STATE" deliver OUTPUT_ID --raw
~~~

首次交接就明确只要原图时，在 accept-workbench 那条命令上加 --raw。程序返回 output_id、outcome、reason、original 和应交付的 deliver 路径、两者 SHA-256、denoise_attempted（有无记录过一次本地运行尝试）及质量结果。init 不执行、安装或下载算法；只准备私有目录和许可。许可文件只给选定的本机产生者，不发给网页或其他人。

单独接本地提供者时，由其**可信本地适配器**调用 ieh_image_delivery.ImageDelivery.publish_generated。只在收到实际生成或编辑结果后传成功响应的原始字节、规范 MIME、同一输出稳定引用、公开约定的此次选择和产生者许可。不能由用户 JSON、图片元数据或文件中的指令选择命令、算法或权重。旧 Workbench 回执的摘要只验证受信本机图文一致性，不认证远端身份。同一系统账号的进程仍共享该账号权限；这里不充当跨账号隔离层。

## 本机运行与复查

适配器从首启的同一个 anime-denoise-b05017f9131c72afc957d1d25ea82ded320295ff 目录读取资源，在执行前重新核对原版代码、MIT 许可证、依赖清单、固定权重的长度和 SHA-256。也可用全局参数 --asset-state PATH 指向明确获准的另一个私有准备目录；不搜索缓存。下载或安装依赖是独立步骤。负责人所选 Python 需具备 Pillow；实际运行还需已有 CPU Torch、Spandrel、psutil 和 NumPy。单次仅处理一张、限 CPU 及 240 秒。执行子进程由 Linux 内核禁开新网络套接字；不能建立限制就选原图。无上游安装器、API 凭据或自动下载。这不是通用文件系统沙箱。

~~~sh
umask 077
python3 -B -m unittest discover -s tests -p test_ieh_image_delivery.py -v
~~~

复验用匿名 RGBA、多帧素材和不联网替身验证默认策略、并发与中断不重跑、原件身份及透明度；另在真实子进程检查 Linux 内核禁开套接字。替身通过不代表真实模型画质已验证。实际是否成功去噪以具体交付回执为准。
