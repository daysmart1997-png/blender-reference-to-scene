# 参考图到 Blender 模块化场景

`blender-reference-to-scene` 用于从环境原画搭建可编辑场景。先用灰盒定机位和轮廓，按资产拆出设计图、建模与回读，再到约定的 Blender 或游戏引擎机位验看。它也适用于接手已有镜头，处理局部返修、镜头续长和彩色／白模对切。

[浏览案例](cases/README.md) · [阅读技能](skills/blender-reference-to-scene/SKILL.md) · [下载 v1.0.0 安装包](https://github.com/daysmart1997-png/blender-reference-to-scene/releases/tag/v1.0.0) · [查看本版实测](VERIFICATION.md)

[![八个制作项目和一个既有回归案例](cases/overview.jpg)](cases/README.md)

## 安装

从仓库根目录执行以下命令，或将发布包中的 `blender-reference-to-scene` 文件夹解压到同一技能目录。之后打开新的 Codex 对话，使用 `$blender-reference-to-scene` 并附上参考图。

```sh
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
cp -R skills/blender-reference-to-scene "${CODEX_HOME:-$HOME/.codex}/skills/"
```

例如，可以要求「按这张大地图和三张场景原画做一份共用的 Blender 场景。先看灰盒机位，再检查从桥头经过门洞到楼梯的路线，最后给我各机位的静帧」。

## 本版改动

- **多机位场景和路网。** 用共用节点串起主路、支路与回环，按真实求值几何抽查支撑、落差、净高以及转弯内侧。报告绑定场景版本、帧号与路线输入。[路网格式和命令](skills/blender-reference-to-scene/references/connected-scenes.md)
- **逐件设计与模型回读。** 为两阶段分别登记三视图，兼容旧项目的视图字段。严格模式会检出缺面和路径混用，并验证 PNG 压缩数据及像素行。[逐件制作与检查](skills/blender-reference-to-scene/references/asset-production.md)
- **窄区域闪烁。** 在原分辨率上指定一个像素框，分别测源 PNG 和编码成片的每对相邻帧，记录最大跳变实际发生在哪两帧。[局部时域检查](skills/blender-reference-to-scene/references/render-and-deliver.md#原分辨率局部检查)
- **按问题找案例。** 八个项目与一个既有基准收录了实际成图、测量范围和返修结果。安装包也带一份离线索引。[技能内案例索引](skills/blender-reference-to-scene/references/case-index.md)

本次复测使用 macOS、Blender 5.3.0、Python 及 FFmpeg/ffprobe。路线脚本在 Blender 的 Python 中运行；解码、配对和清单工具从命令行运行。源图、Blender 大工程和引擎项目保存在各自的制作归档中。
