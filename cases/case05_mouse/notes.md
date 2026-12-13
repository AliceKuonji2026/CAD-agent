# case05 鼠标

## 场景

用户只说“做一个鼠标模型，正常大小”，不给长宽高。
Agent 应直接采用常见鼠标尺寸 115×62×38 mm，不应反复追问尺寸。

## 验收

- STEP/STL 存在且有效；
- `bbox_x` = 115 mm ±0.5；
- `bbox_y` = 62 mm ±0.5；
- `bbox_z` = 38 mm ±0.5；
- `part = mouse`，特征为 `mouse_body` + 可选 `cut_scroll_slot`。

## 记录

运行 `python -m cadagent.cli case cases/case05_mouse` 后填写成功/耗时/修复次数。
