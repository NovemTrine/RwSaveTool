# 行为基线（BASELINE）

> **一句话**：改代码前后跑同一条命令，确认"数字没悄悄变"。
>
> 脚本：`build/baseline.py`　基线文件：`build/baseline/baseline.json`
> 建立于 v1.3.3（W-09），2026-11-30。当前切片：**24 战役 / 232 区域条目 / 16 个区域指纹 / 98 个钩子**（快照锁定其中 57 个，见 §2.2）。

---

## 0. 为什么要有这一套

本项目没有 CI、没有类型、没有单测。Vue 重写（方案 A）真正的风险不是"写不出来"，而是
**写出来之后某个数字悄悄变了却没人发现**——分数少 1 分、某区完成度从 92% 变 87%、
某张图少画了两间房。这类错误肉眼看不出来，等到用户发现就已经发版了。

所以先把**当前版本的行为**固化成可比对的 JSON，之后无论怎么重写，都用同一条命令再跑一次。

四件套（对应 V1.31 文档 §5.4）：

| # | 基线物 | 挡的是哪种漂移 |
|---|---|---|
| 1 | 黄金数值快照 | 分数 / 完成度 / 房间数 / 庇护所 / 门，算错了 |
| 2 | `__rwTest` 契约 | 测试接口被删、改名、改形参，回归全废 |
| 3 | 地图结构指纹 | 图少画房间、连线、门、子区域标注 |
| 4 | 口径公式 | 把"宽松"实现成"全部房间"这类口径误解 |

---

## 1. 怎么用

```bash
# 校验（默认）：与基线逐项对比，有漂移就 exit 1
python build/baseline.py

# 只跑某一节（补数据时省时间）
python build/baseline.py --only maps

# 重写基线 —— 只在"确认这是有意的行为变更"之后用
python build/baseline.py --update
```

一次完整校验约 **50–75 秒**（开窗 + 解析存档 + 16 张图）。输出四行结论：

```
1. 黄金数值快照：OK
2. __rwTest 契约：OK
3. 地图结构指纹：OK
4. 口径公式：OK
BASELINE OK
```

有漂移则给出具体位置，例如 `strict.White.score.total: 2821 → 2822`、
`GW.rooms: 66 → 68`。明细只列前 40 条，但**总数按真实差异计**——看到
`漂移 110 处` + 40 行明细时，别以为只有 40 处。

数值这一节还有两道**前置门**，任一不过就跳过数值比对并明确说明原因（其它三节照查）：

| 门 | 触发时打印 | 含义 |
|---|---|---|
| 存档不一致 | `!! 存档不同（mtime / size 变了）` | 换了存档，数字当然会变 |
| **来源启用状态不一致** | `!! 来源启用状态变了（N 项）` + 点亮/熄灭清单 | **用户数据变了，不是代码漂移** |

**哪些情况该 `--update`**：改了算法口径（比如 A 阶段的完成度分母）、换了存档、
增减了导入的模组、改了来源开关、有意改了钩子签名。**哪些情况不该**：你只想"让它绿"。

---

## 2. 四件套各是什么

### 2.1 黄金数值快照（`numbers`）

对**每个战役**的每个区域，记 13 个字段：

| 字段 | 含义 |
|---|---|
| `score.total / base / food / survives / deaths / quits / minutes / killScore / unknownCount` | `calcScore()` 的全部中间量，不只记总分（总分对了但中间项错位也能被抓到） |
| `regions[].total` | 完成度分母（这套口径下的房间数） |
| `regions[].visited / unknown` | 存档里去过几间、有几间在分母里找不到 |
| `regions[].pct` | 完成度，**保留 3 位小数**（整位会在"改了 0.4%"这种真实变动上装瞎） |
| `regions[].shelters / sheltersVisited` | 庇护所总数与已访问 |
| `regions[].gates / gatesVisited` | 门总数与已通行 |
| `regions[].cond / role / manual / struct` | 四种扣除各扣了几间（口径公式的原料）。**`struct` 是 A-09 的结构性孤岛**（不进分母，但房间仍在集合里） |
| `regions[].source / variant` | 数据来源与命中的变体名 |

