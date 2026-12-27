# 审片人记录

用 `vqa record` 登记后直接沿用 `review.json`。手写且还没有记录时才复制 `review.template.json`，不要覆盖进度。保留原片的 `sha256`，填写 `source` 和你实际做的检查。下面是填写示意，不能照抄其中的结论、路径和编号。

```json
{
  "sha256": "保留模板原值",
  "source": "ai:填写实际模型名",
  "seen": ["first/sheet-001.png", "second/context-001-001.png", "extra/title/sheet-001.png"],
  "heard": [],
  "checked": ["visual_semantics"],
  "unchecked": ["audio_visual_events", "片尾小字分辨率不足"],
  "scope_notes": ["按镜头抽查，手部另外看了原尺寸局部。"],
  "approve": false,
  "findings": [
    {
      "type": "text_cut",
      "subject": "右下角字幕",
      "reason": "第 99 到 101 帧字幕最后一个字被右边缘切掉一半。",
      "segment": [4.125, 4.25],
      "frames": [99, 100, 101],
      "status": "present",
      "action": "fix",
      "confidence": "high",
      "addresses": ["suspect:s1"],
      "evidence": ["extra/title/sheet-001.png"]
    }
  ],
  "dismissed": []
}
```

## 什么算看过

先运行 `vqa queue out`，只打开 `next` 中排到的图。把已经看的相对路径写回 `seen`，再按需取下一批。每位审片人按不同图片路径计数。只列出、复制或导出不算看过，人工超出名额也要照实记录。转交多张拼图前可用 `vqa queue out --limit 3 --out batch` 只导出一小批。

- `source` 用 `ai:模型名`、`human` 或 `engineering`。模型整理的测量结果也要标明测量依据。把你自己的判断写在这里，程序已经测过的项目不用再抄。
- `seen` 只填实际打开的图片、视频片段。`heard` 填实际听过的 WAV，确实听过整条原声音轨可填 `"source"`。画面内容看过才在 `checked` 填 `visual_semantics`。看过画面且听过声音、核对过事件才填 `audio_visual_events`。若只查了一部分，把遗漏的具体范围另写进 `unchecked`。
- 文件路径相对工作目录，不带开头的 `out/`。只接受程序登记的媒体。体检证据见 `report.json` 的 `detector.candidates`。拼图、细节和局部放大分别查 `first/`、`second/`、`extra/自定名字/` 下的 `index.json`。需要更多原片帧时，在允许范围内用 `frames` 补图。慢放视频可作上下文，精确帧号以静帧或拼图为准。
- 每条发现的 `evidence` 必须列在观看或试听记录里，所有引用帧都要在这条发现的证据里。声音问题可用 `frames: []` 和一段 WAV。只听到原片时，先导出对应音段并复听，再引为证据。

## 怎么收每条疑点

只查字幕和声音时使用 `review --mode speech`。用 `record --measured --probe probe:N --action fix --reason "具体测量及改法"` 绑定已有程序证据，首次加 `--source`。这条记录不增加看图和试听次数。不能拿来排除问题或批准整片。试图登记弱证据被拒绝时，保留待核或改用 `--action decide`，不要手改 JSON。几条同类偏移、同一条字幕的偏移和读速、同一时段互相印证的混音问题可以在同一个 `--probe` 后列出多个编号；原稿、字幕和听写的同一处分歧可合并为一项待定。几个不同的改动分别登记。

优先用命令记录。以下示例假设已经看过并登记了对应文件。帧号按空格分隔，默认从最早一帧到最后一帧结束，按原片时间戳计算。可用 `--segment 起秒 止秒` 指定实际区间。要记录与已有线索无关的新发现，去掉 `--target`。其他画面或声音类型可用 `visual` 或 `audio`，把具体内容写在 `--subject` 和 `--reason`。

```sh
vqa record out --target suspect:s1 spot:1 --type motion_jump --subject 杯子 --frames 24 25 --action decide --reason "杯子在两帧间移到另一只手" --evidence second/spot-001-001.png
vqa record out --type audio --subject 爆音 --segment 1.2 1.4 --action fix --reason "切点有短促爆音" --evidence extra/sound/audio.wav
vqa record out --target suspect:s2 --action dismiss --reason "杯子被前景遮挡，移开后仍在" --evidence second/context-002-001.png
vqa record out --probe probe:1 --action dismiss --reason "制作说明指定一帧快门闪光，前后动作连续。" --evidence second/event-001-001.png
```

