# 复现与验收

本项目用 Python 标准库的 unittest。执行测试不要求模型、密钥或网络连接。测试用视频在临时目录生成，系统要能运行 FFmpeg 6 或更新版本，并提供 libx264、AAC、lavfi 及 PNG 编解码支持。下方命令在已按[安装说明](../README.zh-CN.md)准备好的源码目录中运行。

## 从两条已知差异的剪辑开始

维护者也可以在 GitHub 的 Actions 中手动运行 `Public test suite`。Ubuntu 和 macOS 都使用 Python 3.10 和 3.12，另从源码目录外检查已安装的命令、技能和示例。默认使用 Apple 芯片的 macOS 运行器，排队受限时可勾选 Intel 再试。云端只使用仓库中的自造材料，四项自备片源测试留在本机。

Ubuntu 通过 apt 安装 FFmpeg，Apple 芯片的 Mac 使用 Homebrew。Intel Mac 的测试任务从固定版本的 [imageio-ffmpeg](https://pypi.org/project/imageio-ffmpeg/0.8.2/) 包校验并提取 FFmpeg 可执行文件。这个操作只在临时测试机执行，程序本身不依赖 imageio-ffmpeg。

```sh
python -m vqa demo --out demo-test
python -m unittest discover -s tests -v
```

打开 `demo-test/brief.txt` 和 `demo-test/comparison/report.md`。第一条示例片在 2 秒处有一帧白闪，编号 48。第二条片同一位置恢复。示例只有画面，首轮结果仍应要求复核。打开 `demo-test/report.html`，关掉网络也能看图，窄窗口应能顺序读完报告。

自动测试包括解码后的时间戳、丢帧与重复、片尾静音、终混对齐、跨版本差异、预算、局部跳变、观看范围和证据导出。用错剪辑、裁错位置、拿相邻帧替代白闪当帧、替换证据文件、缺少试听记录，都有对应反例。只靠体检结果不能得到 `ready`。

## 看图名额与记录

要检查用量记录，可以拿无声示例运行以下命令。

```sh
vqa review demo-test/before.mp4 --mode quick --max-images 3 --out budget-test
vqa queue budget-test --limit 1 --out first-batch
vqa focus demo-test/before.mp4 --work budget-test
vqa queue budget-test
```

第一批只有一张图片，手动查看前不要填写观看记录。最后一条命令此时仍显示初审已看零张，下一批最多三张。主动登记已看的图片后，剩余名额应随之减少。

## 可选的九条对照视频

没有本地 `cases/out/answers.json` 时，`test_cases.py` 的四项测试会显示跳过。仓库不分发底片。准备一段有声音、没有停顿和切镜的连续运动镜头，按[病例说明](../cases/README.md)检查条件，再运行以下命令。

```sh
python cases/make_cases.py --src clean.mp4 --start 0 --dur 10 --out cases/out
python cases/check_cases.py cases/out
python -m unittest discover -s tests -p test_cases.py -v
```

第一步在空目录生成对照组和八项单独改动。第二步独立检查改动是否真的编码进成片，第三步再用工具逐条核对。若底片自带黑场或声音太轻，先换一段素材并使用新目录。不要把已有成片和测试输出提交进仓库。

## 验安装包

```sh
python -m pip wheel --no-deps . --wheel-dir dist
```

在另一个独立环境中安装生成的 wheel。切到源码目录之外，运行 `vqa --version`、`vqa demo --out demo` 和 `vqa skill --out video-review`。确认报告有样式、证据图能打开，技能目录包含说明、复核格式和十份问题单。用 `vqa report demo --require-ready` 复查首轮记录时，应保存报告并退出 3。命令失败退出 1，参数错误通常退出 2。

## 如何判断对真实创作有没有帮助

固定同一份片源、模型、素材权限和时间预算。让两位审片者独立检查，一位沿用原方法，另一位使用工具。记录每次实际打开的图、听过的选段和时间开销。另一人依据原帧、原声和创作意图核实命中的问题、漏掉的问题、误报及修改是否有效。

用看过答案的样片改进取帧方法后，这批材料只用于回归检查。评估泛化效果应使用新片。抽查的帧数、看过的局部数量和真实问题的检出率是三个不同的量。
