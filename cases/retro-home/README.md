# 复古住宅

Blender → Unreal Engine 5 · 用真实门铰与同机位缓冲图解决门口取景

![客厅 B · Lit](scene.jpg)

客厅机位既要有前景木边，又要露出整幅帆船画，门究竟该开多少？

比较活动门扇与画框的真实投影，门扇沿原合页再开 2.75°，客厅 B 机位定为 31.5 mm。重开 UE 关卡，按同一相机拍摄 Lit 和 Roughness，分别观察构图与木地板、地毯的材质。

## 制作结果

原工程在画面和木框上分别取 2,550、4,512 个样本，门扇遮挡均为零。两张客厅原图均为 3840 × 2560。

这两组视线测量针对 B 机位的挂画与木框；其他机位的遮挡需要在各自投影下验证。

**客厅 B · 同机位 Roughness**

![客厅 B · 同机位 Roughness](roughness.jpg)

原项目的核验记录包括 `D02_LivingDoor_Hinge.json`、`最终复查.json`。每份收录媒体的原件尺寸和 SHA-256 可在目录清单中查询。[媒体清单](../catalog.json)

[对应的技能说明](../../skills/blender-reference-to-scene/references/unreal-review.md) · [返回案例目录](../README.md)
