/* 原生桥封装 —— 对应旧界面的 hasBridge() / bridgeCall()。
 *
 * 语义必须与旧实现一致，因为 49 个 RPC 的返回值（含 ok/error 约定）是前后端唯一契约：
 *   · 没有桥（浏览器里直接打开）→ 抛 NATIVE_UNAVAILABLE，调用方据此降级为只读拖放模式；
 *   · 桥方法的返回值可能是同步值，也可能是 Promise（pywebview 6 两种都可能给）；
 *   · 桥方法的异常要原样抛出去，不要包一层 "调用失败" —— 上层靠 error.message 分支。
 *
 * 与旧实现的唯一差别是 **ready() 的时序处理**：
 * 旧代码只监听 `pywebviewready` 事件（11522 行），如果 Vue 挂载晚于事件派发就永远收不到。
 * 这里改成"先查一次、没就绪再监听"，两条路都走。
 */

export const NATIVE_UNAVAILABLE = 'NATIVE_UNAVAILABLE'

export function hasBridge() {
  return !!(window.pywebview && window.pywebview.api)
}

/* 桥就绪回调。已经就绪时同步调用（不影响调用方的时序假设）。 */
export function onBridgeReady(cb) {
  if (hasBridge()) {
    cb()
    return () => {}
  }
  const handler = () => cb()
  window.addEventListener('pywebviewready', handler, { once: true })
  return () => window.removeEventListener('pywebviewready', handler)
}

/* 等桥就绪（Promise 版）。给"启动时必须先拿配置"这类场景用。
 * timeoutMs 只兜底"事件永不到达"（例如在普通浏览器里），不是给单次 RPC 用的。 */
export function bridgeReady(timeoutMs = 3000) {
  if (hasBridge()) return Promise.resolve(true)
  return new Promise((resolve) => {
    let done = false
    const finish = (ok) => {
      if (done) return
      done = true
      window.removeEventListener('pywebviewready', onReady)
      resolve(ok)
    }
    const onReady = () => finish(true)
    window.addEventListener('pywebviewready', onReady, { once: true })
    if (timeoutMs > 0) setTimeout(() => finish(hasBridge()), timeoutMs)
  })
}

function toPromise(value) {
  if (value && typeof value.then === 'function') return value
  return Promise.resolve(value)
}

/* 调一个桥方法。
 * 注意：**默认不设超时**。旧实现也没有，而 `import_mod_path` / `regmap_svg` 这类
 * 全库扫描可能合法地跑上两分钟；加一个通用超时只会把正常操作判成失败。 */
export function call(name, ...args) {
  if (!hasBridge()) return Promise.reject(new Error(NATIVE_UNAVAILABLE))
  const api = window.pywebview.api
  const fn = api[name]
  if (typeof fn !== 'function') {
    return Promise.reject(new Error(`RPC_NOT_FOUND:${name}`))
  }
  try {
    return toPromise(fn.apply(api, args))
  } catch (err) {
    return Promise.reject(err)
  }
}

/* 带超时的调用：只给"明确知道不该久等"的只读查询用。 */
export function callWithTimeout(name, args = [], ms = 8000) {
  return new Promise((resolve, reject) => {
    let settled = false
    const timer = setTimeout(() => {
      if (settled) return
      settled = true
      reject(new Error(`RPC_TIMEOUT:${name}`))
    }, ms)
    call(name, ...args).then(
      (v) => { if (!settled) { settled = true; clearTimeout(timer); resolve(v) } },
      (e) => { if (!settled) { settled = true; clearTimeout(timer); reject(e) } }
    )
  })
}

/* 统一取 error 文案：桥返回 {ok:false,error}、抛 Error、返回字符串三种都要兼容。 */
export function errorText(err) {
  if (!err) return '未知错误'
  if (typeof err === 'string') return err
  if (err.message === NATIVE_UNAVAILABLE) return '当前不在桌面程序中运行，原生功能不可用'
  return err.message || String(err)
}

/* 结果解包：后端统一返回 {ok, error, ...}。失败时抛，成功时把整个对象给调用方
 * （不要只返回 data —— 很多 RPC 的 ok 之外还有 stats/updated 之类的附加信息）。 */
export function unwrap(res, fallback = '操作失败') {
  if (!res || res.ok === false) {
    throw new Error((res && res.error) || fallback)
  }
  return res
}
