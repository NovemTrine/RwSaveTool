# RwSaveTool · 开发文档

> 面向**改这个仓库代码的人**。使用者请看 [`README.md`](README.md)；「数字口径」的硬契约看 [`BASELINE.md`](BASELINE.md)。
>
> 对应版本：`v1.5.1`。校对于 2026-12-08。
> 本文里的**规模数字都会变**（导入的模组、存档、机器不同就不同），凡是会变的都注明「怎么取」，
> 不要抄具体值 —— 上一版文档抄了「7 个标签」「White ≈ 8,196」，一次改版全成了错的。

> **免责声明**　本项目为非官方粉丝作品，与 Videocult 无任何关联，未获授权或认可。
> *Rain World* 及其游戏素材版权归 Videocult 所有；本仓库不包含游戏本体、图像、音频或关卡数据，
> 运行时只读取你本机的游戏文件与存档（存档**只读**，不会写回）。请支持正版。

---

## 0. 三份文档各管什么

| 文档 | 读者 | 管什么 | 什么时候改 |
|---|---|---|---|
| `README.md` | 使用者 | 怎么下载、怎么用、有哪些功能 | 用户可见行为变了 |
| `DEVELOPMENT.md`（本文） | 开发者 | 架构、机制、纪律、回归、发版 | 结构或流程变了 |
| `BASELINE.md` | 重构者 | `__rwTest` 57 个钩子的语义契约 + 数字口径 | 钩子签名变了 |

`BASELINE.md` 不是「补充说明」，它是**重写前端时的照抄清单**：那 57 个钩子是 37 个回归脚本唯一的抓手，
签名一变全红。改钩子前先读它。

---

## 1. 环境与启动

### 1.1 源码运行

```bash
# 依赖（pywebview 是唯一硬依赖，PyInstaller 仅打包时需要）
.venv/Scripts/python.exe -m pip install -r requirements.txt

# 日常开发：带 DevTools
.venv/Scripts/python.exe main.py --debug
```

命令行参数（`main.py`）：

| 参数 | 作用 |
|---|---|
| `--debug` | 打开 DevTools |
| `--browser` | 强制 Edge 应用窗口模式（没有原生能力，用于排查 WebView2 问题） |
| `--serve` | 只起本地静态服务，不动窗口（用浏览器调界面） |

`启动.bat` = 有 exe 就启动 exe，没有就用 `.venv` 跑源码；`调试启动.bat` 保留控制台看报错。

### 1.2 打包产物

仓库里**不再保留** `dist/` / `dist_onefile/`（旧文档写的那两个目录已经没有了）。
现在只有 `release/`，由 `build/build_exe.py --out=...` 现场生成：

| 形态 | 产物 | 体积量级 | 说明 |
|---|---|---|---|
| 目录版 | `RwSaveTool.exe` + `_internal/` | ~28 MB | 启动 0.3 s，日常用这个 |
| 单文件版 | `RwSaveTool-onefile.exe` | ~14 MB | 每次启动解压，容易被杀软误报 |

两者是**同一个程序的两个打包形态**，不是两个软件。发布包里两个都给。

### 1.3 `.bat` 的铁律（踩过）

批处理文件必须**同时**满足两条，否则会出现 `'d' 不是内部或外部命令` 和中文乱码：

| 要求 | 违反的后果 |
|---|---|
| 行尾 **CRLF** | cmd 解析吞字符，`cd /d "..."` 只剩 `d`，后面路径全错 |
| 编码 **ANSI / GBK**（可加 `chcp 936`） | `echo` 的中文变成 `►鑻辨枃...` |

用代码生成时：`text.replace("\n", "\r\n").encode("gbk")`。自检：

```bash
python -c "d=open('启动.bat','rb').read(); print(d.count(b'\r\n'), d.count(b'\n')-d.count(b'\r\n'), bool(d.decode('gbk')))"
# 期望：行数 0 True
```

---

## 2. 架构

### 2.1 进程模型

```
main.py
  └─ core/uiload.py：起一个只监听 127.0.0.1 的静态服务（端口由内核分配）
        │
        └─ pywebview 窗口 ── url=http://127.0.0.1:<随机端口>/
              │               静态根 = ui/dist（Vite 产物：index.html + assets/）
              │               源码   = web/src（Vue 3 + Pinia + Vite）
              │
              └─ window.pywebview.api  ←→  core/bridge.py 的 Api 实例（58 个 RPC）
                                              │
                                              ├─ paths / save_io / sources / translations
                                              ├─ mod_importer → region_store → region_data/*.json
                                              └─ room_geo / room_render / room_cache
```

四条结构事实，改代码前必须知道：

1. **前端是 Vite 工程**：源码在 `web/src`（`domain/` 纯逻辑、`stores/` 状态、`components/` 视图），
   构建产物在 `ui/dist`（**进仓库**，回归脚本与打包都直接依赖）。
   改前端 → `cd web && npm run build`（或双击「构建并启动.bat」）；
   改后端 → 直接重启 `main.py`。
2. **有一个本机回环服务，但不是 API**：只发静态文件，禁目录列表、禁写方法、禁缓存。
   不用 `html=` 是因为 `NavigateToString` 有 1.5 MiB 静默上限且 origin 为 `null`；
   不用 pywebview 自带的 `http_server=True` 是因为它固定 42001 端口、还会把 RPC 暴露成 HTTP。
   RPC 仍然只走 `window.pywebview.api`，没有 CORS、没有端口冲突（`bind(port=0)`）。
3. **一次调用只传一个参数**：`bridgeCall(name, arg)`。要传多个值就包成对象 ——
   这是现有 58 个 RPC 的统一形状，别开特例。
4. **`__rwTest` 是契约**：98 个钩子挂在 `window.__rwTest`，`baseline.py` 会逐个核对
   `typeof` 与 `fn.length`（**禁用 rest 参数**，形参个数就是契约）。新增/改签名要同步 `BASELINE.md`。

### 2.2 `core/` 模块职责

| 文件 | 职责 | 量级 |
|---|---|---|
| `paths.py` | 便携目录、`config.json` 读写（**merge 语义，见 §4.2**）、槽位枚举 | 小 |
| `save_io.py` | 存档读取（只读，128 MiB 上限） | 中 |
| `mod_importer.py` | 模组目录只读导入器：解析 `world_<reg>.txt` / `map_*.txt` / `rooms/` | 大 |
| `region_store.py` | 导入缓存读写、来源装饰、底图可用性、`SCHEMA = 4` | 中 |
| `sources.py` | 来源注册表（`_sources.json`，`SCHEMA = 1`）、等价层折叠 | 中 |
| `translations.py` | 自定义译名（覆盖内置中文名） | 小 |
| `room_geo.py` | 房间 `.txt` 解析（格子 / 摄像机 / 物件） | 中 |
| `room_render.py` | 实机渲染内核（PNG 编解码 + 着色 + 水面 + 空洞，零第三方依赖） | 2,100+ |
| `room_cache.py` | 实机图磁盘缓存（`CACHE_VER = 4`） | 小 |
| `regmap/*.py` | 区域地图布局引擎（14 个模块，`legacy` 与 `zq` 两套引擎） | 大 |
| `bridge.py` | 暴露给前端的 API（58 个 RPC，约 1,800 行） | 大 |

