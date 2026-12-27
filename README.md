# 静阅 · 本地书库

用浏览器阅读本地 TXT 小说和图片漫画。Rust 服务内嵌前端和 SQLite，运行时无需联网。书库只读，登录后才可访问作品、封面和进度。

## 首次启动

在源码根目录使用支持 Rust 2024 和 let chains 的工具链与 C 编译器。下列命令适用于 macOS 和 Linux。

如需单独复制构建源码，请保留 `Cargo.toml`、`Cargo.lock`、完整的 `src/` 和 `web/`。浏览器标签、书签和主屏幕图标随网页一起编入二进制。更换图标时同步更新 `web/index.html` 中的图标版本参数并重新构建。

```sh
cargo build --release --locked
mkdir -p library
./target/release/jingyue init && ./target/release/jingyue
```

首次按提示输入两遍至少 12 个字符的密码，输入不回显。打开 [本机书架](http://127.0.0.1:7878)，用刚才的密码解锁。按 Ctrl+C 停止。再次运行只需 `./target/release/jingyue`。已有其他书库时，在初始化和运行前分别设置下面的书库和数据目录即可。

在 macOS 上，完成编译并准备好 `library` 目录后，也可双击 **启动静阅.command**。脚本进入自身目录，在没有密码配置和数据库时引导设密，启动后打开浏览器。保留终端窗口即可使用，按 Control+C 退出。已有配置不会被覆盖。可用 `JINGYUE_OPEN=0` 关闭自动打开浏览器。

### 可选原创示例

源码不包含任何用户书库。可以用 Python 和 Pillow 在一个**尚不存在**的独立目录里生成《潮汐邮局》合成示例，共 4 个小说条目、2 话、4 页和一张封面。生成器完全使用自带的原创文本和绘图代码。下面使用独立的示例进度库，请先停止其他占用同一端口的实例。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install Pillow
.venv/bin/python examples/create_demo.py demo-library
export READER_LIBRARY=demo-library READER_DATA=demo-data
./target/release/jingyue init && ./target/release/jingyue
```

## 阅读

- 整卡打开详情，右侧「续读」跳到最近阅读位置。轻点小说正文或漫画画面任意位置显隐工具栏。手机看漫画时，返回作品详情，选择「小说」再点「续读」可恢复同作小说进度。桌面漫画和小说阅读页保留顶栏直达切换按钮。
- 小说默认从上往下连续阅读，当前章载入后预取下一章。可用上一章、下一章直接跳转，或调整字号、底色和行距。小说记录当前章节及章内比例。
- 漫画按屏幕宽度等比显示，上下滑动或滚动鼠标滚轮可连续跨页、跨话。轻点画面不会翻页。桌面保留底部翻页按钮、页码和进度条，也可用键盘 ← 和 → 翻页。漫画按话和页恢复，手动翻页回到目标页顶端。
- 打开或续读漫画时优先显示当前页，即使不滚动，也会按顺序逐张预取后续图片，最多延伸到下一话前 3 页。只有附近几页提前解码。预取不计已读，失败会跳过，读到该页时可点重试。切到后台暂停预取，返回后验证会话再继续。
- 前瞻窗口随阅读向前移动，最多 64 页，累计达到 48 MiB 后停止追加。加密存储不可用时缩至 8 页、6 MiB。字节数按下载完成的图片计算，单张超过 8 MiB 时停止远端预取，紧邻页面仍优先加载。

### 漫画图片复用

同一标签页内，同一图片的并发加载共用一个请求。回滚、重选目录或续读时优先复用压缩图片，内存最多保留 24 张、合计 12 MiB，优先淘汰最近最少使用的图片。屏幕外的阅读节点仍按原窗口回收。

在 HTTPS 或回环地址上，浏览器支持 Web Crypto 和 IndexedDB 时，还会用 AES-GCM 加密保存最多 128 张图片，单张原图上限 8 MiB，密文和随机数合计最多 96 MiB，超限时先淘汰最早写入的图片。刷新后先验证会话、读取最新书库索引，再按会话、文件路径标识及扫描版本复用。解密密钥只在内存中使用，不写入站点存储。退出或锁定时清理缓存，新会话不能读取旧密文。图片接口仍需登录并返回 `private, no-store`。

浏览器存储不可用时只用内存。超限、被清理、写入尚未完成、换会话或扫描发现文件变化后，可能重新下载。阅读中保留当前索引，回书架更新或刷新后使用新索引。封面与漫画页为不同资源。图片命中不会省略会话校验、索引或进度请求。
- 网络慢时可以留在占位处等待，也可以滚回已加载的内容。滚回后，迟到的正文或图片不会把你带到下一章或下一页。

## 配置和存储

相对路径以启动目录为准。换书库时建议同时指定独立的数据目录，首次初始化和启动使用相同的环境设置。

|环境变量|默认值|说明|
|---|---|---|
|READER_LIBRARY|library|已存在的书库根目录，运行时只读|
|READER_DATA|data|独立的可写目录，不能与书库互相包含，也不要在此路径中使用 `..`|
|READER_ADDR|127.0.0.1:7878|仅供本机 HTTP 使用，请保持环回地址|
|READER_SCAN_SECONDS|10|后台检查间隔，单位为秒。设为 0 关闭定时检查，保留启动与手动扫描|
|READER_HASH|读取 data/password.argon2|可选的完整 Argon2id PHC 字符串，优先于密码文件|
|READER_SECURE|未设置|设置后登录 Cookie 附加 `Secure`；HTTPS 反代传入 `X-Forwarded-Proto: https` 时自动附加，无需设置|

`init` 在检查路径后创建权限为 0600 的哈希文件。也可以在终端用 `READER_HASH="$(./target/release/jingyue hash)" ./target/release/jingyue` 临时指定新密码。重新生成哈希会改变会话绑定，若需保留自动登录，请沿用相同的哈希和数据库。不要共享哈希、数据目录或浏览器 Cookie。

`data/app.db` 存放索引、会话摘要、已访问章节及两种阅读位置。未勾选时使用会话 Cookie，服务端上限 24 小时。勾选后有效期为 30 天。书架「··· → 锁定并退出」立即撤销当前会话。主题、字号和行距记录在当前浏览器，书架与正文可分别选择主题。页面按服务器返回的会话剩余时间自动锁定。切入后台时会遮住阅读内容，回到前台重新验证后才显示。所有内容及 API 都经服务端鉴权，登录接口除外。响应使用 private, no-store，图片在鉴权后才比较 ETag。

## 书库结构

```text
library/
  潮汐邮局/
    meta.toml
    cover.jpg
    novel/
      001-序章.txt
      novel.txt
    manga/
      第1话 蓝信封/
        page1.jpg
        page2.jpg
      第2话 借光/
        page1.jpg
        page2.jpg
```

每部作品一个目录。小说和漫画可只提供一种。图片支持 JPG、PNG、WebP。封面按 cover.jpg、cover.png、cover.webp、漫画首图、文字顺序回退。文件名的阿拉伯数字按数值排序，例如 2 排在 10 前。隐藏条目不参与枚举。请使用普通文件和目录，读取前会解析实际路径并检查书库边界。

`novel.txt` 按行首的「第一章」「第 2 回」等标题切分，标题之前保留为序言，无标题时保留为一章。其他 TXT 一文件一章，可同时存在。优先 UTF-8，兼容 BOM，无效 UTF-8 回退到 GB18030（含 GBK）。可选的 UTF-8 `meta.toml` 支持 title、author、summary 字符串和 tags 字符串数组，参考 [示例生成器](examples/create_demo.py)。缺失或解析失败时使用目录名作为书名。

## 自动更新

服务启动时扫描一次。运行期间即使没有浏览器连接，服务也会按固定层级检查目录与文件名、文件标识、大小和高精度时间，无需文件系统通知。连续两次看到同一批变更才重新读取作品。建立新索引前会再次检查，确认未变化后用 SQLite 事务整体替换。没有变更时不重复解码正文或重写索引。手动和自动扫描互斥。

已登录且可见的书架每 5 秒检查一次 `GET /api/version`，版本变化才重新获取作品。回到书架或前台立即检查。默认情况下，一批文件稳定后通常约 10–25 秒可见，另加磁盘扫描与网络时间。阅读中保留当前目录，返回书架后再获取更新。想立即更新可点书架「··· → 重新扫描本地目录」。

- 推荐先在书库外准备好整部作品再一次移入，或先用点号开头的临时目录。复制中停顿超过检查间隔可能提前收录部分内容，后续变化仍会触发更新。
- 读取失败会保留旧索引并重试。若原本有书但整个书库变空，自动扫描会保留旧索引，避免挂载异常导致书架被清空。若确实要清空，请确认目录后手动扫描。索引不含正文与图片副本，原文件不可用时无法阅读。
- 对只读挂载，请让服务能读取目录和文件，另行提供可写的持久数据目录。若底层存储完全保留同名文件的所有检查属性，可能需要手动重扫。

进度按作品目录、文件、章节标题及同名序号匹配，漫画按话目录和页文件匹配。插入新章节不会改变已有章节的标识。重命名相关目录、文件或标题可能导致旧进度失配。已读按打开过该章或该话计算。书架未读点只统计当前仍存在的条目。

书架和详情的「续读」会等待本地进度保存，然后重新获取该作品在服务器上的最新形态和位置。即使旧页面仍显示先前的位置，点击续读也会打开其他浏览器最近保存的进度。切换小说与漫画时会取回目标形态的最新位置。同步失败会停留在原页面，可稍后重试。主动选择旧章、往回翻页仍会更新进度。

已提交的进度以 SQLite 为准。每次实际操作分配递增序号，两种形态分别保存，迟到的旧请求不能改回较早的位置。读者主动翻回旧章会产生新序号。仅关闭未改变位置的标签页不会提交进度。浏览器在收到确认前临时保存标识和位置，不包含文件名、正文、密码或登录凭据。同一浏览器来源、会话和书库重新打开时先补交，再读取数据库。退出或会话失效后，旧记录无法在新会话中补交。

## 构建与验证

使用支持 Rust 2024 和 let chains 的工具链、本机 C 编译器。浏览器测试使用 Python 3、requests、Playwright 和已安装的 Google Chrome。依赖安装仅在构建或测试环境需要。

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --release --locked
python3 -m venv .venv
.venv/bin/python -m pip install requests playwright Pillow
.venv/bin/python -m playwright install webkit
SHOTS=1 .venv/bin/python tests/e2e.py
.venv/bin/python tests/regression.py
.venv/bin/python tests/autoscan.py
.venv/bin/python tests/continuous.py
.venv/bin/python tests/slow_read.py
.venv/bin/python tests/layout.py
.venv/bin/python tests/icons.py
.venv/bin/python tests/page_numbers.py
.venv/bin/python tests/image_cache.py
.venv/bin/python tests/prefetch.py
```

测试以临时合成书库、随机口令和环回随机端口启动发布版，结束后停止进程。覆盖匿名 API、缓存、错误密码、过期与退出、记住及重启、路径与链接、只读文件摘要和修改时间、编码、自然排序、重扫和进度、恶意文本、空库及单形态。Chrome 依次检查 320×568、390×844、1280×850 的交互、加载与控件尺寸。另用 WebKit 与 Chrome 分别登录，验证跨浏览器的书架与详情续读、形态切换、主动回翻、延迟响应和会话失效。自动扫描、连续阅读和尺寸脚本分别验证挂载恢复、请求顺序、触屏滚动、跨章跨话和横竖屏布局。双击启动脚本回归需要 zsh。设置 SHOTS=1 可在 target 下生成截图。

接口使用从 0 开始的章节、话、页下标。登录后 GET /api/works 返回书架与索引，GET /api/works/{id} 返回单作。其下 /novel/{chapter} 为 UTF-8 纯文本，/manga/{episode}/{page} 和 /cover 为图片流。PUT /api/progress 接收 id、mode、index、page、ratio、key、page_key、seq、scope。小说的 page_key 使用章节 key，漫画使用话条目的 pages[page]。scope 与序号基准来自 GET /api/me，该接口也返回服务器时间 now 和到期时间 expiry（Unix 秒）。兼容旧版仅传 file 替代 page_key、seq、scope 的客户端，旧版请求按到达顺序处理。登录、退出、重扫分别用 POST /api/login、/api/logout、/api/rescan，GET /api/me 可检查当前会话。

### 已知边界

浏览器自动化覆盖 Chrome 和 Playwright WebKit 的不同视口，未覆盖实体手机、Safari、Windows 或超大书库。代码使用 Unix 文件权限接口。启动和重扫会读取整本 TXT，请求章节时也会重新解码该文件。书架一次载入完整索引。请使用可信本机目录，避免服务运行中并发替换路径或链接。后台恢复通过浏览器可见性事件模拟，未覆盖 Mac 实际休眠。跨浏览器的同一时刻写入取决于各自时钟和序号，浏览器禁用本地存储或强制清除站点数据可能导致未提交进度丢失。
