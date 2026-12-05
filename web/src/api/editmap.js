/* 区域地图人工编辑（P2）的桥接封装 —— 三个调用，语义都很窄。
 *
 * 三条必须记住的约定：
 *
 * 1. **只写用户层**。`editmap_put` 落的是 `region_data/_editmaps/<CODE>.json`（本机可写），
 *    随包层 `data/editmaps/` 是随仓库分发的资产，改它得走 PR，不由界面写。
 *
 * 2. **只带改动过的房间**。用户层是**增量**层；整份覆盖会把随包层的条目复制一份到
 *    用户层，之后随包层更新就再也透不过来（用户层赢）。单间「还原」用 `null`。
 *
 * 2b. **编辑期间写草稿，不写正式文件**（P3）。`<CODE>.draft.json` 存的是补丁的累积，
 *    退出时 `commitDraft`（写正式）或 `dropDraft`（丢弃）。这样"手一抖改乱了精校地图"
 *    只要退出时选"不保存"就完全回到原样。
 *
 * 3. **几何仍然走 `regmap_*`**。编辑器要拖房间，得同时要两样：
 *    `editmap_get` 回答"人工数据是什么"，`regmap_map` 回答"房间在哪、多大"。
 *    两个调用各自吃缓存，别合并。
 */

import { call } from './bridge.js'

/* 编辑器读：合并后的编辑数据 + 文件来源 + 房间集指纹 + 房间是否存在（orphans）。 */
export function editmapGet(code, slugcat) {
  return call('editmap_get', code, slugcat || '')
}

/**
 * 保存（增量）。
 *
 * @param {object} payload
 * @param {object} payload.rooms  `{房号: {x, y} | {hidden: true|false} | null}`
 *                                `null` = 删掉本机对这间房的改动（回到算法/随包层）
 * @param {number} [payload.grid] 吸附网格步长（布局单位）
 * @param {object} [payload.items] 文字条目的**增量**（P3）：`{id: {...} | null}`，
 *                                 `null` = 删掉本机这条；省略则不动。
 *                                 也接受整份数组（脚本 / 导入用）。
 * @param {boolean} [draft]       `true` 写**草稿**（编辑器默认）：正式文件不动，
 *                                退出时由用户决定保存 / 不保存。
 */
export function editmapPut(code, slugcat, payload, draft) {
  return call('editmap_put', code, slugcat || '', payload || {}, !!draft)
}

/* 把草稿写进正式用户层，然后删掉草稿（"保存并退出"）。 */
export function editmapCommitDraft(code, slugcat) {
  return call('editmap_commit_draft', code, slugcat || '')
}

/* 丢掉草稿（"不保存，退出"）。正式文件不动。 */
export function editmapDropDraft(code, slugcat) {
  return call('editmap_drop_draft', code, slugcat || '')
}

/* 丢掉本机对这一区的全部人工编辑（回到随包层 / 算法排布）。不可撤销。 */
export function editmapDrop(code, slugcat) {
  return call('editmap_drop', code, slugcat || '')
}