### 2.3 RPC 清单（58 个）

交接时最容易卡住的就是「想加功能，不知道有没有现成接口」。按用途分组：

| 组 | 数量 | 方法 |
|---|---|---|
| 会话与配置 | 4 | `attach` `app_info` `config` `save_config` |
| 存档 | 3 | `list_slots` `read_save` `pick_save` |
| 游戏与模组路径 | 6 | `game_info` `pick_game_dir` `set_game_path` `import_official_path` `pick_mod_dir` `import_mod_path` |
| 来源注册表 | 3 | `sources` `rename_source` `set_source_enabled` |
| 译名 | 5 | `translations` `translation_summary` `save_translations` `set_translation` `reset_translations` |
| 区域数据 | 14 | `regions` `region_detail` `region_access` `region_reach` `map_image` `regmap_probe` `regmap_map` `regmap_svg` `delete_region` `delete_layer` `preview_source_delete` `delete_source` `set_override` `builtin_regions` |
| 房间渲染 | 6 | `room_geometry` `room_render` `room_render_info` `room_prefetch` `room_cache_info` `room_cache_clear` |
| 目录与外链 | 6 | `open_data_dir` `mod_dirs` `mod_dir_info` `open_mod_dir` `open_url` `open_export_path` |
| 导出 | 2 | `export_save` `pick_text_file` |
| 区域地图编辑层 | 9 | `editmap_get` `editmap_reach` `editmap_put` `editmap_commit_draft` `editmap_drop_draft` `editmap_drop` `editmap_export` `editmap_import_pick` `editmap_import_apply` |

核对是否漏改：

```bash
grep -c "^    def [a-z]" core/bridge.py     # 应等于上表合计 58
```

**只解析、不打开** 是一组刻意的拆分：`mod_dirs` / `mod_dir_info` 只返回路径，`open_mod_dir` 才调
`os.startfile`。回归脚本靠这个区别做断言 —— 否则跑一次回归会弹出十几个资源管理器窗口。

### 2.4 前端结构

**4 个标签**（`TABS`，`web/src/domain/constants.js` + `components/shell/TabBar.vue`），快捷键 `1`–`4`：

| 标签 | key | 内容 |
|---|---|---|
| 概览 | `overview` | 基础进度 / 统计 / 时间统计 |
| 区域 | `regions` | 全域探索总览 + 完成度表（排序、口径、数据列）+ 从未去过的区域折叠块 |
| 统计 | `stats` | 各战役统计一张表（原「收集」页已下线） |
| 其他 | `other` | 击杀统计 + 好感度，两段连续排 |

> **历史坑**：`config.json` 里可能存着已下线的 tab 名（`passages` / `global` / `docs` / `collect`）。
> `TAB_ALIAS` 负责映射到新名，**不要删** —— 删了会让老配置的用户一打开就是空白详情区。

渲染全部是**字符串拼接 + `innerHTML`**，状态集中在全局 `state`。没有组件边界 ——
这正是「迁 Vue」等于重写、而不是迁移的原因。

`window.__rwTest` 是测试面：57 个钩子，供 37 个回归脚本取数。**签名是契约**，见 `BASELINE.md`。

### 2.5 数据模型

`region_data/` 是**唯一可写的数据目录**：

```
region_data/
├─ <CODE>.json          区域数据（每区一份，含多来源 layers）
├─ _sources.json        来源注册表（谁点亮、谁改名、谁重复）
├─ _translations.json   自定义译名（只存改过的条目）
├─ _overrides.json      手工覆盖（区域中文名等）
├─ _colors.json         区域配色缓存（删了会在打开地图时重算一次）
└─ _roomcache/          实机图缓存（纯缓存，可随时删）
```

`<CODE>.json` 的结构（`SCHEMA = 4`）：

```jsonc
{
  "code": "CC",
  "layers": [                        // 一个来源一层
    {
      "id": "official:base",
      "rooms": [
        {
          "name": "CC_1", "x": 0, "y": 0, "w": 3, "h": 2,      // 地图矩形
          "neighbors": ["CC_2"],                              // 区内邻接
          "connections": [{"to": "GATE_CC_SU", "dir": "up"}],  // 跨区（经门）
          "exits": [{"x": 1, "y": 2, "to": "CC_2"}],          // 出口坐标
          "gate": false, "karma": 2,                          // 门标记与业力门槛
          "shelter": true, "pearl": false
        }
      ],
      "variants": {"saint": {"rooms": {}, "imagePath": "..."}},  // 角色专属版本
      "source": {                    // 来源元数据
        "path": "...", "modRoot": "...", "packId": "...", "packLabel": "...", "kind": "mod"
      }
    }
  ]
}
```

**`SCHEMA` 升版 = 全量重导**。升版要同时改 `mod_importer` 的写出与 `region_store` 的读取，
并让旧缓存走「请重新导入」而不是崩。`sources.SCHEMA` 是独立的（注册表只管开关与名字）。

---

## 3. 六个必须懂的机制

### 3.1 来源与分母

- **一个区域可以有多个来源**（官方原版 / Downpour / Watcher / 各模组），不是覆盖关系，各存一层。
- **分母 = 点亮来源的房间并集**（同名房间只算一次）。熄灭某来源 = 它整层不参与计算。
- **仅地图来源**（只有 `map_*.txt`、没有 `world_<reg>.txt`）缺庇护所 / 大门标记，默认不进分母；
  **带角色变体地图时例外** —— 变体图就是那一版房间的完整清单。
- **第四类筛选 `hide`**（P2）：前端把「这一档不画的房间」送进 `regmap_svg` 的 `opts.hide`，
  后端在 `_filter_rooms()` **最后**剔（门不剔），然后才布局 —— 所以连线、画布、摆位都按可见集算。
  缓存键只留 `sha1(sorted(hide))[:12]`；`_REGMA_RENDER_V` 18。**它不碰清单与分母**
  （`sets.denom` 在前端另算），所以切开关完成度一位小数都不会动。
- **口径两档**：严格 = `U − |条件房间 ∪ 角色专属 ∪ 手工排除 ∪ 结构性孤岛|`；
  宽松 = `U − |条件房间| − |剧情类孤岛|`。