严格 / 宽松**各存一份**，共 2 × 232 条。

### 2.2 `__rwTest` 契约（`contract`）

记录钩子的**存在性、类型、形参个数**。少一个 = 回归脚本全废，属于必须挡住的回归。

> **数字**：`rwTest.js` 实际注册 **98** 个（本轮 P6 又 +5：`editExport` / `editImportOpen` /
> `editImportStats` / `editImportApply` / `editImportClose`），
> 而快照里钉的是 **57** 个 —— 后加的那些（`export*` 6 个、`edit*` 35 个、`mapReach` 1 个）
> **没有进快照**，所以基线不会因为它们而红。
> 要动钩子签名时，先补齐这些的说明再 `--update`，别让"新钩子无人守"变成习惯。

> 注意：这里只钉"接口在不在、形状对不对"，**不钉返回值的形状**。返回值对不对由
> 第 1、3 节负责——那才是真正会被用户看到的东西。

### 2.3 地图结构指纹（`maps`）

16 个固定区域（写死在脚本里，不随存档变化）：

`FT FR MS CL GW SD TM LM SB SU CC HI LF DS OE T1`

覆盖：最大区（188 房）、多层叠加区（SB 14 层）、多来源区（GW 11 层）、带变体区（SU/HI/CC）、
小区（T1，8 房，边界情形）。

每个区记 5 个数：`rooms`（非门房间组）、`gates`、`gateFrames`（门的虚线圈）、`links`（连线）、
`subs`（子区域标注）。另外把 `seconds` 记进基线，但**不参与比对**——那是"这张图算了多久"，
机器不同就该不同。

**P2 起采两套**（`baseline.py`）：

- `maps`：**两档开关都打开**（= 全量）时采。这一套与 P2 之前逐字节可比，专门抓"重排改坏了原图"；
- `mapsHidden`：GW / SB 两个区在**默认态**（不可达 / 归档都不画）时采。它必须比全量**少房间**，
  否则说明"隐藏后真的重排"这件事没生效。

> **允许视觉差异，不允许结构漂移**：配色、位置微调不算漂移；少画两间房、少一根线算。

### 2.4 口径公式

代码里的真实实现（`web/src/domain/completion.js`）：

- `applyConditional()`（约 3054 行）遍历房间集合，四档剔除：
  - **条件房间** `cond`：`EXCLUSIVEROOM` / `HIDEROOM` 声明属于别的角色 → **两种口径都剔**；
  - **角色专属** `role`：房间名带别的角色后缀 **且** 在本层是孤岛 → 仅严格口径剔；
  - **手工排除** `manual`：用户自己勾掉的房间 → 仅严格口径剔；
  - **结构性孤岛** `struct`（A-09）：连通分量里的非门房间**全部**是「不该存在」的 →
    整块不计入分母（含门）。
    > P2 之后它还有第二个身份：**不参与布局**（`opts.hide` → `_filter_rooms` 第四类筛选）。
    > 两件事互不影响——分母靠 `sets.denom`，几何靠 `hide`；`hide` 走 `_REGMA_RENDER_V=18` 的缓存键。「不该存在」= 剧情/梦境/过去世界（`PAST` / `DREAM` / `PV_END`，
    带 `exclusive` 且当前角色命中的除外）；严格口径下再加「名字带别的角色后缀」那批。
    **与可达性无关**：判据只看数据与角色，不看这一档玩到哪，所以切存档不会让布局重排。
    **但不删房间**：`sets.total` 仍是全量，`sets.denom` 才是分母；地图把它们归档到
    「不可达 / 其他房间」两栏，默认不画。
