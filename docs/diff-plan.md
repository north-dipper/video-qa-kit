# 找复查位置，对照两版

和[基础体检与取帧](probe-frames.md)使用同一套 Python 和 FFmpeg 环境。所有命令只读本地素材。输出使用新文件或新的空目录。

日常审片的用量档位和补图流程见[审片指南](review.md)。这里的独立 `plan` 保持按原片帧号分配的用法，不会自动发图。对照两版时可给 `diff` 加 `--mode quick` 等档位，程序仍检查完整时间线。先按生成的 `queue.json` 看需要判断的旧问题和意外改动，`deferred` 提示还有多少不同图片没有列入。该清单只做排序，不会清除旧问题或代替完整对照。

## 先看整片，再追动作

```sh
python -m vqa plan cut.mp4 --budget 144 --out out/plan.json
python -m vqa frames cut.mp4 --plan out/plan.json --part overview --sheet 4 --no-stills --out out/first
python -m vqa frames cut.mp4 --plan out/plan.json --part detail --sheet 4 --no-stills --out out/second
```

`overview` 和 `detail` 互不重叠。概览落在检测出的闪白或黑场时，优先取邻近正常帧，同样近时取后面一帧。半秒内和本取样区都找不到替代帧就保留原帧。异常仍在体检和细查里。省略 `--part` 会取整份计划。`--no-stills` 只保留拼图和索引，去掉它可保留单帧。计划里的 `sha256` 绑定成片，换版后须重做计划。预算按原片唯一帧号计算，包含第一遍浏览，超过总帧数时只取已有画面。自行追加的放大、视频片段和重复查看需另记成本。

`frames` 按原片显示顺序列出帧号、播放秒数、入选原因。`overview` 是其中的概览帧号，`frames_arg` 可交给仅支持 `--frames` 的调用者。通常每秒一帧打底，最多占预算的一半（奇数向上取整）。长片预算不足时先均匀覆盖全程。

纯视觉审片时，两遍都给 `plan` 加 `--visual-only`。这样不会提取声音候选，单独的 `probe` 仍可检查声音。音画一起审时沿用默认行为。

第一遍看完，把疑点存成 `{"suspects":[{"id":"s1","frames":[24,48],"search":[24,48]}]}`。可在顶层补 `sha256` 绑定原片。旧版裸数组仍可读。每个编号唯一，帧号均须来自本次概览。对消失或遮挡，可选的 `search` 给出已引用的两个端点，按先中点再两侧四分点的顺序在其间抽查。跨切镜的端点先分开判断。区间抽查不能证明中途一直没变化。

```sh
python -m vqa plan cut.mp4 --visual-only --budget 144 --timeline actions.json --suspects suspects-1.json --out out/plan2.json
python -m vqa frames cut.mp4 --plan out/plan2.json --part detail --sheet 4 --no-stills --out out/detail
```

第二遍沿用同一预算。传入疑点时，每轮按清单顺序给每条疑点的一个引用帧补左右邻帧，片头片尾只补存在的一侧。相同帧号只占一个名额。`followups` 按疑点列出 `anchors`、`neighbors`、`probes` 和未排到的 `missing`。发给盲审者的图片索引不要带计划理由。

默认的 `balanced` 模式只给明确写了 `search` 的区间补帧。仅有多个 `frames` 不表示它们之间发生了变化。排完概览和直接邻帧后，按下列顺序使用剩余名额，预算用完就停。

1. 端点帧号相差不超过 5 的区间先逐帧补全。
2. 所有较长区间合计先用至多一半的剩余名额，向下取整。接着轮到动作事件、体检异常和切镜。这样能保留检查首轮没注意到的地方的机会。
3. 这些候选用不完的名额再还给长区间，接着上次的顺序分配。还有余量才分散抽查全片。

同一档的区间按清单顺序轮流，每个不同区间每轮最多加一个新帧。两个端点都相同的区间共用一次机会。先取中点、四分点，接着每次取当前最长空段的中间一帧，等长先选靠前的空段。取过的帧在所有重叠区间都算数。