- **结构性孤岛**（A-09）：一个连通分量里的非门房间**全部**是「在当前角色下不该存在」的
  （剧情 / 梦境 / 过去世界 → `story`；名字带别的角色后缀 → `role`）。
  判据**只看数据与角色，不看这一档玩到哪** —— 切存档不会改房间集、布局不会重排。
- **归档，不是删除**：这两类**留在 `sets.names` 里**（`Room.structural`），不进程「正常房间」那一栏，
  只是不进分母。`sets.total` = 全量，`sets.denom` = 分母（`total − structural`），
  两个字段不能混用。区域地图把它们分两栏：`story` 进「不可达」（默认不画，按钮放出）、
  `role` + 声明专属进「其他房间」（默认不画，设置勾选 + 按钮才放出）。
  **P2 起「不画」= 不进布局**：后端 `_filter_rooms()` 按可见集剔掉，SVG 里根本没有这个 `<g>`，
  所以既没有 `struct-*` class，也没有 `.struct-hide` / `.unreach-hide` 这类 `display:none` 规则
  —— 别再加回来（那是 P2 之前「先全画再藏」的老机制，留着就是第二套入口）。
  前端 `structuralIslands()` 与后端 `_structural_islands()` 必须同口径，
  `build/check_denom.py` 会逐房号对拍两边的名单。
- **条件改写（schema 5，2026-12-03）**：`CONDITIONAL LINKS` 的四列行
  （`Artificer,Spear : GW_S01 : GW_A06 : GW_PIPE04`）= "在这两个角色下，S01 通往 A06 的
  那个出口改接 PIPE04"。存 `layers[].conditionalLinks`：`{actors, room, exit(0 基), to}`，
  `to == "DISCONNECTED"` 表示断开；按房号写的行没有 `exit`，用 `old` 现查槽位。
  应用位置只有一个原则——**可见集定完之后**：前端 `applyConditionalLinks()` 改 `sets.nbr`
  （必须在 `structuralIslands()` 之前，它读的就是 nbr）；后端 `_rewire_exits()` 改
  `room.exits[i].to`（门坐标不动，`layout._collect_edges()` 直接读到），并把改接后的邻接
  传给 `_structural_islands(adj=…)`。**不要**用 `neighbors` 反推槽位（已排序去重）。
  GW 的 13 条边修好后 Spear 可达 47→73、Artificer 22→60；门没跟着进集合会出现
  "地图多一座门"，所以 `applyConditionalLinks` 允许把**被改写点名的门**补进清单。
  `build/add_conditional_links.py` 给已有数据补这一栏（幂等，`--codes GW` 只补一个区），
  `build/check_gw_conditional.py` 守结果。
- **连接图只有一个出口**（P1，2026-12-03）：`regionGraph(sets)` 返回 `{names, idx, nodes, edges, adj, stats}`，
  **不过滤结构性孤岛**（图回答"有哪些房间、怎么连"，藏不藏是显示层的事）。
  拓扑图 `gxBuildData()` 与可达性闭包 `reachClosure()` 都吃这一份，闭包只做「种子 + BFS」。
  以前两处各建一套图（visited 语义、structural 过滤位置、跨区种子三处都不同），
  曾出现"拓扑图连得上、地图说走不到"。**别再在别处 `sets.nbr` 里现搭邻接**。
- **同名房间的邻接按字段非空覆盖**，三层规矩：
  1. 所有层按 `layer.order` 升序；`order` 相同（模组全是 100）**保持 `layers` 数组原序**——
     那是来源 id 的 ASCII 序，是唯一可复现的仲裁依据。
  2. 同一房间多层出现 → 高层**非空字段**盖低层；空 / 缺省视为「没改」，不是「清空」。
  3. 同一字段被多层给出 → 取最后一个（数组序），需要时记 `field_conflict` 诊断。

  **不能用并集**（被模组删掉的边会永远留着）；**也不能整条替换**——模组只写它动过的行，
  没写 `EXITS` 等于「没改出口」，整条替换会把它们打成孤岛（实测 825 间，边 9,763→8,889，孤岛 143→790）。
  前端 `regionRoomSets()` / `variantRoomSets()` 与后端 `_merge_layers()` 必须同口径，
  改一处就要改另一处（`build/report_edge_diff.py` 可以量出两边的差集）。

### 3.2 等价层折叠（`folded` / `userSet` / `dupOf`）

同一个模组常被导入两次（`official:moreslugcats` 与 `mod:moreslugcats`，内容完全一样）。规则：

```
dupOf[layer] = 这一层和谁重复（每次现算，不落盘）
folded       = 有重复 AND 用户没手动点过开关
userSet      = 用户点过开关（只有 set_enabled 会写，落盘）
```

**两个坑**：

1. **`folded` 是派生量，不落盘**。它依赖「当前有哪些层」，所以**新增一个来源就可能改变别的层的折叠结果**，
   分母跟着变。这不是 bug，但排查数字漂移时必须先看它（`build/baseline.py` 已把来源状态写进快照当门禁）。
2. **`userSet` 一旦为真，折叠规则就不再覆盖这一层** —— 哪怕它确实是重复的。
   所以「用户优先」是有代价的：手动点亮重复层，分母会重复计入。

### 3.3 变体与条件房间

`world_<reg>.txt` 的 `CONDITIONAL LINKS` 段有两类房间：

| 写法 | 含义 | 处理 |
|---|---|---|
| `Artificer : EXCLUSIVEROOM : LM_BRIDGE04ARTY` | 只在这个角色下存在 | 其它角色的分母里剔除 |
| `Artificer : HIDEROOM : LM_LEGENTRANCE` | 这个角色下不存在 | 该角色的分母里剔除 |
| `{!PostBathScene}Watcher : …` | 依赖剧情状态 | 无法静态判定 → **只标注不剔除** |

角色专属地图（`map_image_<reg>-saint.txt` 这类）不只是换图，**房间清单本身不同**
（圣徒的 SB 少 22 间）。选中角色时分母自动切到变体清单，行内标「变体 saint」。

> **已知缺口**：变体只存房间矩形，**连接是回主层借的**。所以「同房间在不同变体下连接不同」目前做不了，
> 需要改导入期合成逻辑 + `SCHEMA+1` + 全量重导。别在界面上试图绕过。

### 3.4 区域地图渲染

- 地图是**后端算好、返回自包含 SVG 字符串**，前端只插进容器。不要在 JS 里重画。
- **缩放只改 `viewBox`**，不改 `transform` —— 这是矢量不糊的唯一原因，任何动效都不能破坏它。
- **双缓冲**：新旧 SVG 交叠淡出（`.leaving`，16 / 220 ms），不是清空重画。
- 三套布局引擎：`legacy`（贴合）、`zq`（门对齐 + 松弛，**默认**）、
  `exp`（游戏原图，见下），在「设置 → 引擎」切换。