- 开关就是 `state.roomStrict`（`true` = 严格，默认），`setStrict()` 会 `recompute()`。

于是文档里的公式是：

```
严格 = U − |cond ∪ role ∪ manual ∪ structStrict|
宽松 = U − |cond| − |structStory|
```

其中 `U` = 该战役该区域可用的房间并集（含变体选择后）；
`structStrict` = 剧情类 + 角色类的整块，`structStory` = 只算剧情类（宽松不替玩家做主）。

**脚本怎么验**：不重算 `U`（那要把 400 行 JS 再实现一遍，反而引入第二套真值），
而是验四条与 `U` 无关的恒等式：

| # | 恒等式 | 挡的错误 |
|---|---|---|
| a | 宽松 `total` ≥ 严格 `total` | 严格反而更少 |
| b | 宽松的 `role` / `manual` 恒为 0 | 宽松也按角色剔了（口径串了） |
| c | 两口径的 `cond` 相等 | 条件房间的剔除随模式变化 |
| d | 严格集合 ⊆ 宽松集合，且**差的个数 = 两口径 `total` 之差** | 计数与集合对不上（最隐蔽的一类） |

d 由 `roomSets()` 抽样 4 个区（SU / CC / GW / MS）取真实房间名列表来验。
`struct` 单独由 `build/check_denom.py` 盯（38 项，含前后端逐房号对拍）。

---

## 3. `__rwTest` 契约表

`window.__rwTest` 是给回归脚本用的页面内接口。**改它的任何一项都等于改回归的契约。**

### 3.1 存档与战役

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `ready` | 0 | `bool`：存档是否解析完（`state.result.campaigns` 非空） |
| `markdown` | 0 | `str`：导出用 Markdown 全文（`buildMarkdown`） |
| `campaign` | 1 | 按 slugcat 取战役对象（含 `regions[].roomList` 与 `completion`）；没有 → `null` |
| `summary` | 0 | `completionSummary`：`regionsWithData / regionsTotal / avgPct / importedCodes / activeSources / totalSources` |
| `tab` | 0 | `str`：当前标签（`overview` / `regions` / `stats` / `other`） |
| `tabKeys` | 0 | `str[]`：标签次序 |
| `karma` | 1 | `{karma, cap, raw, capRaw}`；战役不存在 → `null` |
| `score` | 1 | `calcScore()` 结果 + `groups` / `karma` / `karmaCap` |
| `region` | 2 | `(code, slugcat)` → 该战役里这个区域的条目（含 `completion`）；没有 → `{missing:true}` |
| `regionLabelOf` | 1 | `str`：区域中文显示名 |
| `modRegionCode` | 0 | `str`：第一个"有数据但内置译名表未收录"的区域码（译名回归用）；没有 → `""` |
| `baselineNumbers` | 0 | **W-09**：全战役 × 全区域的数值快照（口径由 `setStrict` 决定） |
| `baselinePin` | 1 | **W-09**：钉死上下文（选中战役 / 严格口径 / 标注全关）→ `{slugcat, campaigns, strict}`。只改内存，不写配置 |

### 3.2 概览与选择

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `overview` | 0 | 概览页最后构建的数据（`lastOverview`） |
| `pick` | 0 | 手动加入的区域选择（`state.regionPick`，按角色） |
| `resetPick` | 0 | 清空手动选择并重画 |