带 `search` 的疑点还会给出 `unplanned_ranges`（未排入计划的连续帧段，含两端）和 `longest_unplanned`（最长空段的帧数）。`missing` 仅核对邻帧和原定抽查点，即使为空，区间内仍可能有漏帧。这些数描述计划覆盖，不代表审片者已看过，也不能证明区间内异常已经确认。核对实际拿到和看过的帧，把仍缺证据的疑点和范围写入报告的 `unchecked`。`legacy` 保留原来的区间抽查，不做补密。

新计划记录 `allocation`，两种分配方式共用同一概览。

- 默认 `--allocation balanced` 在切换、接触、开始、结束、体检异常、切镜之间轮流取帧。每轮每个还有候选的类别取一个中心。各类内部按时间排序，先取中间，再依次取左右各段的中间。同轮先取中心帧，再补前后各一帧。重合帧只占一个名额。预算很小时可能取不全邻帧，类别用完会让出名额。
- `--allocation legacy` 复现旧版，先选切换和接触，其次是体检异常、切镜，最后才是动作起止。没有 `allocation` 字段的旧计划仍能直接交给 `frames` 读取，无需重排。

两种方式都不读答案。没有时间表时，只能从体检、切镜和分散抽查获得线索，不能自动定位未标出的出入画事件。

如果制作时已有时间表，或审片者看完概览后列出了动作，把它存为 JSON 数组。以下示例记录球落地后反弹。

```json
[{"name":"球落地","start":1.0,"end":2.5,"events":[
  {"t":1.5,"kind":"contact","note":"触地"},
  {"t":1.6,"kind":"switch","note":"向上反弹"}
]}]
```

```sh
python -m vqa plan cut.mp4 --timeline actions.json --budget 144 --out out/actions-plan.json
python -m vqa frames cut.mp4 --plan out/actions-plan.json --part detail --sheet 4 --no-stills --out out/actions
```

时间单位是秒。事件支持 `switch`、`contact`、`start`、`end`。同一文件、同一预算的概览固定，第二次只看细节即可。若动作晚到、早到或根本没做，须按成片调整检查范围。计划里有某帧只说明它被选中。

## 另一版改了哪里

```sh
python -m vqa probe old.mp4 --out out/before
python -m vqa diff old.mp4 new.mp4 --issues out/before/findings.json --out out/compare
```

也可以不带 `--issues`，或提供自己的问题数组：

```json
[
  {"id":"cup","frames":[40,41],"reason":"手指是否穿进杯沿"},
  {"id":"line","segment":[3.0,3.5],"reason":"字幕缺字"},
  {"type":"flash_frame","frame":86,"reason":"闪白"}
]
```

帧号从 0 开始，`segment` 为含起点、不含终点的秒区间。单个时间点可以写成 `"time":1.4`。只给离散帧时，间隔不算已标记。给了区间时以区间为准。对照图左旧右新。单条问题最多点名 6 帧逐张出图，更长的范围取起点、差异峰值和末帧。图片文字说明包含两侧实际帧号、时间、平均亮度和局部差值。

省略类型时按 `visual` 处理。指定了类型就会校验拼写，例如黑场是 `black_frames`。完整列表见 `vqa diff --help`。先听 `brief.txt`，再按 `report.md` 或 `diff.json` 找证据。

- `new_findings` 是新版在对应区间新触发的检测，带 `new:1` 这样的编号。单纯画面有变化不算新故障。

