/* 存档解析器的加载器 —— 对应旧界面的 parseSaveMain / WORKER_GLUE / runParse。
 *
 * 解析器本体在 assets/parse-save.js，用 `?raw` 引入（当字符串，不当模块）。
 * 这条链路 P0 已实测通过：内联源码 → new Function（主线程兜底）→ Blob URL Worker（首选）。
 *
 * 为什么保留 Worker：12 MB 存档在主线程解析会卡死界面，且旧实现有"Worker 失败即降级"
 * 的分支（某些 WebView 环境禁 Blob Worker）。降级路径必须继续存在。
 */

import PARSER_SRC from '../assets/parse-save.js?raw'

/* 与旧实现逐字一致：Worker 里只做三件事——解析、上报进度、回传结果或错误。 */
const WORKER_GLUE = `
self.onmessage = function(e){
  try{
    var res = parseSave(e.data.raw, function(stage, pct, detail){
      self.postMessage({ type:'progress', stage:stage, pct:pct, detail:detail||'' });
    });
    self.postMessage({ type:'done', result:res });
  }catch(err){
    self.postMessage({ type:'error', message:(err && err.message) || String(err), stack:(err && err.stack) || '' });
  }
};
`

let mainThreadParse = null

/* 主线程兜底：只在 Worker 不可用时调用，结果缓存起来避免重复编译。 */
function getMainThreadParse() {
  if (!mainThreadParse) {
    mainThreadParse = new Function(PARSER_SRC + '\nreturn parseSave;')()
  }
  return mainThreadParse
}

/**
 * 解析存档文本。
 *
 * @param {string} raw            存档全文（UTF-8 文本；前端用 readAsText 读的就是它）
 * @param {object} handlers
 * @param {(stage:string,pct:number,detail:string)=>void} [handlers.onProgress]
 * @param {(result:object)=>void} [handlers.onDone]
 * @param {(message:string,stack:string)=>void} [handlers.onError]
 * @param {(reason:string)=>void} [handlers.onFallback]   Worker 启动失败时告知调用方
 * @returns {{ cancel: () => void }}
 */
export function parseSaveAsync(raw, handlers = {}) {
  const { onProgress, onDone, onError, onFallback } = handlers
  let worker = null
  let cancelled = false
  let token = 0

  const runFallback = (reason) => {
    if (cancelled) return
    if (worker) { worker.terminate(); worker = null }
    if (onFallback) onFallback(reason)
    // 让出一帧再跑，否则"正在降级"的提示来不及画出来
    setTimeout(() => {
      if (cancelled) return
      try {
        const parse = getMainThreadParse()
        const res = parse(raw, (stage, pct, detail) => {
          if (!cancelled && onProgress) onProgress(stage, pct, detail || '')
        })
        if (!cancelled && onDone) onDone(res)
      } catch (err) {
        if (!cancelled && onError) onError((err && err.message) || String(err), (err && err.stack) || '')
      }
    }, 0)
  }

  try {
    const blob = new Blob([PARSER_SRC + WORKER_GLUE], { type: 'text/javascript' })
    const url = URL.createObjectURL(blob)
    worker = new Worker(url)
    // Worker 拿到源码后就可以撤掉 Blob URL，避免内存泄漏
    worker.onmessage = (e) => {
      const m = e.data || {}
      if (m.type === 'progress') {
        if (!cancelled && onProgress) onProgress(m.stage, m.pct, m.detail || '')
      } else if (m.type === 'done') {
        worker.terminate(); worker = null
        URL.revokeObjectURL(url)
        if (!cancelled && onDone) onDone(m.result)
      } else if (m.type === 'error') {
        worker.terminate(); worker = null
        URL.revokeObjectURL(url)
        if (!cancelled && onError) onError(m.message, m.stack)
      }
    }
    worker.onerror = () => {
      URL.revokeObjectURL(url)
      runFallback('后台线程不可用，改用主线程解析')
    }
    token++
    worker.postMessage({ raw })
  } catch (err) {
    runFallback('后台线程不可用，改用主线程解析')
  }

  return {
    cancel() {
      cancelled = true
      token++
      if (worker) { worker.terminate(); worker = null }
    }
  }
}
