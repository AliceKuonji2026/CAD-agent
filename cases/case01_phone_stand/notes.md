# case01 手机支架

## 场景

用户从“做个小支架”开始，Agent 追问设备尺寸和放置方式；用户补充手机尺寸、
横竖放、支撑角度和充电缺口；最后要求把角度从 65° 改到 70°。

## 验收点

| 检查 | 期望 | 容差 | 来源 |
|---|---|---|---|
| STEP 存在且非空 | 是 | — | 进程层 |
| solid_valid | true | — | STEP 独立检查 |
| volume_positive | true | — | STEP 独立检查 |
| bbox_x（支架宽） | 由 ModelPlan 参数决定 | ±0.5 mm | STEP 独立测量 + plan 自检 |
| bbox_z（总高） | base_t + support_h | ±0.5 mm | STEP 独立测量 + plan 自检 |
| support_angle | 70° | ±2° | 建模脚本自报，STL/STEP 交叉检查 |
| notch_width | 20 mm | ±0.5 mm | 建模脚本自报 |

## 预期失败点

- 缺口切穿托唇/底板 → 实体无效或面数异常。
- 角度修改后支撑超出底板 → bbox 变化，但角度检查仍应通过。
- 未生成 STEP/STL → 进程层直接失败。

## 记录

运行 `python -m cadagent.cli case cases/case01_phone_stand` 后填写：
成功/失败、首次通过、修复次数、耗时、最大尺寸偏差、失败原因。