- `findings` 是原问题的复核。能重新触发的程序检测才有机会给出 `fixed` 或 `present`。时段缺失、证据不足、需要理解动作或核对工程时为 `unconfirmed`。即使显示已修复，也只代表原位置的这项检测通过。
- `changes` 按共同播放时间就近配帧。两版缩至 320 × 180，比每个 8 × 8 区域的 RGB 平均绝对差，边缘按实际像素数算。最大块达到 8/255 时提示，间隔不超过 125 毫秒的变化可合并，遇到切镜再分开。每项 `outside_issues` 列出旧问题单以外达阈值的区间。改动和缺陷须分开判断。
- `audio` 先检查两版成片的声音整体早晚，再按 100 毫秒的窗口比较对齐后重叠的部分。只在 `unchanged` 时确认两边解码到 48 kHz、16 位后的采样与长度一致。
- 某些解码器会把 MP4 的最后一个 AAC 包补齐到 1024 个采样。工具通过 FFmpeg 的 `framecrc` 读取音频包的时间信息，确认末包较短、时钟与采样率一致且与前包连续时，按末包终点截去填充。体检、版本对照和试听片段沿用同一终点。若精简版 FFmpeg 没有该输出格式或时间信息不足，则保留解码结果，片尾差异需核实。
- 两版帧率不同仍按秒对照，较长一版的多余开头和尾段单列。中间插入、删段或变速不会自动重排匹配，建议先把对应镜头截出来。两版完全重生成时宜按剧本逐个评估候选。

## 三版接力

假设首审、两次对照总共最多 20 张图，可先给首审 10 张，每轮对照 5 张。三次工作目录独立计数，余量由审片人分配。直接传前一轮工作目录，程序会读取其中的 `review.json`。补登记后即使还没再次导出报告，最新判断也会生效。

```sh
vqa diff v1.mp4 v2.mp4 --issues out --max-images 5 --out d12
vqa queue d12 --limit 2
```

核对相应图片后，用实际编号、文件名和理由替换下面的例子。每次登记后可用 queue 看剩余名额。未看的图片不计入已看。声音对照把一对 WAV 都列在 `--heard` 和 `--evidence` 中。

```sh
vqa record d12 --source human --issue issue:1 --verdict fixed --reason "修订版末字已完整" --seen pair-00000024-00000024.png --evidence pair-00000024-00000024.png
vqa report d12
vqa diff v2.mp4 v3.mp4 --issues d12 --max-images 5 --out d23
```

旧问题用 `issue:1` 等编号，已修复用 fixed，仍有问题用 present，需要再查用 unconfirmed，有反证才用 dismissed。新增候选只可用后三项。每条判断应覆盖该条全部对照点。证据不足时保留待核。机器初判保留在 `automatic`，审片人结论进入最终简报。对照不批准整片交付。

例如连续黑场占第 43 至 48 帧，六张图超过剩余名额，可以连前后帧一起取出。

```sh
vqa frames v2.mp4 --frames 42-49 --sheet 4 --no-stills --out d12/extra/check
vqa queue d12 --limit 1
vqa record d12 --source human --seen extra/check/sheet-001.png --issue issue:1 --verdict fixed --reason "v2.mp4 六帧均有正常画面" --evidence extra/check/sheet-001.png
vqa report d12
```

看过再登记。每张拼图计一张。程序已能判断的画面问题和新增候选可用修订版整幅帧举证。程序无法判定的内容问题，要分别从两版取图放入不同子目录，或直接看原对照图。保留补图的 index.json 和原文件。程序核对片源摘要、图片摘要、帧号和时间。手工截图或裁切图不能代替整幅画面对照。

默认按 final、final-2 等目录另存报告。重放特定一次导出才传对应的 `issues.json`。清单绑定第二版的文件摘要，只向下传待处理项。`diff.json` 保留历史证据，不能当下一版清单。剪短后没有对应时间的条目列在 `unmapped`，须先在新版重新定位。画面帧率改变时按时间保留连续区间，不照搬帧号。

## 区分轻声改动、整体偏移和重新压缩

如果另有两版从同一个起点导出的无损终混，可以一起交给工具：

```sh
python -m vqa diff old.mp4 new.mp4 --mixes old.wav new.wav --out out/with-mixes
```

报告会同时保留两条结果。先看 `mixes` 确认制作阶段的声音有没有改，再看 `audio` 检查封装进视频后有没有移位或产生其他差异。

