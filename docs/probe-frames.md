# 先查整片，再放大一段

在已装 NumPy 的 Python 3.10+ 环境里，从仓库根目录运行下列命令。需要 FFmpeg 6+，导出 MP4 时还需要 libx264。如果 FFmpeg 不在 PATH 中，给命令加 `--ffmpeg /完整路径/ffmpeg` 或设置 `FFMPEG`。用 `python -m pip install .` 安装后可以把 `python -m vqa` 换成 `vqa`。

每次给 `--out` 一个新的或空的目录。结果写在本地，命令结束时显示体积。无需 API 密钥。

## 体检

```sh
python -m vqa probe cut.mp4 --out out/check
python -m vqa probe cut.mp4 --reference mix.wav --out out/sync
```

读 `report.md`，或交给程序读 `findings.json`。先看 `checked` 和 `unchecked`。成功完成检测返回 0，即使有待复核项也返回 0。解码或导出失败返回非零。输出目录内的图片和试听路径都是相对路径。

- 检查首条非封面视频流和首条音轨。响度单位 LUFS，真峰值单位 dBTP。削顶候选来自解码后接近满幅的密集采样，静音候选至少持续 0.4 秒。声音证据最多保留 6 秒，`audio_start_s` 是它在原片中的起点。
- `--reference` 需要从相同起点开始的参考音轨。每 5 秒测一次，搜索前后 500 毫秒。正值代表成片声音较晚，整体偏移超过 5 毫秒才列为异常。无声、相关性太低、结果不稳定时不会宣称对齐。对白口型、脚步声与动作是否匹配仍需另审。
- `dropped_frame` 标的是近似恒定帧率视频中缺失的时间格。此时 `frame_kind` 为 `missing_slot`，请按 `neighbors` 取缺口前后的真实帧。变帧率和刻意延长停留都可能产生长间隔。
- 用 160 × 90 灰度图初筛，近似重复达到 1 秒记为定格。黑场、短促闪白、重复和定格都可能是创作意图。大幅画面变化在 `cuts` 单独列出。不要根据程序发现直接删改镜头。

## 取帧

拼图默认在每格下方标明原片帧号、分钟、秒和毫秒，标记不遮挡画面。时间来自实际显示时间戳。需要旧版无标记拼图时加 `--plain-sheet`。单张 PNG 不加标记。

```sh
python -m vqa frames cut.mp4 --fps 1 --sheet 4 --no-stills --out out/overview
python -m vqa frames cut.mp4 --frames 72,81-85 --crop 32,50,160,96 --scale 2 --sheet 3 --out out/detail
python -m vqa frames cut.mp4 --from 2 --to 3 --every 2 --clip --slow 4 --stack revised.mp4 --audio --out out/compare
```

- 时间是秒，含起点、不含终点。帧号按原片解码显示顺序从 0 开始。`--frames` 是绝对帧号，数字范围含两端。用 `--every K` 从窗口内第一帧起每隔 K 帧取一张，或用 `--fps N` 按时间抽样，空时间格不补帧。三种选法互斥，默认取全部。
- `--crop` 是原片左上角起算的 x、y、宽、高，先裁再缩放。`index.json` 的 `frames` 保存实际时间、帧号和裁切框，`sheets` 逐页列出从左到右、从上到下的帧号。每页最多 6 行。可用 `--no-stills` 只留拼图、视频或原声，避免保存大量单帧。
- `--clip` 始终导出整个时间窗口的无声画面，抽样只影响截图。`--slow 4` 通过重复画面慢放，不补间。`--stack` 上方是主片，下方是第二条片，两者须在这段的尺寸、帧号与播放时间上对齐。两版同名时，用 `sha256` 和 `clip.bottom_sha256` 确认版本。`--audio` 单独导出主片原速的 48 kHz WAV。
- 一处线索对应一个 `findings` 条目。程序给出 `type`、`segment`、`frames`、`reason`、`evidence`、`source`、`confidence`、`status`。体检结果为 `program` 和 `pending`。置信度是规则给出的分级，不是概率。

## 复核命令

```sh
python -m unittest discover -s tests -v
```

自带测试会生成短样。按 [病例说明](../cases/README.md) 准备好九条额外样片后，同一条命令还会逐一对照答案文件检查发现类别、帧号、区间及音频偏移。