- **`exp` 不是默认引擎**（`core/regmap/engine_exp.py`，CHANGELOG §15、§10）。
  它先读**游戏原图**：`map_<reg>.txt` 的房间行（`Room.world`，全库 91% 房间有值）本身就是作者
  摆的相对位置，用连线中心距中位数标定比例后直接落位；之后才是有预算的局部搜索
  （重叠 → 穿房 → 门距）与大门外挂收尾。作者图缺房间或整区无图时退回自排。
  **它为什么不当默认**：上限就是地图作者。作者没用心、或图太复杂自己放弃的区，
  它只能照着那份原图排，观感一样差；这种情况 Sunset 也救不了，不是引擎能修的。
  三条硬规矩，改它之前先读：
  1. **方位违反不许增加**（`_Cost.bad` 硬约束）。去掉这条，搜索会为了少一条穿房线
     把房间挪到门背后，`quad` 掉 8 分；
  2. **目标权重必须保持字典序**（`W_OV` 1e9 > `W_THRU` 1e6 > `W_CROSS` 1e5 > `W_D2` 1）。
     第一版按 1e4/1e3/1 排，`d2` 总和动辄 10⁵，反过来盖住穿房，等于在优化「排得紧」；
  3. **多起点要带止损线**（穿房至少降 10% 且方位不变差才换排法），否则整张图会被
     换一套排法去省一条线。
  它**不改任何既有数据结构**，仍可整段摘掉：摘 `config` 的选项、`__init__` 的分支、
  前端一个 `<option>`，再删文件（清单见 CHANGELOG §10）。对照表用
  `python build/check_regmap_exp.py`（同时打 `quad` 和穿房/交叉/方位两张表）。
- **方位由门位合成，不读地图矩形**：`engine_zq._pair_dir` 拿两端出口各自落在哪面墙来定
  「谁在谁的哪一侧」。两端互证就用它；冲突时**多条证据链投票**（通道 1.0 / 有效区 0.7 /
  摄像机 0.5 / 贴边 0.4），同票比 `dist`（门到那面墙的格数）。⚠️ 别改回「比 `t`」——
  `t` 是门在墙上的**位置比**（0 = 靠这面墙的左/上端），跟"门开在哪面墙"没关系，
  全库 1063 条冲突边用它只判对 42.4%，投票是 64.2%（W-08 实测）。
- **对齐阶段不顶开重叠**（`align_pass(push=0)`，可用 `align_push=1` 退回旧行为）：
  旧流程每放一间就用「最小穿透轴」把它推出去，推的方向跟父子关系无关，推错就钉死了。
  关掉之后重叠由 ②力松弛 / ③去重叠 两段统一收，实测全库重叠仍为 0、未解线仍为 0，
  `quad<80%` 的区从 12 个降到 10 个。改这里的**必须重跑 `check_regmap_doorpolarity`**
  （它新加了「抽样区零重叠、零未解」这条守卫）。
- `doorrule.map_side` 的 `map_rect` **y 朝上**（不是"与屏幕同向"）。只影响 `legacy` 引擎
  （`dir_source=map` 时按它定方位）与 `warn/disagree` 诊断；`check_regmap_doorpolarity`
  会用 `map_<reg>.txt` 的世界坐标守住这条（抽样 545 对，一致率 ≥60%，翻回去只剩 54.7%）。
- `config.PARAMS` 里有几个**没人读**的项，别照着描述去调：`order_fix` / `order_min_dy` /
  `order_rounds`（V1.15 起「地图序修复」整段已删，参数还留着）、`fit_rounds` / `sep_iters`
  （只有 `legacy` 引擎用，`zq` 走自己的 `zq_iters`）。真要用调参判优劣，用
  `build/check_regmap_shape.py` 的前后对照，不要信面板上的滑块。
- 大区域冷启动要 5–7 秒，所以有 `#geo-hold` 占位与「正在算布局…」。
- **大门**（`GATE_*`）是真节点，但不进完成度的分子分母。它的地形 txt 在 `world/gates/`，
  候选目录 = 本区各层的 `roomsDirs` / `worldDirs` / `path` 推出的 gates 目录，
  **再加一份全库 gates 索引**（`model.global_gate_dirs`，首次 0.4 s 后缓存）——
  因为门资产可能由**不是本区来源**的模组提供，甚至官方本体提供。少了这一份，
  CL / DSL / GU 这类区域的官方门会被误判成「缺 txt」，地图上凭空少画 24 座（W-07 实测）。
  只有门用这份索引：普通房间用它会让 7411 间房各扫 84 个目录，全库扫描从 184 s 涨到 380 s。

### 3.5 房间实机渲染（改之前必读）

#### 八步管线

| 步 | 做什么 | 函数 |
|---|---|---|
| 1 | 定位房间 `.txt` | `room_geo.find_file()` |
| 2 | 读摄像机、水面高度、`WaterFront` | `_parse_cameras()` / `_room_header()` |
| 3 | 解码并拼接 `_N.png` | `_stitch()`（`crop` 时只解码相交的摄像机） |
| 4–5 | 逐像素解 `LevelTexture` 并着色 | `_shade()` |
| 6 | 叠水面 | `_water()` |
| 7 | 补摄像机拍不到的空洞 | `_fill_void()` |
| 8 | 编码 PNG | `encode_png()` |

**三条隐规则**

1. `_sample_maps()` 是「输出像素 → 源像素」的唯一映射表，`_shade` / `_water` / `_fill_void`
   必须共用它。自己写 `int(oy * 20 / px)` 在 px 不能整除 20 时会错开 1–2 行。
2. `room_geo.load()` 的 `cells` 是**行优先** `cells[y * w + x]`。写成 `cells[x * h + y]`
   就是整幅地形上下镜像 —— 这个 bug 曾让 838 间房出现空洞。
3. `crop` 只裁输出，画布仍是整间尺寸；`_fill_void` 这时按**摄像机矩形**判断覆盖，
   不能再信 `canvas.covered`（被跳过的机没有像素，会把半间房当成空洞）。

#### 缓存键与版本

```python
key = (room_path, st_mtime_ns, st_size, layer_id, slugcat.lower(), px, fit, sky, water)
```

- 键里带 `slugcat`：同一间房在不同角色下可能不同，去掉会串图；
- 键里带 `fit`：不同屏幕密度算出的密度不同，去掉会拿到低清图；
- 磁盘名 `房间__角色__px__fit.png`，旁边一个 `.json` 存校验信息；
- **`CACHE_VER`（`core/room_cache.py`）是唯一总开关**：改了任何影响像素的东西（着色、水面、空洞、剪裁）
  都必须 `+1`，否则旧图继续命中，表现是「改了没效果」；
