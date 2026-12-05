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
 * @param {Array}  [payload.items] 省略则不动（P2 编辑器暂不写文本框）
 */
export function editmapPut(code, slugcat, payload) {
  return call('editmap_put', code, slugcat || '', payload || {})
}

/* 丢掉本机对这一区的全部人工编辑（回到随包层 / 算法排布）。不可撤销。 */
export function editmapDrop(code, slugcat) {
  return call('editmap_drop', code, slugcat || '')
}