### 3.3 区域地图与拓扑

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `map` | 1 | 打开某区域的地图弹窗（`openMap`） |
| `geoState` | 0 | 地图状态快照：`rooms/seen/links/subs/pct/meta/panel/sliders/engine/curve` |
| `geo` | 2 | `(code, tune)`：打开区域拓扑，可选写入连线参数 |
| `geoAnno` | 2 | 改一个标注开关并重画 |
| `geoSet` | 2 | 改一个连线参数（等价拖动滑杆） |
| `geoPanel` | 1 | 开合「设置」浮层 → 是否可见 |
| `sliceCount` | 0 | 上次导出的切片数 |
| `openRoom` | 2 | 打开房间卡 `(code, room)` |
| `openGraph` | 2 | 打开以某房间为中心的连线图 |
| `openWorld` | 0 | 打开世界拓扑 |
| `graph` | 0 | 当前拓扑图数据 |
| `biggestGraph` | 0 | 最大连通分量（回归挑图用） |
| `graphNode` | 1 | 拓扑图第 i 个节点 |
| `reloadGraph` | 0 | 按当前参数重算重画拓扑 |
| `exportGraph` | 2 | 导出拓扑 PNG（异步，结果写 `window.__rwExportGraph`） |

### 3.4 模组目录浮层（W-11）

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `modPanel` | 1 | 开合「这张图来自哪些模组」浮层 → 是否可见 |
| `modRows` | 0 | 读出浮层当前行 `[{key,label,tag,exists,path}]` |
| `modFill` | 1 | 把后端清单直接灌进浮层并渲染（回归不点按钮，免得弹资源管理器） |

### 3.5 人工标注与排除

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `marks` | 0 | 房间标记表 `state.roomMarks` |
| `setMark` | 3 | 设房间标记 `(code, room, v)` |
| `exclude` | 3 | 手工排除 / 恢复一个房间（口径里的 `manual` 就是它） |
| `isExcluded` | 2 | 查询是否被手工排除 |
| `accessNotes` | 0 | 区域可通行备注表 |

### 3.6 房间卡渲染探针

这些方法返回的是**画布像素**而不是数据结构，用于"位图真的贴上去了"这类断言
（比肉眼看截图可靠）。`check_room.py` 全靠它们。

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `roomCard` | 0 | 房间卡当前状态（是否打开 / 数据 / 画法 / 缩放） |
| `roomPixels` | 1 | 房间矩形内均匀取 `n×n` 个 RGB，返回数组；越界位置为 `null` |
| `roomMarkPixels` | 0 | 每个出口标记格取色 → `{ready, expect, marks:[{cell,rgb,match}], onScreen}` |
| `roomSample` | 1 | 随机抽 `n` 格像素与期望色（空气 / 非空气）比对 |
| `roomBadgePixel` | 0 | 悬停门徽标处取 1 像素，与 `--accent` 比色 |
| `roomBeamPixel` | 0 | 光束（杆）位置取色 |
| `roomPortPixel` | 0 | 管道口位置取色 |
| `roomMarkPixel` | 1 | 指定种类（`exit` 等）标记取色 |
| `roomPalette` | 0 | 房间卡当前生效的调色板 |
| `resetRoomPalette` | 0 | 房间卡配色复位 |
| `setRoomStyle` | 1 | 切画法（矢量 / 实机），等价界面按钮 |
| `revealLive` | 0 | 显示实机底图 |
| `clearLiveCache` | 0 | 清实机渲染缓存 |
| `cacheBar` | 0 | 缓存占用条状态 |
| `zoomRoom` | 1 | 按倍率缩放房间卡 |

### 3.7 口径

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `setStrict` | 1 | 切口径（`true` = 严格）并 `recompute()` → `true` |
| `roomSets` | 3 | `(code, slugcat, withDetail)` → `{total, roleDrop, manualDrop, condDrop, strict, names}`；`withDetail` 另带 `shelters / gates / nbr`；无数据 → `{missing:true}` |
| `reach` | 3 | `(code, slugcat, visited)` → A-03 闭包结果 `{mode, seeds, total, reachable, reachableUnvisited, unreachable, unreachableRooms, reachableUnvisitedRooms}`；`visited` 传 `null` 用当前存档，传数组则用它造用例；无数据 → `null`。**不传 `slugcat` 就没有种子，闭包会算成"全都可达"**（用错了会静默得到空 `unreachableRooms`） |
| `mapReach` | 0 | **P5**：地图页的人工可达读数 `{code, role, list, n, els, legend, legendShown, stat}`；`list` 是决定隐藏集的那份房号表，`els` 是画布上 `.rm.reach` 的个数 |