- `crop` **不进缓存**：裁块只进进程内存（`rmLiveHiCache`，最多 6 张）。

#### 前端状态

| 状态 | 含义 |
|---|---|
| `rmLive` | 当前房间整图（`{ok,img,w,h,px}` 或 `{ok:false}`） |
| `rmLiveCache` / `rmLiveOrder` / `rmLiveBytes` | L1 整图，12 张 / 48 MB 双限额 |
| `rmLiveHi` / `rmLiveHiCache` | 放大后的高密度裁块，最多 6 张，**不落盘**（无字节上限，靠张数兜底） |
| `rmLiveSeq` / `rmLiveHiSeq` | 请求代号，回包不符就丢（防串图） |

铁律：`openRoomCard()` 里**绝不 await** 渲染；位图只在地形层；失败只降级成角标，不弹窗。

#### 性能基线

| 场景 | 期望 |
|---|---|
| L1 命中 | ~0 ms |
| L2 命中 | 1.4–2.1 ms |
| 冷渲染 48 tile | 0.4–1 s |
| 冷渲染 196 tile | 4–5.6 s |
| B 档裁块（70×40 格 @ 20 px） | ~1.4 s |

### 3.6 打开模组文件夹（W-01 / W-11）

地图页工具栏：「区域拓扑 | 设置 | **打开模组文件夹** | 导出 PNG」。

**以模组为单位，不以区域为单位**：一个模组常带多个区域，人检查文件时的单位是模组目录；
`region_data/<CODE>.json` 只是本程序的导入缓存，不是模组。同一模组下的多个区域打开同一目录是**正确行为**。

**四级回退**（顺序有意义）：

| 级 | 来源 | 发布包里是否有效 |
|---|---|---|
| 1 | 启用层的 `source.path` / `modRoot`，再向**上剥到包根** | ❌ 被 `strip_local_paths` 抹空 |
| 2 | `source.packId` → `steamapps/workshop/content/312520/<id>` | ⚠️ packId 不会被抹，但**当前全是空的** |
| 3 | `config.importDirs` 末项（上次导入目录） | ✅ |
| 4 | `official_world` 的 Steam 探测 → 游戏根目录 | ✅ |

包根推导（`_mod_root_of()`）的三条规则：

```
…/StreamingAssets/world/cc            → …/StreamingAssets/world   （官版本体，world 就是"那一包"，停住）
…/mods/moreslugcats/world/cc          → …/mods/moreslugcats       （DLC）
…/312520/3314072844/modify/world/CC   → …/312520/3314072844       （工坊模组）
```

**多来源时先弹浮窗**：一个区域常被多个来源同时改写（本机实测 GW 有 11 层、CC 有 8 层），
只回第一个目录必然点错。所以 `mod_dirs` 返回候选清单，浮窗逐条列出
（名称 / 类型标签 / 贡献房间数 / 目录末两段），房间数最多的标强调色。

分类**按路径**，不看 `source.kind`：Downpour 在磁盘上就在 `StreamingAssets/mods/` 下，
导入器记成 `local_mod`，但它是官方 DLC。

**安全边界**：`open_mod_dir(code, key)` 只认后端解析出来的 key，页面**永远传不了路径**，
否则就成了「任意目录打开器」。伪造 key 会被拒。

> **已知缺口**：模组层的 `packId` 全是空（本机 249 / 249）。`path` 又会随脱敏清空，所以
> **发布包用户能看到清单但打不开目录**。修法是在 `mod_importer` 里由 `modRoot`（`…/312520/<id>`）
> 反推 `packId`，升 `SCHEMA` 后全量重导 —— 已排进可达性那一步（A-02）一起做。

---

## 4. 改代码的纪律

### 4.1 行尾与编码

**仓库的行尾是混的，没有全局统一 —— 只有一个规矩：不要顺手统一，保持你正在改的那个文件原样。**

| 范围 | HEAD 里的现状 | 说明 |
|---|---|---|
| `core/*.py`、`main.py`、多数 `build/*.py` | **LF** | 占多数（72 / 86 个 py） |
| `build/check_map.py`、`build/_release_smoke.py`、`*.bat`、`CHANGELOG.md` | **CRLF** | 少数，但都是关键文件 |
| `README.md`、`CHANGELOG.md` | **CRLF** | |
| `DEVELOPMENT.md`、`build/_*.md` | **LF** | 本文就是 LF |
| `*.bat` | **CRLF + GBK** | 必须，见 §1.3 |
| `region_data/*.json` | LF | 由 `json.dump` 写出 |

**为什么要强调这条**：把 LF 文件"顺手转成 CRLF"，`git diff` 会从几行炸成整文件
（`git diff --stat` 里那行数字突然等于文件总行数，就是这个）。曾有一次把
`build/check_export.py`（404 行）整文件改写，只为改 4 行断言。

改完自检 —— 纯 CRLF 时两个数相等，纯 LF 时 CRLF 为 0：

```bash
python -c "
for f in ['core/bridge.py','build/check_map.py','CHANGELOG.md','DEVELOPMENT.md']:
    b=open(f,'rb').read(); print('%-22s CRLF %-5d LF %-5d' % (f,b.count(b'\r\n'),b.count(b'\n')))"
```

再看一眼 diff 规模，数字明显大于你的改动量就是碰上这个了：

```bash
git diff --stat
```

> 新文件怎么选：`.py` 跟同目录多数派（`core/`、`build/` 都是 LF 居多）；
> 新增的 `.md` 跟相近的那份（`DEVELOPMENT.md` / `BASELINE.md` 是 LF）。
> 别为了"看起来整齐"去批量转 —— 那才是把 diff 搞脏的原因。

### 4.2 `save_config` 是 merge，不是覆盖

```python
paths.save_config({"ui": {"exportDir": "D:/x"}})   # 只改这一个键，其它键保留
```

后果：**你删不掉一个键** —— 传 `{"ui": {"exportDir": ""}}` 只会把它设成空串，缺的键还会被
`DEFAULT_UI` 补回来。回归脚本临时改配置后必须**按原值写回**，不能靠「不传」来还原。

### 4.3 只读边界

| 对象 | 行为 |
|---|---|
| 存档 | 只读打开，无写回路径 |
| 模组目录 | 只读；不写、不改名、不改权限 |
| 游戏安装目录 | 只读：`world_*.txt` / `map_image_*.txt` / `map_*.png` / `displayname.txt` |
| 模组 `plugins/*.dll` | **不加载、不执行** |
| 底图 PNG | 只记录路径，不复制（地图已改矢量绘制） |
| 写入范围 | 仅 `region_data/`（含 `_roomcache/`）与 `config.json` |

可自证：导入前后对模组目录做「路径 + 大小 + mtime」快照比对，应完全一致。

### 4.4 加一个 RPC 的三步

