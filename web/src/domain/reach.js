/* 可达性层 —— 全区连接图与已探索闭包。
 *
 * 逐字平移自 ui/rw_gui.html（v1.3.4）。函数体内部那个「唯一真源」的约定必须继续遵守：
 * 拓扑图与可达性闭包都从 regionGraph() 取节点与边，不许再各建一套。
 * 两份实现漂移过一次（visited 语义、structural 过滤位置、跨区种子），
 * 出现过"拓扑图连得上、地图说走不到"。
 *
 * 纯函数：不读 state、不改入参。同一个 (graph, visited, crossRegions, selfCode) 必得同一结果。
 */

/* 门名里的区域码：GATE_GW_PA → ['GW','PA']；GATE_4B_AB → ['4B','AB']。
   只用来回答「这扇门的对端区域这一局去过没有」，不推断连通、不改数据、不猜方向。 */
export function gatePeers(name) {
  var p = String(name || '').toUpperCase().split('_')
  if (p[0] !== 'GATE' || p.length < 3) return []
  return p.slice(1)
}

/* 全区连接图：**唯一真源**。
 *
 * 两条硬规定：
 *   · **不过滤 `structural`**。图回答"这个世界有哪些房间、怎么连"；哪些该藏是显示层的事
 *     —— 拓扑图渲染前自己滤（PV 45 间里 10 间剧情房不进拓扑，但区域地图必须还在）。
 *   · **边对称化去重**。管道双向，但数据里 A 列了 B、B 没列 A 确实存在（原版个别房间 +
 *     模组补丁都见过）；只沿有向边走会把连通区判成孤岛（CC 实测 57 间只能到 39 间）。
 *
 * 节点按房号排序：同一份数据每次得到同一张图，布局与回归都靠这个确定性。
 * 注意 `names` 的排序是「默认字典序」，不要换成 localeCompare —— 后者在中文/数字混排下
 * 与 V8 默认序不同，会让 16 张地图指纹一起变。 */
export function regionGraph(sets) {
  var names = Object.keys((sets && sets.names) || {}).sort()
  var n = names.length, i
  var idx = {}, nodes = []
  for (i = 0; i < n; i++) {
    var nm = names[i]
    idx[nm] = i
    nodes.push({
      name: nm, i: i,
      gate: !!(sets.gates && sets.gates[nm]),
      shelter: !!(sets.shelters && sets.shelters[nm]),
      sub: (sets.subs && sets.subs[nm]) || '',
      coord: (sets.coords && sets.coords[nm]) || null,
      structural: (sets.structural && sets.structural[nm]) || ''
    })
  }
  var edges = [], seen = {}, dangling = 0
  var adj = new Array(n)
  for (i = 0; i < n; i++) adj[i] = []
  for (i = 0; i < n; i++) {
    var a = names[i]
    var list = (sets.nbr && sets.nbr[a]) || []
    for (var j = 0; j < list.length; j++) {
      var k = idx[list[j]]
      if (k == null) { dangling++; continue } /* 邻居在筛选外（别的区 / 被剔掉的房） */
      if (k === i) continue
      var lo = i < k ? i : k, hi = i < k ? k : i, key = lo + ':' + hi
      if (seen[key]) continue
      seen[key] = 1
      edges.push([lo, hi])
      adj[lo].push(hi)
      adj[hi].push(lo)
    }
  }
  return {
    names: names, idx: idx, nodes: nodes, edges: edges, adj: adj,
    stats: {
      rooms: n, edges: edges.length, dangling: dangling,
      isolated: nodes.filter(function (x) { return !adj[x.i].length }).length,
      gates: nodes.filter(function (x) { return x.gate }).length,
      shelters: nodes.filter(function (x) { return x.shelter }).length
    }
  }
}

/* A-03 闭包：从「这一局走过的房间」出发，在 regionGraph() 那张图上泛洪，给出三态。
   这里**只做种子与 BFS**，不再自己建图 —— 建图只允许有一个地方（上面那个函数）。
 *
 * A-03 已探索闭包：把「没去过的房间」分成两拨。
 *   · 可达但没去 —— 从已探索的任一房间沿邻接能走到，玩家还能去；
 *   · 不可达     —— 这一局永远走不到，别再回去找了。
 *
 * 为什么从「已探索」出发而不是从出生点：地图文件里没有出生点，那套逻辑在 .dll 里，
 * 工具读不到（交接文档 §7「明确不做」第一条）。
 *
 * 输入必须是 applyConditional() 处理过的 sets —— 分母已经在里面，
 * 条件房间 / 角色专属 / 手动排除都已经剔掉，闭包不该再把它们算进来。
 *
 * 四条不变量（破了就会误伤，任何改动都要先过这四条）：
 *   1. 空种子（整区一间都没去过）→ 不过滤，全部算可达。绝不能整区灰掉。
 *   2. 只在 names 内泛洪。分母之外的房间不能当桥梁，否则被筛掉的房间会把两片图连起来。
 *   3. 单调性：已探索只增不减 → 可达集只增不减 → 不可达集只减不增。
 *      今天能到、明天不能到 = 用户直接不信这个功能。
 *   4. 纯函数：不读 state、不改入参。
 *
 * crossRegions / selfCode 是第 ④ 类修复（跨区进入未建模）：
 *   - 某扇门 G 的**对端区域**这一局去过（crossRegions 里有点），说明玩家可能是从
 *     那边穿门走进来的 → 把 G 也算起点（只补起点，不补边，可达性仍由图决定）；
 *   - selfCode 用来把「本区自己」从对端候选里剔掉：本区必然去过，不剔的话
 *     本区每扇门都会被当成跨区入口，等于把过滤取消掉。 */