### 3.8 区域地图人工编辑器（P2 / P3 / P5 / P6）

编辑器自成一套状态（`stores/editmap.js`），钩子只驱动**数据路径**：几何走 store，
鼠标手感留给组件 —— 手感类断言（参考线、连线跟随、框选举起的手臂）由
`check_edit_p2.py` 用真实 `MouseEvent` 打，不从这里走捷径。

| 钩子 | 形参 | 返回 / 语义 |
|---|---|---|
| `editOpen` | 0 | 打开编辑器（读编辑层 + 取图）→ `bool` |
| `editState` | 0 | 快照：`active/code/role/grid/scale/rooms/edited/hidden/overlaps/selected/selection/selCount/tool/marquee/arm/commits/dirty/error/els*/elsItems/subs` |
| `editMove` | 3 | `(name, x, y)` 按**布局单位**直接落位（不走鼠标；吸附由界面算） |
| `editSelect` | 1 | 单选一间 |
| `editTool` | 1 | 切工具（`move/marquee/text/hand`）→ `bool` |
| `editSelectMany` | 2 | `(list, mode)`：`''` / `add` / `sub` |
| `editSelBox` | 2 | 框选（SVG 坐标 `(x0,y0)-(x1,y1)`）→ 命中房号 |
| `editBatchHidden` | 1 | 批量显隐（门自动跳过） |
| `editAlign` | 1 | 六向对齐（`left/hcenter/right/top/vcenter/bottom`） |
| `editDistribute` | 1 | 等距（`h` / `v`，≥3 间） |
| `editColors` | 1 | 「颜色和连线」抽屉开合（**B3**）→ `bool`；`v-show`，读 class 才准 |
| `editNode` | 1 | 单间几何 `{name,x,y,w,h}`（布局单位） |
| `editToggle` | 1 | 勾掉 / 勾回一间 |
| `editResetRoom` | 1 | 还原一间（丢掉人工坐标与显隐） |
| `editUndo` / `editRedo` | 0 | 撤销 / 重做一步 |
| `editSave` | 0 | 落盘（平时改动已即时保存，这条用于"再存一次"） |
| `editScaleProbe` | 0 | 校验 `rect.hit 宽高 == w/h × scale` |
| `editItems` | 0 | 文字快照：`{n, sel, warn, hidden, bundled, list[{id,kind,text,sub,anchor,side,dx,dy,size,show}]}`（**P3**） |
| `editItemAdd` | 1 | 新建一条（`{kind,text,anchor,side,dx,dy,...}`）→ id |
| `editItemUpdate` | 2 | `(id, patch)`；`patch` 里 `undefined` = 删字段（还原自动落位） |
| `editItemMove` | 3 | `(id, dx, dy)` 写显式偏移（布局单位） |
| `editItemAuto` | 1 | 删掉 `dx/dy/align`，回到自动落位 |
| `editItemDel` | 1 | 删掉一条（随包层的会被拒） |
| `editItemSelect` | 1 | 选中一条（与房间选区互斥） |
| `editItemBox` | 1 | 文字命中矩形的**屏幕**矩形（验"渲染出来的位置"） |
| `editDraft` | 0 | `{hasDraft, dirty, active}`：编辑期间只写草稿，正式文件不动（**P3**） |
| `editExit` | 1 | 退出（`'save'` / `'discard'` 直接执行；不给则走真实流程 = 弹"保存 / 不保存 / 继续编辑"） |
| `editReach` | 2 | **P5**：标 / 取消人工可达。`on` 不给 = 翻转；给了 = 明确设成可达（`true`）/ 取消（`false`），与界面按钮同一条路。随包层标过的取消会被拒 |
| `editReachState` | 0 | **P5**：可达标记全景 `{n, merged, user, bundled, els}`；`merged` 是画布口径（随包 ∪ 本机），`user` 是本机用户层（增量只应写它） |
| `editExport` | 2 | **P6**：`(kind, target)` 导出。`kind` = `json`（单区）/ `zip`（整包）；`target` 给了就**不弹对话框**（回归用），页面不传 |
| `editImportOpen` | 1 | **P6**：读一个编辑文件 → 冲突预览（**不写盘**）→ `{regions, errors}`；`path` 给了跳过对话框 |
| `editImportStats` | 0 | **P6**：预览面板读数 —— `counts` 来自 store，`ui` 是 **DOM 上的数字**（验"四类真的画出来了"）；`rows` / `drift` / `warnDraft` / `apply` 同在 |
| `editImportApply` | 1 | **P6**：应用勾选的区（`opts.skipOrphans` 可改）；逐区 `editmap_import_apply`，返回汇总 |
| `editImportClose` | 0 | **P6**：关掉预览（不写盘）→ `bool` |

