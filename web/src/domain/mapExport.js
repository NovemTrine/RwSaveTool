/* 地图导出：SVG 文本 + PNG 光栅化。
 *
 * 两条链共用 `svgTextFor()`：PNG 是把导出的 SVG 丢进 <img> 再画进 canvas，
 * 所以「导出的 SVG」与「导出的 PNG」必然一致，也不会出现第二套画法走形
 * （这是 V1.20 那条"画一遍、导出再画一遍必然走形"的延长线）。
 *
 * SVG 里的颜色都是 `var(--rg-*)`，导出时把当前配色写成 `:root{…}` 塞进 `<style>`，
 * 独立文件双击打开就是页面上的样子（含子区域色、内部 `--rg-cg`、已探索框）。
 * 已探索是前端按存档打的 `seen` 类，克隆时天然带着，不用再传一份房间名单。
 */

/* 参与导出的 CSS 变量。顺序即写进 `:root{}` 的顺序。 */
const VAR_KEYS = [
  'sheet', 'air', 'solid', 'c', 'b', 'p', 'x', 'd', 'k', 's',
  'link', 'door', 'seen', 'water', 'acid', 'sand', 'anno'
]

export const PNG_MAX_PX = 24e6

export function svgTextFor(svgEl, wrapEl, W, H, forPng) {
  if (!svgEl) return ''
  const clone = svgEl.cloneNode(true)
  /* 导出的视口是整张图，不是当前缩放；宽高给像素值，双击打开就是 1:1 */
  clone.setAttribute('viewBox', '0 0 ' + W + ' ' + H)
  clone.setAttribute('width', W)
  clone.setAttribute('height', H)
  clone.removeAttribute('style') /* 页面上可能残留 transform，别带进文件 */
  clone.removeAttribute('data-w')
  clone.removeAttribute('data-h')
  /* 只服务交互的东西：透明命中层（放大 2 倍后能占一半条目）、临时高亮与压暗 */
  const hits = clone.querySelectorAll('.hit')
  for (let i = 0; i < hits.length; i++) hits[i].parentNode.removeChild(hits[i])
  const rooms = clone.querySelectorAll('.rm')
  for (let i = 0; i < rooms.length; i++) {
    rooms[i].classList.remove('dim')
    rooms[i].classList.remove('focus')
  }

  const cs = getComputedStyle(wrapEl)
  let decl = ''
  VAR_KEYS.forEach((k) => {
    const v = cs.getPropertyValue('--rg-' + k).trim()
    if (v) decl += '--rg-' + k + ':' + v + ';'
  })

  const st = clone.querySelector('style')
  if (st) {
    let css = st.textContent
    /* 光栅化到 2× 时 `vector-effect:non-scaling-stroke` 会让框线仍是 1.2 px——
       相对整张图就细了一半。PNG 走这一支时去掉它，让线宽跟着缩放。 */
    if (forPng) css = css.split('vector-effect:non-scaling-stroke').join('')
    st.textContent = ':root{' + decl + '}' + css
  }
  const text = new XMLSerializer().serializeToString(clone)
  return '<?xml version="1.0" encoding="UTF-8"?>\n' + text + '\n'
}

export function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader()
    fr.onload = () => resolve(String(fr.result || ''))
    fr.onerror = () => reject(fr.error || new Error('read_failed'))
    fr.readAsDataURL(blob)
  })
}

/**
 * 把导出的 SVG 光栅化成 PNG。
 *
 * `scale` 默认 2×；像素总数封顶 24 MP —— 大区域 2× 也够（GW 2400×1905 → 4800×3810），
 * 真遇到极长的区域自动降到能放下的倍率，不至于把内存打爆。
 *
 * @returns {Promise<{ok:boolean, w?:number, h?:number, bytes?:number, blob?:Blob, sample?:string, error?:string}>}
 */
export function pngFromSvg(text, W, H, scale, sheet, opts) {
  const o = opts || {}
  return new Promise((resolve) => {
    if (!text) {
      resolve({ ok: false, error: 'no_svg' })
      return
    }
    const img = new Image()
    img.onload = () => {
      const k = Math.max(0.25, Math.min(scale || 2, Math.sqrt(PNG_MAX_PX / Math.max(1, W * H))))
      const cw = Math.max(1, Math.round(W * k))
      const ch = Math.max(1, Math.round(H * k))
      const cv = document.createElement('canvas')
      cv.width = cw
      cv.height = ch
      const ctx = cv.getContext('2d')
      /* 先铺底色：SVG 的 background 是 CSS 背景，有的光栅器不画它 */
      ctx.fillStyle = sheet || '#3D4448'
      ctx.fillRect(0, 0, cw, ch)
      ctx.drawImage(img, 0, 0, cw, ch)
      if (!cv.toBlob) {
        resolve({ ok: false, error: 'no_toblob' })
        return
      }
      cv.toBlob((blob) => {
        if (!blob) {
          resolve({ ok: false, error: 'empty_blob' })
          return
        }
        const info = { ok: true, w: cw, h: ch, bytes: blob.size, scale: k, blob }
        if (!o.sample) {
          resolve(info)
          return
        }
        /* 给回归脚本一张小样（480 px 宽）：解出 PNG 数非底色像素，证明不是白图 */
        const sw = Math.min(480, cw)
        const sh = Math.max(1, Math.round(ch * sw / cw))
        const sc = document.createElement('canvas')
        sc.width = sw
        sc.height = sh
        sc.getContext('2d').drawImage(cv, 0, 0, sw, sh)
        info.sample = sc.toDataURL('image/png')
        resolve(info)
      }, 'image/png')
    }
    img.onerror = () => resolve({ ok: false, error: 'decode_failed' })
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(text)
  })
}

/* 导出文件名：`GW_重力_地图_map`（中文名里的路径非法字符剔掉）。 */
export function mapBaseName(code, rd) {
  const zh = String((rd && (rd.zh || rd.nameZh)) || '').trim()
  return code + (zh ? '_' + zh.replace(/[\\/:*?"<>|\s]/g, '') : '') + '_map'
}
