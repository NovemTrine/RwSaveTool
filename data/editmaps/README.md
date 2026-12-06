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

> 往本目录提交时：编辑器「导出这一区」给的是 `<CODE>.editmap.json`，改名为 `<CODE>.json` 放进来。
> 导出不带时间戳与本机路径，同一内容反复导出字节相同，评审时 diff 才可读。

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
- `reach` 只影响画布上的"可达"表现，**不影响**统计口径（除非翻 `ui.reachAffectsDenom`）。
- `space` 不是 `layout` 的文件会被忽略。

## 当前状态（P6）

- ✅ 已接通：`rooms[].x/y`、`hidden`（P0）；`opts.pin` 钉住重排（P1）；编辑器与写入（P2）。
- ✅ `items`（文本框 / 子区域地名）：P3 起**会渲染、可编辑**（落位见 `core/regmap/items.py`）；
  随包层的条目用户**删不掉**，只能改（增量层没有"删除随包条目"的表达）。
- ✅ `reach`（人工重标可达）：P5 起**生效，但只改显示** —— 图上按普通房间画（琥珀色虚线框），
  完成度分母**一个数都不动**。写在 `roles.<角色>.reach` 下（区域级 `reach` 也认，读取取并集）；
  随包层标过的那几间用户**取消不了**（同"删除随包条目"那条限制）。
- ✅ 导入 / 导出 / 冲突预览（P6）：编辑器右栏「分享与迁移」。单区导出 `.editmap.json`、
  整包导出 `editmaps-*.zip`（`editmaps/<CODE>.json` + `manifest.json`）；导入先列冲突
  （新增 / 覆盖 / 相同 / 孤儿 / 无法识别）再落**用户层**，绝不覆盖本目录。
  单区导出**不带时间戳、不带本机路径**，同一内容反复导出字节相同 —— 提 PR 时 diff 才可读。

> `reach` 的语义一句话：**显示层 `可达 = 算法可达 ∨ 人工重标`，统计层 `不可达 = 算法不可达`。**
> 所以图上会出现「这间能走、统计里仍算不可达」，界面上必须显式交代（虚线框 + 图例 + 说明）。
> 想让它也进分母：`config.ui.reachAffectsDenom = true`（默认 `false`，后端不参与，只影响前端口径）。

**编辑器只写用户层**（`region_data/_editmaps/`）。本目录要改，请直接编辑 JSON 走 PR ——
界面里的「编辑地图」不会写这里，这是故意的：随包层是随仓库分发的资产，不能由某个用户的
本机状态覆盖。

只带**改动过的房间**：`editmap_put` 是增量合并，不是整份覆盖。
单间还原 = 发 `null`；`hidden: true` 时后端会丢掉该条的 `x/y`。

校验：`python build/check_editmap.py`（纯命令行；`--repo-only` 只查本目录，`--pkg <发布目录>` 核对包里带了几份）。
端到端：`python build/check_edit_p2.py`（开窗口，28 项；自己用临时目录当用户层，不碰真实数据）。

关掉编辑层：环境变量 `RW_EDITMAP=off`，或配置 `config.ui.useAlgoMap = true`。
（`build/baseline.py` 已固定关掉——地图指纹只认算法排布。）
