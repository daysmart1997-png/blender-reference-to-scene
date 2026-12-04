# 从资产清单到模型

## 资产清单

先在场景灰盒里核实跨遮挡的结构。[灰盒与接口检查](scene-and-motion.md)中的主视、侧视和接点可直接供建模工作单引用。清单要指明哪些可见片段属于同一个实体，哪些由其他原型承托。跨越多个景深层的连续主体登记为一个原型，再把可实例化的末端或装饰挂到它的实际接口。

在制作目录放一份 `manifest.json`。把同一种模块的所有摆放引用到一个 ID。同一材质上的色差可由实例变化表达。轮廓、连接方式或运动方式改变，才值得增加变体。说明小物件在定镜或可达路线中承担什么作用。对仍在比较的配景，保留可逆摆放，等构图明确后再投入精模。缺乏背面证据时，保留原图裁切并把补全依据写入工作单。

下面是一段可直接扩展的清单。路径相对清单目录。屏幕坐标以原图左上角为原点，x、y 归一化到 0–1。若同一资产有多处可见，选最清楚的局部作为设计依据，再登记实例的不同位置。

```json
{
  "reference": "reference/scene.png",
  "assets": [{
    "id": "B05",
    "name": "城门中央拱段",
    "expected_instances": 1,
    "source_bbox": [0.82, 0.55, 0.91, 0.76],
    "visible": ["一个贯通的门洞", "两侧与方塔相接"],
    "inferred": ["洞内砌石厚度", "背面的收口"],
    "scale_basis": "以通行净高作暂定标尺，待与门塔灰盒合装校准",
    "sockets": ["左端接塔", "右端接塔", "底面贴道路"],
    "material_family": "暗石砌体",
    "views": {"front": "assets/B05/design/front.png", "right": "assets/B05/design/right.png", "top": "assets/B05/design/top.png"},
    "brief": "assets/B05/build.md",
    "blend": "assets/B05/model.blend",
    "collection": "B05_GateSpan"
  }],
  "instances": [{"id": "B05-01", "asset": "B05", "anchor_uv": [0.865, 0.76], "anchor_kind": "门洞地面中心", "depth": "中景"}],
  "effects": ["谷底空气", "云影"],
  "excluded": []
}
```

示例坐标仅示范格式。记录当前画面的真实轮廓、锚点和比例。原图能数清或用户指定数量时，在资产上记 `expected_instances`，每个摆放分别登记。例如两座相同门塔对应一个塔 ID、两个位置。程序散布的草株以覆盖范围和密度描述，数量未定时省略该字段。多人并行时，分配不相交的 ID 和资产文件，Sol 交回实际路径、集合名、接口、检查图和未证实的部分。总控在中央清单登记。

## 逐件生成设计三视图

以下用于委托包含逐件设计或精模三视图的阶段。按用户指定的出图环境生成对照；Blender 仅供建模时，源端用尺寸、投影和几何回读，外观在指定视口检验。只改已批准场景的一小部分时，沿用其已有设计依据。

1. 在有 Codex `imagegen` 的环境调用其参考图生成或编辑能力。给图像工具传同一个 ID 的原图局部、场景全图、该族已批准的材质样板（如有）。先辨认小窗、开孔、轴、支撑分别在哪一面，标明哪些特征只见于一个视角。保存实际生成结果到项目并回看图像。资产多时按 ID 分批，恢复时从缺图的 ID 接续。
2. 为该 ID 单独发一次生成请求。示例提示可填为「仅绘制〔资产、ID〕的一套正交建模设计图。以〔局部图〕定结构、〔场景图〕定材质。左栏从 −Y 看正面，中栏从 +X 看右面，右栏从 +Z 俯视，俯视图上方为 +Y。三栏同一实物、同一米/像素、互不重叠，正面与侧面底线对齐，所有突出件完整入画。保留〔准确数量、轮廓、开孔、材料接缝〕。采用中性背景、均匀照明，把〔被遮挡一面〕按〔有记录的推定〕补齐。」
3. 每个 ID 落盘 `front.png`、`right.png`、`top.png`。若工具返回三联图，保留该资产母版，按实际面板边界无损裁开。比较同一地标的高度、深度、轴线和缺口，修正裁切、误镜像、比例漂移或凭空添件。需要重新生成某一面时继续引用原始裁图和已通过的视图。用户有自己的视图约定时随之调整，并在相机检查中采用相同约定。
4. 单张透视参考只能约束可见特征。图像生成不可用时，可从参考搭建可撤销的**设计粗模**，先从同一粗模出三张真实正交图，再据此编写详细工作单并精模。标明该组设计图的实际来源。精模完成后，用约定的出图环境取得模型检查三视图，逐面比较并对照原画修正。两阶段的图像分开保存。