- 终混接受线性 PCM WAV、FLAC 或 ALAC，两条的采样率和声道布局须一致。按原采样率从头逐点比较，保留 24 位精度。任一声道不同就计一个采样位置，邻近差异合并供试听。`sample_range` 从 0 开始，含起点、不含终点，`changed_samples` 只数实际不同的位置。长度变化单列。不会自动猜测视频旁边哪个文件是终混。
- 成片音轨用 5 秒窗口在前后 500 毫秒内找整体偏移。过半窗口能可靠匹配，且匹配结果相差不超过一个采样点时才校正。`offset_ms` 为正表示新版更晚，为负表示更早，空值表示无法可靠估计。校正仅用于比较，不修改视频。`segment` 和 `new_segment` 分别落在旧版与新版时间线上。
- `audio.changes` 保存明显差异。至少一个 100 毫秒窗口的差值均方根须达到 −40 dBFS，且相对差值达到本次门槛或两版电平相差至少 1 dB。相邻的较弱尾音可并入同一段。`audio.candidates` 单列持续至少 0.5 秒的微小差异，每个窗口须达到 −50 dBFS，且比该窗较响一版低不超过 30 dB。候选为低置信度、无法确认。只有候选时状态为 `review`，整体偏移时另报 `shifted` 或同时列出明显改动。`below_threshold` 表示解码采样有差异但未达提示阈值。
- `audio.limits` 记录这对成片实际使用的门槛。通常试听和明显差异的相对门槛分别为 −30 和 −16 dB。分散在许多频率上的差异占有声窗口至少两成、且在全片多处出现时，`high_residual` 为真。此时明显差异的相对门槛提高到 −6 dB，仍保留电平相差至少 1 dB 的判断。
- 若相邻窗口的差值电平和相对差值同时跃变至少 15 dB，且较弱一边未达到明显差异门槛，就从这里分段。这样一秒静音不会因紧邻的微弱压缩残差而拖长好几秒。较弱片段仍按原条件进入试听候选。只改变一个指标、逐渐衰减或两侧均为明显差异时，保留原来的连续区间。
- 残差偏高时，每个窗口参考前后各 5 秒，跳过最近 1 秒，避免一处改动把自己的门槛抬高。取邻近残差相对电平的第 75 百分位再加 6 dB，限制在 −30 到 −6 dB 之间。可用邻窗少于 5 个时，参考全片的分散残差。`review_relative_db_range` 给出最宽松和最严格的试听门槛，`review_relative_db` 保留单个数值，代表最严格处。
- 即使低于局部门槛，电平相差至少 1 dB 或差异集中在少数频率的片段仍可按 −30 dB 进入试听列表。靠频率线索保留的片段标记为 `tonal: true`。同一频率持续占主导时，配乐短暂盖住部分音调也能保留连续的试听区间。
- 另有一种短促差异可进入 `audio.candidates`，无需持续 0.5 秒。仅当 `high_residual` 为真，且附近至少有 5 个可参考的窗口时，检查完整的 100 毫秒窗口。差值须达到 −40 dBFS，且相对差值比附近中位数高至少 15 dB（`limits.transient_min_rise_db`）。邻窗范围同上，忽略静音、明显改动和集中音调，相对差值低于 −36 dB 的邻窗按 −36 dB 计。相邻命中合并，`transient_rise_db` 是其中最大的突出量。已列为明显差异或持续候选的片段不重复提示。转码本身也可能产生短促差异，需对照试听。
- 门槛针对两版解码后的差值，不能直接当作新增声音的音量或检出保证。轻而短的声音、铺在背景里的细碎声响都可能漏掉。重压缩或相位变化也会留下差异。需要确认制作阶段有没有动过声音时，优先用 `--mixes` 对照无损终混。
- 每段差异都给两条原速 WAV 试听，最多各 6 秒。试听统一导出为 48 kHz、16 位，极小的无损差异以原始采样计数为准。
