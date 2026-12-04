/* 房间相关 RPC 的薄封装。49 个 RPC 里与房间卡有关的 6 个。
 *
 * 全部走 `api/bridge.js` 的 `call`（统一错误处理与"没桥"的兜底）。
 * `room_render` 是**同步长调用**（冷渲染 0.4–3.7 s），调用方绝不能 await 在开卡路径上：
 * 旧实现也是「发出去就不管」，回包靠序号作废。
 */

import { call } from './bridge.js'

export function roomGeometry(code, room, layerId) {
  return call('room_geometry', code, room, layerId || null)
}

export function roomRenderInfo(code) {
  return call('room_render_info', code)
}

/* fit：位图密度按**设备像素**算（卡片最宽 1400 CSS px，dpr=1.5 时要 2100 设备像素）。
 * crop：放大后补细节的视口裁块 [tx0, ty0, tx1, ty1]（tile）。
 * px：裁块密度；整图时传 0，让后端自己按素材上限算。 */
export function roomRender(code, room, layerId, slugcat, fit, crop, px) {
  return call('room_render', code, room, layerId || null, slugcat || '', fit || 1400,
    crop || null, px || 0)
}

export function roomPrefetch(code, rooms, layerId, slugcat, fit) {
  return call('room_prefetch', code, rooms || [], layerId || null, slugcat || '', fit || 1400)
}

export function roomCacheInfo() {
  return call('room_cache_info')
}

export function roomCacheClear() {
  return call('room_cache_clear')
}