看图或试听后默认状态为 present，证据有限时用 `--status unconfirmed --action decide`。可选 `--confidence low`、`medium` 或 `high`。单片测量用 `--measured --action decide` 已经表示待定，不填 confidence。不同同音字疑点逐条登记。对照目录使用 `--issue` 和 `--verdict`，可用 `--measured` 确认测量结果。具体步骤见 [SKILL.md](SKILL.md)。

程序候选用 `--probe`，手写疑点和局部变化用 `--target`。对照时不能试听，可用 `vqa record changes --source ai:MODEL --unchecked "没有试听条件，待核实静音是否有意。"`。这条记录只说明检查范围，不能代替试听或关闭问题。

- 去向由 `addresses` 或 `dismissed` 记录。程序候选用初始报告里的编号，如 `probe:1`。局部变化用 `spot:1` 这样的编号，证据要包含变化前、当时和后一帧。首轮疑点在原编号前加 `suspect:`，如 `suspect:s1`。若几条指向同一处问题，就在同一条发现的 `addresses` 中写对应编号。新发现可省略 `addresses`。每个编号只能处理一次。
- 确认且需要修改时用 `present` 和 `fix`。异常成立但要看创作意图时用 `present` 和 `decide`。证据不够用 `unconfirmed` 和 `decide`。证据完全拿不到时不要编造，保留未处理状态，把原因记在 `unchecked`。
- 确有反证，才写进 `dismissed`。示例为 `{"target":"probe:1","reason":"分镜写明白闪转场，前后帧和转场点都吻合。","evidence":["probe/frame-00000060.png"]}`。别忘了在 `seen` 里如实登记。声音候选应引用体检导出的对应音段。
- 白闪要引用闪白当帧，时间戳缺口要引用缺口前后两帧。核对局部时，裁切范围要覆盖目标。程序会拒绝完全错开的裁切框和时间段，仍须亲眼辨认画面里有没有拍到目标。
- `scope_notes` 写约定范围和方法，例如只核单声道版本。影响交付但还没查清的事写入 `unchecked`，会阻止通过。程序分别统计看过整幅和只看过局部的帧号，无须手算。
- `approve` 默认保持 `false`。只有你明确同意交付时才填 `true`。先完成 focus，逐一看完两轮计划的整幅帧，确认 `coverage.complete` 为 true，处理完候选和疑点、核对未查范围。有声片还要听过整段声音并复核音画。确实听过整轨且在其中核过一段声音时，`heard` 可只写 `["source"]`，证据仍能引用相应的体检 WAV。没有参考音轨时，仍须说明未测相对偏移。

运行 `vqa report out`，默认另存到 final、final-2 等新目录，按打印路径读本次报告。报告的 `decision` 为 `fix`、`review` 或 `ready`。全部处理完但尚未批准时，简报写“未发现需改项”，状态仍为 review。做片人已把交付决定交给你，且你核完同意交付时，直接用自己的审片身份运行 `vqa record out --approve` 和 `vqa report out --require-ready`，核对退出码与 ready 状态。没有授权则保留待批准。

## 专业档的独立复核

在 `focus` 后运行 `vqa peer out --out check`。只把 `check/images/` 里的无提示文件名图片给复核者，不给首轮结论或映射。收回观察后，主持人对照 `check/key.json` 的 `sha256` 和 `mapping` 写回原相对路径。在主记录顶层加上 `peer`，例如下面的对象。不要预填或虚构另一位的观察。

```json
{
  "peer": {
    "source": "human",
    "seen": ["second/spot-001-001.png"],
    "note": "右侧杯子在两帧之间消失，需要再查它是否被遮挡。",
    "agree": false
  }
}
```

这里的 `agree` 表示独立审片人同意交付。没有复核记录或意见不一致时，保持主记录的 `approve` 为 false。独立复核只计图片，不能补签初审的看图、试听或交付。复核带来的新疑点仍由初审补证并登记，超出剩余名额就写进 `unchecked`。两人都看过的图片会计两次。