需要用 Blender 渲染设计粗模或成品模型的正交图时，可用技能中的本地脚本。集合名来自实际检查，`--out` 指向该 ID 的新目录。从技能目录运行，或将脚本改为绝对路径。

```sh
blender -b library.blend --python-exit-code 1 -P scripts/asset_views.py -- --collection B05_GateSpan --out assets/B05/check --size 768
```

脚本从同一帧的集合表面几何生成三面中性检查图，输出的 `metadata.json` 含实际正交比例和坐标方向。用主镜头或材质渲染另验贴图、反射、透光和气氛。图像服务生成的概念视图与 Blender 正交回读分别记录来源。用户指定其他面时，在 Blender 增设对应正交相机，清单与覆盖命令同步使用这些视图名，例如 `--faces front right back`。

## 为每个 ID 写可执行的 Blender MCP 工作单

下列骨架继承了既有流程的「认物 → 指定每幅图的证据 → 逐部件建造 → 材质与预算 → 回看并纠偏」。将每栏填成当前 ID 的具体指令，交给负责实作的 Sol。中文保留美术意图和推定说明，英文建模段可直接交给 Blender MCP 工作流。下文的石塔风车工单给出轮毂、轴线和塔身间隙的检查示例。

```text
Using Blender through Blender MCP, build [asset ID and specific object] as an editable module.
Inspect the editable geometry and compare it with the source crop and design views. Verify its appearance in the user's chosen viewport or renderer, fix visible discrepancies, and save the result.

What it is and where it is seen
State its purpose, composition role, viewing distance, silhouette and defining proportions.
How to use the reference
Name the files. Say which face establishes each opening, landmark, thickness, footprint and attachment. List hidden surfaces and the evidence used to infer them.
Details to keep
Describe individual parts from large to small. Give visible counts, shape, spacing, depth and damage locations. State which openings must stay clear and which parts must move independently.
Materials and texture fidelity
Identify the approved material family and actual library sources. Specify base colour, roughness, edge behaviour, weathering placement, grain direction, UV scale and any emission. Allocate silhouette breaks to geometry and fine relief to material or normal maps.
Scale, origin and interfaces
Give dimensions in metres and their confidence, local axes, pivot and rest pose. Specify mating planes or sockets in local space, overlap allowance and moving-part clearance. Set a geometry or texture budget appropriate to its screen size if needed.
Inspection and delivery
Save the named collection and editable blend. Capture the agreed comparison views in the delivery environment. Inspect the critical join or moving part close up, correct the model, reopen the saved file and report measured dimensions and remaining deviations. Include requested exchange formats and verify their round trip when applicable.
```

例如门拱工单应能检验「从正面看到连续透空，从右面读出拱筒厚度，顶视能对准两侧门塔的接口，门塔合装后的侧光检查能确认接缝闭合」。风轮工单应能检验「正面看到侧缘，右面读出格栅，轴固定在轮毂中心，转一周时塔身、支架和墙面各处的间距仍合理」。尺寸、窗数、预算和材质分辨率均据当次证据填写。

MCP 可用时先用场景信息和只读 `bpy` 查询找到真实场景、对象、集合和材质，再执行建模脚本，用视口或实际渲染审形。MCP 连接中断时先核实已落盘内容，再在独立副本中用本地 Blender 执行同一份工作单并产出同样的图、模型和验证。记录采用的执行通道。

## 齐套检查

从技能目录运行。三个阶段逐步检查清单中的真实文件。`brief` 继承 `design`，`model` 继承 `brief`。共享模块库可让多个 ID 指向同一 `.blend`，每个 ID 指向自己的集合。

```sh
python3 scripts/check_assets.py /path/to/manifest.json --stage design
python3 scripts/check_assets.py /path/to/manifest.json --stage brief
python3 scripts/check_assets.py /path/to/manifest.json --stage model
```

设计阶段用 `design_views`，模型完成后的正交回读用 `model_views`，每组都含 `front`、`right`、`top`。例如一个门拱的设计正视可填 `design/front.png`，回读正视可填 `check/front.png`。沿用旧清单的 `views` 时可用 `views_role` 声明 `design` 或 `model`。两阶段都在交付范围内时运行：

```sh
python3 scripts/check_assets.py /path/to/manifest.json --stage model --require-view-pair
```

历史项目曾把正交回读存放在 `check_views`、`check` 或 `checks`。工具识别这些视图字典，能与原有 `views` 配对。默认模式继续接受旧版未标注来源的单套 `views`。报告按实际来源描述；未标注的回读图不能据此证明前期设计已完成。脚本核对 ID、独立图像路径、PNG 校验和与解压后的像素行、工作单、模型文件和集合声明。指定了实例数量时还会核对清单中的摆放数。总控从重开的 Blender 文件核对实际集合、实例、屏幕位置、图像内容以及装配结果。