1. `core/bridge.py` 加方法，**参数只有一个**，返回 `dict` 且带 `ok` 字段；
2. 前端 `bridgeCall('名字', arg)`，失败路径要有中文提示（不要 `alert`）；
3. `build/check_*.py` 加断言 —— 有副作用的入口（开窗口 / 弹资源管理器）要单独拆一个「只解析」方法，
   否则回归没法自动跑（见 §2.3）。

### 4.5 不要碰的三件事

1. **`__rwTest` 的签名**（57 个钩子，37 个脚本依赖）；
2. **缩放只改 `viewBox`**；
3. **`CACHE_VER` 忘了加** —— 改了像素相关逻辑就必须 `+1`。

### 4.6 窗口尺寸：不做窄屏适配

`min_size = (1120, 720)`，默认 1480×1040。**这是一条产品决定，不是遗漏**：

- 不要往 CSS 里加 `@media (max-width: …)` 断点来"照顾窄窗口"。v1.3.3 W-02 已经把
  历史上那两个 880px 断点删干净了（它们在 `min_size` 之下，永远触发不了，留着只会让人以为还有一套窄布局要维护）。
- 现在唯一的媒体查询是 `prefers-reduced-motion`（无障碍），那个要保留。
- 加按钮、加列时按 1120px 宽估算是否挤爆，**不要**靠折行或横向滚动兜底。
- `min_size` 本身别调 —— 它只是防误拖到不可用，不属于"窄屏适配"。

---

## 5. 回归清单（37 个脚本）

全部在 `build/`，都是「开真实 WebView2 或纯命令行 → 打印 `✅ / ❌` → 末行 OK / FAIL」。
**没有 CI**，全靠手动跑，所以每次改完至少跑自己那块 + `check_map`。

### 5.1 核心页面

| 脚本 | 验什么 | 需要窗口 |
|---|---|---|
| `check_ui.py` | 外观配色 / 译名 / 合计时长 / 表格自适应 | ✅ |
| `check_score.py` | 业力 / 分数 / 击杀环形图 / 各战役统计 | ✅ |
| `check_sources.py` | 来源 chips、点亮 / 熄灭、区域数据弹窗 | ✅ |
| `check_variant.py` | 角色变体 / 条件房间 / Markdown 导出 | ✅ |
| `check_names.py` | 区域名三级回退 + 译名覆盖模组区域 | ✅ |
| `check_dup_sources.py` | 等价来源折叠（`folded` / `userSet`） | ❌ |

### 5.2 地图与区域

| 脚本 | 验什么 | 需要窗口 |
|---|---|---|
| `check_map.py` | 区域地图 + 房间清单 + 区域页总览（**改动必跑**） | ✅ |
| `check_map_sources.py` | 地图页来源开关 + 减少闪烁 | ✅ |
| `check_graph.py` | 房间关系图（力导向 / 播放 / 拖拽 / 缩放） | ✅ |
| `check_gate_map.py` | 全库扫一遍：每区在「白猫 + 默认筛选」下大门能否贴上；**门账恒等式**（声明 = 图中 + 无连线 + 缺 txt）+ 缺口分类写 `build/_shots/gate_gaps.json`（`--list` 逐条打印，约 3 分钟） | ❌ |
| `check_reach.py` | 角色可达：房间级排除与完成度口径 | ❌ |
| `check_gw_conditional.py` | schema 5 条件改写：GW 三战役下 13 条改写边真的连上、官方房号无悬空、无孤立房（门另算）、主块 ≥ 60、改写只对 Artificer/Spear 生效（**改条件改写的解析/应用必跑**） | ✅（hidden） |
| `check_reach_closure.py` | A-03 已探索闭包：守恒 / 空种子 / 全量种子 / 单调性 / 纯函数 / 邻接全缺 / **跨区进入补种子**（**改闭包或邻接必跑**） | ✅（hidden） |
| `check_map_unreach.py` | A-07 不可达显示（P2 口径）：默认**不进布局**（逐个房号都不在 SVG 里）/ 点开重排后排回图上（尺寸 >0、opacity 1）/ 关回去再拿掉 + **「图上 N 间」正好差这些** + 完成度 pct 不动 + 定位自动开开关 + 空栏不出现（**改 `hide` 筛选、`openMap` 装配或 `markDim` 必跑**） | ✅（hidden） |
| `check_denom.py` | A-09 分母口径：结构性孤岛不进分母（GW 84 / PV 35 / SE 72），但**房间本身还在**（GW 89 间全量、5 间带 `structural`）+ 走过的房间一间不被吞 + **前后端房号逐一对拍** + `pct == visited/total` + 宽松不标角色类 + 剧情正则前后端逐字一致（**改分母或改角色规则必跑**） | ✅（hidden） |
| `check_archive_ui.py` | A-09 归档 + P2 重排：归档房默认**不在 SVG 里**、开勾选后**节点数正好多 5**且连线变多、收回又消失 + 「只勾设置不放」/「只开按钮也不放」 + 表头百分比不随勾选变 + 标签顺序 5 项 + 「其他房间」栏只列别的角色的房 + GW 的 `世界线不存在` 分组 + **来回切完成度 pct 不动**（**改侧栏标签、归档开关或 markDim 计数必跑**） | ✅（hidden） |

### 5.3 区域地图引擎（`regmap`）

| 脚本 | 验什么 |
|---|---|
| `check_regmap_shape.py` | 「尺子」：布局 vs 游戏自己的房间位置 |
| `check_regmap_exp.py` | 实验引擎对照：`quad` 与「穿房 / 交叉 / 方位违反」两张表一起打（`--variants` 加跑开关组合） |
| `check_release_leak.py` | 发版前泄露扫描：包内本机路径 / 运行残留 / 设备名（红＝必清，黄＝人工看），`--zip` 直接扫发布物 |
| `check_regmap_parity.py` | 工具侧 `core.regmap` 与 demo 逐位一致 |
| `check_regmap_doors.py` | 门位真值：`map_*.txt` 的 Connection 与出口格对账 |
| `check_regmap_doorpolarity.py` | 门位 y 方向（出口落墙 / 物件落空气 / 两端互逆）+ **`map_rect` 上下极性** + **抽样区零重叠零未解**（门禁，8 个抽样区） |
| `check_regmap_anno.py` | 标注层：子区域色与子区域名 |
| `check_regmap_colors.py` | 区域配色（取色 / 派生 / 分组建） |
| `check_regmap_color.py` | 单房间上色自检：出 PNG 供肉眼对数，`--verify` 给逐类召回/精度（零外部依赖） |
| `check_regmap_bars.py` | 杆子 / 管道绘制 |
| `check_regmap_seam.py` | 接缝审计（量化后相邻块是否对齐） |
| `check_regmap_filter.py` | 来源筛选 + 条件房间（只看装进来哪些房间） |
| `check_regmap_fx.py` | 特效层（后端几何 + 房间卡像素） |
| `check_regmap_svg.py` | 导出 SVG + 画廊页（命令行看观感） |
| `check_regmap_page.py` | 把地图页拼成静态 HTML 截图 |
| `check_regmap_look.py` | 整区观感图（按截图配色 + 贝塞尔连线） |
| `check_regmap_tune.py` | 连线调参面板 |
| `check_regmap_mem.py` | 内存与返回 JSON 体积上限 |

