# data/editmaps · 区域地图人工编辑数据（随包层）

这个目录放**人工精校的区域地图排布**，随仓库与发布包一起分发。

> 本项目**没有官方地图**：游戏本体不提供地图，这里的地图全部由作者与社区自发制作。
> 「随包层」只是相对「用户层」的代号，不是官方数据。

## 两层关系

| 层 | 路径 | 进仓库 | 谁写 |
|---|---|---|---|
| 随包层（本目录） | `data/editmaps/<CODE>.json` | ✅ | 作者 / 贡献者，用 PR 提交 |
| 用户层 | `region_data/_editmaps/<CODE>.json` | ❌（`region_data/` 已 gitignore） | 用户本机编辑，覆盖随包层同名字段 |

合并顺序：`随包 rooms → 随包 roles.<角色> → 用户 rooms → 用户 roles.<角色>`，后者只覆盖它显式写过的字段。

## 文件格式（schema = 1）

```jsonc
{
  "schema": 1,
  "code": "GW",
  "space": "layout",          // 坐标口径：与 regmap nodes[].x/y 同单位
  "grid": 1.0,                // 吸附网格步长（布局单位）
  "updatedAt": "2026-12-05T14:40:00+08:00",
  "basedOn": { "scaleExp": 0.75, "roomSet": "ab12cd34ef56" },
  "rooms": { "GW_B08": { "x": 12.5, "y": -3.0 }, "GW_C04": { "x": 20.0, "hidden": true } },
  "roles": { "White": { "rooms": { "GW_B08": { "x": 14.0 } }, "reach": ["GW_C04"] } },
  "items": [
    { "id": "s1", "kind": "subLabel", "sub": "Garbage Wastes", "text": "垃圾堆",
      "anchor": "GW_B08", "side": "top", "dx": 0, "dy": -1.6, "size": 13, "show": true }
  ]
}
```

- 只存**位置**，不存尺寸：尺寸每次由 `effective_size()` 现算。
- `hidden` 只影响画布（装配期剔除），**不影响**完成度分母。
- `reach` 只影响画布上的"可达"表现，**不影响**统计口径。
- `space` 不是 `layout` 的文件会被忽略。

## 当前状态（P2）

- ✅ 已接通：`rooms[].x/y`、`hidden`（P0）；`opts.pin` 钉住重排（P1）；编辑器与写入（P2）。
- ✅ `items`（文本框 / 子区域地名）：P3 起**会渲染、可编辑**（落位见 `core/regmap/items.py`）；
  随包层的条目用户**删不掉**，只能改（增量层没有"删除随包条目"的表达）。
- ⏳ 只读入不生效：`reach`（人工重标可达，P5）。
- ⏳ 导入导出与冲突预览（P6）。

**编辑器只写用户层**（`region_data/_editmaps/`）。本目录要改，请直接编辑 JSON 走 PR ——
界面里的「编辑地图」不会写这里，这是故意的：随包层是随仓库分发的资产，不能由某个用户的
本机状态覆盖。

只带**改动过的房间**：`editmap_put` 是增量合并，不是整份覆盖。
单间还原 = 发 `null`；`hidden: true` 时后端会丢掉该条的 `x/y`。

校验：`python build/check_editmap.py`（纯命令行；`--repo-only` 只查本目录，`--pkg <发布目录>` 核对包里带了几份）。
端到端：`python build/check_edit_p2.py`（开窗口，28 项；自己用临时目录当用户层，不碰真实数据）。

关掉编辑层：环境变量 `RW_EDITMAP=off`，或配置 `config.ui.useAlgoMap = true`。
（`build/baseline.py` 已固定关掉——地图指纹只认算法排布。）