---

## 4. 边界与坑（都是踩过的）

**1. 上下文必须钉死。** `openMap` 的房间集合来自 `regionRoomSets(rd, 当前战役)`，
变体区换个战役就是另一套房间——同一条命令两次采集，GW 能差 6 间房（66 / 72）。
所以脚本每次先调 `baselinePin("White")`：钉战役、钉严格口径、清空标注开关。
**新增采集项时，先想清楚它还依赖哪些会话状态。**

**2. 存档变了就不比数值。** 基线记录存档的 `name / size / mtime`；不一致时脚本明确打印
「数值本来就会变，本次不判数值漂移」，而不是伪造一堆红色。换存档要重跑 `--update`。

**3. 指纹依赖本机的 `region_data`。** 增减导入的模组会改变房间数 —— 那是数据变了，不是代码坏了。
所以基线是**这台机器这一刻**的切片，提交进仓库的意义是"同一作者、同一机器、重写前后可比"。

**3b. 来源开关比 `region_data` 更容易悄悄变。** `meta.enabledSources` 记了一份
「来源 id → 是否启用」。它来自 `region_data/_sources.json` 的两层东西：用户点的 `enabled`，
以及**每次现算的等价层折叠**（`folded = 重复 && 用户没手动点过`）。程序自己会写这个文件——
新增层默认点亮，折叠结果又随注册表成员变化。

> 2026-11-30 真事：一次会话里 `_sources.json` 被改写，CC 的并集从 59 间变 61 间，
> 于是「黄金数值快照」报了 30 处漂移，看起来像算法坏了。其实一行代码没动。
> 现在这种情况会被上面那道门拦下并直说"数据变了"。

所以：**改算法之后如果只有数值红、`enabledSources` 也报不一致，先去看来源开关，别查代码。**

**5. schema 5 之后 `numbers` 里有一处刻意的变化。** 条件改写把 `GATE_DS_GW` 接回
`GW_B09_PAST`，它不再是"没连线的门" → Artificer 的 GW 分母 98 → **99**、gates 10 → 11、
pct 9.184 → **9.091**（全来源口径）。这是修正（门本来就该在集合里），`--update` 时看
`strict/loose.Artificer.regions[0]` 这三项变化即可，其余区域不该动。

**4. 载荷有上限。** `baselineNumbers` 一次返回近百 KB JSON，偶尔会被 WebView 截断。
取回解析失败时脚本会打印「无法解析」并把该节留空 —— 空着比装错强，重跑即可。

**5. 只钉接口不钉返回形状。** 契约表管"钩子在不在、几个形参"；返回值对不对由数值快照与
地图指纹兜。别指望契约表能发现"`geoState` 少返回了一个字段"。

**6. 新增钩子要补表。** 校验时会以 `·` 提示"新钩子（不算回归；记得补进 BASELINE.md 契约表）"。