**三个脚本要用冻结 demo（不随仓库分发）**：`check_regmap_parity.py`（逐位对拍）、
`check_regmap_look.py`（借 demo 的 PNG 编码与画法）、`check_regmap_shape.py --shots`（出基线图）。
路径一律从环境变量取，没设就跳过或直接提示退出：

```bash
RW_DEMO_DIR=/path/to/2026-11-19-23-55-46 python build/check_regmap_parity.py UW
```

**别把本机路径写回代码里**：换台机器就是一条死路径，而且 `git` 会把 `C:\Users\...`、
`D:\<某个盘>\...` 一起提交出去。发版前用 `check_release_leak.py` 扫一遍包，
提交前可以顺手 `grep -raE "[A-Za-z]:\\\\" build/*.py` 自查。

### 5.4 房间与渲染

| 脚本 | 验什么 | 需要窗口 |
|---|---|---|
| `check_room.py` | 房间布局卡（含像素级抽样对账、B 档裁块、缓存清理） | ✅ |
| `check_render.py` | 实机渲染内核（CLI，含内容级断言） | ❌ |
| `check_room_beam.py` | 杆子画法 A/B 对比 | ❌ |
| `check_export.py` | 导出：SVG / PNG / 拓扑高清图 / `exportDir` 记忆 | ✅ |

### 5.5 打包

| 脚本 | 验什么 |
|---|---|
| `verify_release.py` | 发布目录能独立工作（含 `GATE_SU_DS karma=[4,2]` 这类真实取值） |
| `_release_smoke.py` | 真启动 exe，验窗口与配色数 |

### 5.6 跑之前的四条经验

1. **单实例**：同时跑两个会抢 `_roomcache` 与 `config.json`。
2. **时序偶发**：`check_room` 偶发 1–2 项红，失败项每次都不同（区域级缓存删除、实机渲染超时）。
   先清 `_roomcache`、确认没有残留进程，再复跑，别急着重构。
3. **`_release_smoke.py` 会被批量删除保护拦住**：它开头 `rmtree(build/_release_smoke)`（274 个文件）。
   绕法：先把那个目录**改名移走**让它「不存在」，再跑。
4. **有些脚本不是门禁，是工具**：`check_regmap_color` / `check_regmap_svg` / `check_regmap_page` /
   `check_regmap_look` / `shot_theme` 一律 `exit 0`，只产出图给人看。别指望它们变红，
   要看结论就读它打印的数字（例：`--verify` 的召回/精度）。
   **同一个脚本里也可能混着两种**：`check_score` 只有分数口径、统计页、标签数、概览遗物这几条
   走 `fails`（非空即 `exit 1`），击杀环形图那些只是打印。加断言或判读之前，先读脚本开头
   那段说明——现在每个脚本都写明了「哪些会自动判红」。

---

## 6. 行为基线（改算法的人必须用）

重构 / 改口径时，真正的风险不是「写不出来」，而是「写出来了但某处数字悄悄变了」。
`build/baseline.py` 就是这道闸。

```bash
python build/baseline.py             # 校验；漂移 exit 1
python build/baseline.py --update    # 确认是有意的变更后重写快照
python build/baseline.py --only maps # 只跑一节
```

### 6.1 四件套

| 节 | 记什么 | 怎么判 |
|---|---|---|
| 数值 | 24 个战役 × 232 个区域条目，严格 + 宽松各一份，含 `food/survives/deaths/quits/minutes/killScore` 等中间量 | 逐字段比，浮点留 1e-6 |
| 契约 | `__rwTest` 57 个钩子的存在性 / 类型 / 形参个数 | 完全对齐（文档见 `BASELINE.md`） |
| 指纹 | 16 个固定区域的房间 / 门 / 门框 / 连线 / 子区域标注 | 五个数全等 |
| 口径 | 抽样区域在两档口径下的房间集合 | 四条与 `U` 无关的恒等式 |

外加一道**来源门禁**：快照里记了 `enabledSources`，与本次不一致就直说「来源启用状态变了」并跳过数值比对
（来源是用户数据，不是代码回归）。

### 6.2 三条纪律

1. **先钉死上下文**：`openMap` 的房间集合取决于**当前选中的战役**（变体区换个战役就是另一套房间）。
   `baselinePin` 负责把战役、口径、标注开关固定住。没有它，同一条命令两次采出不同结果。
2. **不要用 `--update` 来「让它绿」**。该 update 的情况：改了口径、换了存档、增减了导入的模组、
   有意改了钩子签名。其它情况一律当回归查。
3. **指纹依赖本机的 `region_data`**。基线是「这台机器这一刻」的切片，跨机器比对先 `--update`。

---

## 7. 发版流程

`<NAME>` = `RwSaveTool-v<版本>-win64-<日期>`，由 `VERSION` 推出（`make_release` / `verify_release`
都自己算，不用改脚本）。**先把旧目录改名挪走** —— 重打不能落在被运行过的旧目录上。

```bash
# 1) 目录版
.venv/Scripts/python.exe build/build_exe.py --out=release/<NAME>

# 2) 扁平化：<out>/RwSaveTool/* 上移到 <out>/ 根，删掉空目录
#    最终顶层只有三样：RwSaveTool.exe / _internal/ / region_data/

# 3) 单文件版
.venv/Scripts/python.exe build/build_exe.py --onefile --out=release/_onefile_tmp
#    改名放进包根：_onefile_tmp/RwSaveTool单文件.exe → <pkg>/RwSaveTool-onefile.exe

# 4) 抹掉区域数据里的本机绝对路径（不能省）
.venv/Scripts/python.exe build/strip_local_paths.py --target release/<NAME>/region_data --dry-run
.venv/Scripts/python.exe build/strip_local_paths.py --target release/<NAME>/region_data
.venv/Scripts/python.exe build/strip_local_paths.py --target release/<NAME>/region_data --check   # 必须 0

# 5) 卫生检查
#    包根无 config.json、无 _roomcache；
#    _internal/ui/dist/index.html 存在，且 grep "collectHTML|MK_ART" 为 0（否则是旧缓存）

# 6) 随包文本 + 校验清单 + zip
.venv/Scripts/python.exe build/make_release.py

# 7) 校验
.venv/Scripts/python.exe build/verify_release.py     # 期望 RELEASE VERIFY OK
.venv/Scripts/python.exe build/_release_smoke.py     # 期望 SMOKE OK
```