export function reachClosure(graph, visited, crossRegions, selfCode) {
  if (!graph || !graph.names) return null
  var names = graph.names, total = names.length
  var seeds = [], seed = {}
  var i

  /* 种子 = 存档已访问 ∩ 本区房间集。不在集合里的名字不能当种子：
     它可能是别的区域的房间（存档是全战役全区域的），也可能是被条件筛选剔掉的。 */
  ;(visited || []).forEach(function (name) {
    var k = String(name).toUpperCase()
    if (graph.idx[k] != null && !seed[k]) { seed[k] = 1; seeds.push(k) }
  })

  /* 邻接整个缺失的区域（实测 BUFF / DMD / XW 三个）：没有图可跑。
     这时泛洪走不出第一步，会把除种子外的房间全判"不可达"——纯误伤。
     按"不过滤"返回，与现状一致（全部算可达但没去）。 */
  if (!graph.edges.length) {
    return {
      mode: 'no-graph', reason: 'no-neighbors',
      seeds: seeds.length, total: total, reachable: total,
      reachableUnvisited: total - seeds.length, unreachable: 0,
      unreachableRooms: [], reachableUnvisitedRooms: []
    }
  }

  var crossSeeds = []
  if (crossRegions && typeof crossRegions === 'object') {
    var own = String(selfCode || '').toUpperCase()
    names.forEach(function (k) {
      if (k.indexOf('GATE_') !== 0) return
      var gi = graph.idx[k]
      if (gi == null || !graph.adj[gi].length || seed[k]) return /* 孤儿门补了也没用 */
      var peers = gatePeers(k), hit = ''
      for (var j = 0; j < peers.length; j++) {
        var p = peers[j]
        if (p === own || !crossRegions[p]) continue /* 剔掉本区，只认对端 */
        hit = p; break
      }
      if (!hit) return
      seed[k] = 1
      seeds.push(k)
      crossSeeds.push(k + '<-' + hit)
    })
  }

  if (!seeds.length) {
    /* 整区没去过（或名字一个都对不上）：没有扩散起点，任何判断都是猜。
       按"全部可达"返回 —— 界面上等同于"不做过滤"，与现状一致。 */
    return {
      mode: 'no-seed', reason: 'seed-empty',
      seeds: 0, total: total, reachable: total,
      reachableUnvisited: total, unreachable: 0,
      unreachableRooms: [], reachableUnvisitedRooms: []
    }
  }

  /* 区内泛洪（BFS）。图很小（最大区 188 间），数组 + pop 足够。 */
  var reach = new Array(total), queue = []
  seeds.forEach(function (k) { var gi = graph.idx[k]; reach[gi] = 1; queue.push(gi) })
  while (queue.length) {
    var cur = queue.pop(), around = graph.adj[cur]
    for (i = 0; i < around.length; i++) {
      var nx = around[i]
      if (reach[nx]) continue
      reach[nx] = 1
      queue.push(nx)
    }
  }

  var unvisitedReach = [], unreachableRooms = [], reachCount = 0
  for (i = 0; i < total; i++) {
    var room = names[i]
    if (!reach[i]) { unreachableRooms.push(room); continue }
    reachCount++
    if (!seed[room]) unvisitedReach.push(room) /* 可达、但不是走过来的那批 = 还没去 */
  }
  unvisitedReach.sort()
  unreachableRooms.sort()

  return {
    mode: 'filtered', reason: '',
    seeds: seeds.length, total: total,
    /* 其中有多少个起点是「跨区进入」补的，补的是哪扇门 ← 哪个区（诊断用，A-08 复跑时看这个） */
    crossSeeds: crossSeeds.length, crossSeedRooms: crossSeeds,
    reachable: reachCount,
    reachableUnvisited: unvisitedReach.length,
    unreachable: unreachableRooms.length,
    unreachableRooms: unreachableRooms,
    reachableUnvisitedRooms: unvisitedReach
  }
}
