# 复现与验收

本项目用 Python 标准库的 unittest。执行测试不要求模型、密钥或网络连接。测试用视频在临时目录生成，系统要能运行 FFmpeg 6 或更新版本，并提供 libx264、AAC、ALAC、FLAC、lavfi 及 PNG 编解码支持。下方命令在已按[安装说明](../README.zh-CN.md)准备好的源码目录中运行。

## 从两条已知差异的剪辑开始

维护者也可以在 GitHub 的 Actions 中手动运行 `Public test suite`。Ubuntu、Windows 和 macOS 都使用 Python 3.10 和 3.12，另从源码目录外检查已安装的命令、技能和示例。默认使用 Apple 芯片的 macOS 运行器，排队受限时可勾选 Intel 再试。云端只使用仓库中的自造材料，六项独立病例测试留在本机。

Ubuntu 通过 apt 安装 FFmpeg，Apple 芯片的 Mac 使用 Homebrew。Windows 和 Intel Mac 的测试任务从固定版本的 [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/0.8.2/) 包校验并提取 FFmpeg 可执行文件。这个操作只在临时测试机执行，程序本身不依赖 imageio-ffmpeg。

```sh
vqa demo --out demo-test
python -m unittest discover -s tests -v
```

打开 `demo-test/brief.txt` 和 `demo-test/comparison/report.md`。第一条示例片在 2 秒处有一帧白闪，编号 48。第二条片同一位置恢复。示例在 2.6 到 3.4 秒另有一处短静音，修订版恢复海浪声。首轮结果仍应要求复核。打开 `demo-test/report.html`，关掉网络也能看图，窄窗口应能顺序读完报告。

自动测试包括解码后的时间戳、丢帧与重复、片尾静音、终混对齐、跨版本差异、概览选帧、自动接续、观看范围和证据导出。用错剪辑、裁错位置、拿相邻帧替代白闪当帧、替换证据文件、缺少试听记录，都有对应反例。只靠体检结果不能得到 `ready`。

## 核对观看记录

```sh
vqa review demo-test/before.mp4
vqa diff demo-test/before.mp4 demo-test/after.mp4
```

第一条会列出六张拼图。此时观看和试听记录都应为零。只看过第一张拼图时，用 `vqa record demo-test/before.mp4.vqa --source human --seen 1`，再运行 `vqa report demo-test/before.mp4.vqa`。简报应先告知 96 帧中看了 16 帧。第二条命令会接上旧片旁的问题单。对照结果不允许批准整片。

## 可选的九条对照视频

没有本地 `cases/out/answers.json` 时，`test_cases.py` 的六项测试会显示跳过。用内置底片或按[病例说明](../cases/README.md)换自己的素材。

```sh
python cases/make_cases.py
python cases/check_cases.py cases/out
python -m unittest discover -s tests -p test_cases.py -v
```

第一步在空目录生成对照组和八项单独改动。第二步独立检查改动是否真的编码进成片，第三步再用工具逐条核对。若底片自带黑场或声音太轻，先换一段素材并使用新目录。不要把已有成片和测试输出提交进仓库。

## 验安装包

```sh
python -m pip wheel --no-deps . --wheel-dir dist
```

在另一个独立环境中安装生成的 wheel。切到源码目录之外，运行 `vqa --version`、`vqa demo --out demo` 和 `vqa skill --out video-review`。确认报告有样式、证据图能打开，技能目录只含一份 SKILL.md。用 `vqa report demo --require-ready` 复查首轮记录时，应保存报告并退出 3。命令失败退出 1，参数错误通常退出 2。

## 如何判断对真实创作有没有帮助

固定同一份片源、模型、素材权限和时间预算。让两位审片者独立检查，一位沿用原方法，另一位使用工具。记录每次实际打开的图、听过的选段和时间开销。另一人依据原帧、原声和创作意图核实命中的问题、漏掉的问题、误报及修改是否有效。

用看过答案的样片改进取帧方法后，这批材料只用于回归检查。评估泛化效果应使用新片。抽查的帧数、看过的局部数量和真实问题的检出率是三个不同的量。