### 7.1 为什么第 4 步不能省

`region_data/*.json` 记着导入时的绝对路径：Steam 库位置、创意工坊 `312520/<id>`、
`worldDirs` / `roomsDirs` / `map.imagePath`。v1.3.2 实测**全包 3,296 处、117 个文件**。
发到公网等于把本机目录结构一起发出去，而且对别人完全没用（换机器必然失效）。

脚本把字符串换成空串、列表里删元素，JSON 结构不动；程序遇到空路径按「底图 / 房间卡不可用，请重新导入」
降级（`room_geometry` 返回 `no_file`，不崩），房间清单与完成度照常。

> 副作用：发布包里不再指向任何真实目录，**作者自己**解压后也要重新导入一次才有底图和房间卡。

### 7.2 两个必踩的坑

1. **`make_release.py` 的包名是从 `VERSION` 推的**，直接指向 `release/<NAME>`。
   如果那个目录已经被运行过（里面有 `config.json`、`_roomcache/`），重压就会把脏文件带进包。
   → 重打前先把旧目录 `mv` 走（保留作对照，别删）。
2. **`_release_smoke.py` 开头会 `rmtree`**，会被主机的批量删除保护拦住，表现为几百毫秒退出、什么都不打印。
   → 先把 `build/_release_smoke` 改名移走（见 §5.6）。

### 7.3 发版后

- 校验 `CHECKSUMS.txt` 与 zip 的 sha256 一致；
- Release 正文若引用过 MD5，要同步改（替换资产会清掉下载计数，但 URL 不变）；
- 资产替换后抽一次 zip 内部核对：`region_data/CC.json` 里 `sortware` 命中数应为 0。

---

## 8. 已知限制

1. 不写回存档（缺 SALT，无法重算 MD5）。
2. 模组区域无中文名时按三级回退显示（内置表 → 数据原名 → 代码），可在 `region_data/_overrides.json` 手填 `nameZh`。
3. 底图不随工具走：模组卸载后该区域「地图」不可用，但清单与完成度照常。
4. 房间级点位，不做房间内精确坐标。
5. **角色变体依赖变体地图**：有 `map_image_<reg>-<变体>.txt` 时按该变体清单走，没有就用普通清单。
   变体房间的庇护所 / 大门标记继承自同名普通房间，变体独有房间可能显示为「非庇护所」。
6. **剧情条件房间不判定**：`{!PostBathScene}Watcher` 这类只标注不剔除。
7. **回响只能到区域级**：`GHOSTS` 只记「哪张图有几个回响」，没有房间坐标。
8. 未导入数据的区域只能显示「已访房间数」，百分比显示 `—`。
9. **「来源未知」房间不进分母**：存档里去过、但没有已导入来源认领的房间只做标注。
   所以分母是**已导入范围**的完整度，不是整台机器的全量。
10. **仅地图来源不参与分母**（带角色变体的例外）：它们缺庇护所 / 大门标记，也不保证完整。
11. 官方源依赖本机安装：换机器 / 挪目录后需重新「导入游戏原版数据」。
12. **分数是估算**：`食物 + 雨眠×10 − 死亡×3 − 退出×3 − 存活分钟 + Σ(击杀×剧情分值)`，
    再 ×（通行证数+1），圣徒额外 ×1.35。不含神经元 / 珍珠 / 飞升 / 遇见迭代器（存档无字段）。界面一律加 `≈`。
13. **未收录生物按 0 分**：模组生物一律如此，击杀页页脚显示「N 种未收录」。
14. **业力 0 基转 1 基**：界面对 `KARMA` / `KARMACAP` 各 +1 并夹在 1–10；原始值留在 `karmaRaw`。
15. **Top N 是全局配置**：换角色时按该角色物种数夹取，越界值不写回。
16. **实机图的空洞是补出来的**：`_fill_void` 只补「完全没有像素」的区域，放大 200% 以上能看出差异。
17. **水面是直线**：整幅半透明笼罩，只随 `WaveAmplitude` 摆 ±几 px，不做折射与动画。
18. **实机图清晰度受素材上限**：相机 1400×800 覆盖 70×40 tile，即 20 px/tile 封顶。
19. **实机图依赖本机素材**：调色板 / 噪声缺失时只能画矢量，不显示「实机」开关。
20. **变体连接差异未支持**：变体只存房间矩形，连接回主层借（见 §3.3）。
21. **发布包里打开模组文件夹可能点不动**：`packId` 全空（见 §3.6）。

---

## 9. 数字从哪来（别抄本文）

本文**故意不放**「White 分数是多少」「官方导入多少区域」这类快照数字 —— 它们随存档、随导入的模组、
随机器变化，抄进文档第二天就是错的。要数字请现场取：

| 想知道 | 命令 |
|---|---|
| 分数 / 完成度 / 房间数（全 24 战役） | `python build/baseline.py`，或读 `build/baseline/baseline.json` |
| 区域数 / 层数 / 去重房间数 | 见下方脚本 |
| 回归有多少项 | 跑对应脚本，末行会打 `N/M` |
| RPC 有几个 | `grep -c "^    def [a-z]" core/bridge.py` |

```bash
# 区域数据规模
python -c "
import json,glob,os
fs=[f for f in glob.glob('region_data/*.json') if not os.path.basename(f).startswith('_')]
codes=set(); L=0; rooms=set()
for f in fs:
    d=json.load(open(f,encoding='utf-8')); codes.add(d['code'])
    for lay in d.get('layers') or []:
        L+=1; rooms|={(d['code'],r['name'].upper()) for r in lay.get('rooms') or []}
print('文件',len(fs),'代码',len(codes),'层',L,'去重房间',len(rooms))"
```

**唯一可以当常量抄的**（改版才会变，改了就要同步改这段）：

| 常量 | 值 | 位置 |
|---|---|---|
| 区域数据 schema | `5` | `core/region_store.py:44` |
| 来源注册表 schema | `1` | `core/sources.py:24` |
| 实机图缓存版本 | `4` | `core/room_cache.py:38` |
| 配置版本 | `2` | `paths.DEFAULT_CONFIG` |
| 标签页 | 4（概览 / 区域 / 统计 / 其他） | `web/src/components/shell/TabBar.vue` |
| `__rwTest` 钩子 | 57 | `web/src/compat/rwTest.js` |
| 回归脚本 | 38 | `build/check*.py` |
| 内置区域对照 | 100 条 | `data/region_map.json` |
| 剧情分值表 | 95 种（wiki 59 / community 27 / unknown 9） | `data/creature_score.json` |
