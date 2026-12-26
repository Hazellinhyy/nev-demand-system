import { createRouter, createWebHashHistory, type RouteLocationNormalized } from 'vue-router'
import {
  Activity,
  BarChart3,
  BookOpenCheck,
  ChartNoAxesCombined,
  Database,
  FileCheck2,
  FileStack,
  Gauge,
  GitCompareArrows,
  History,
  LayoutDashboard,
  Layers,
  ListChecks,
  Users,
} from '@lucide/vue'
import { useSession } from '../stores/session'

export interface Section {
  path: string
  title: string
  /** 顶部栏显示的一级模块名称。 */
  group: string
  /** 页面标题下方的一句话说明。 */
  desc: string
  icon: typeof Gauge
  access?: 'admin' | 'analyst' | 'user'
  component: () => Promise<unknown>
}

export const sections: Section[] = [
  {
    path: '/',
    title: '市场总览',
    group: '市场洞察',
    desc: '按车系月销量观察样本市场，销量用于近似衡量需求',
    icon: LayoutDashboard,
    component: () => import('../views/Overview.vue'),
  },
  {
    path: '/analysis',
    title: '市场分析',
    group: '市场洞察',
    desc: '按月份、车型、厂商、品牌和能源类型分析销量、份额与同比环比',
    icon: BarChart3,
    component: () => import('../views/Analysis.vue'),
  },
  {
    path: '/forecast',
    title: '需求预测',
    group: '预测与研究',
    desc: '选择车型、查看历史销量、设定周期与算法后生成未来销量预测',
    icon: ChartNoAxesCombined,
    access: 'analyst',
    component: () => import('../views/Forecast.vue'),
  },
  {
    path: '/compare',
    title: '模型评估与比较',
    group: '预测与研究',
    desc: '在相同的训练期与测试期比较误差，查看回测曲线并保存实验',
    icon: GitCompareArrows,
    access: 'analyst',
    component: () => import('../views/Compare.vue'),
  },
  {
    path: '/research',
    title: '专题研究',
    group: '预测与研究',
    desc: '对照原始档案，比较多车型销量、动力电池需求和实验指标',
    icon: BookOpenCheck,
    access: 'analyst',
    component: () => import('../views/Research.vue'),
  },
  {
    path: '/reports',
    title: '报告中心',
    group: '数据管理与报告',
    desc: '查看、导出和重跑已保存的实验与预测报告',
    icon: FileStack,
    access: 'user',
    component: () => import('../views/Reports.vue'),
  },
  {
    path: '/quality',
    title: '数据质量',
    group: '数据管理与报告',
    desc: '销量样本的覆盖、完整性与待核验记录',
    icon: ListChecks,
    component: () => import('../views/Quality.vue'),
  },
  {
    path: '/datasets',
    title: '数据资产',
    group: '数据管理与报告',
    desc: '上传、审核和管理用于分析的销量与配置数据',
    icon: Database,
    access: 'analyst',
    component: () => import('../views/Datasets.vue'),
  },
  // 以下为管理后台：日常分析不显示这些菜单，权限由各接口独立校验。
  {
    path: '/versions',
    title: '数据版本',
    group: '数据管理',
    desc: '查看版本差异、数据来源与配置核验结果',
    icon: Layers,
    access: 'admin',
    component: () => import('../views/DataManagement.vue'),
  },
  {
    path: '/governance',
    title: '数据治理',
    group: '数据管理',
    desc: '历史核验批次、修订记录与治理流程',
    icon: FileCheck2,
    access: 'admin',
    component: () => import('../views/DataManagement.vue'),
  },
  {
    path: '/history',
    title: '历史核验',
    group: '数据管理',
    desc: '历史销量核验报告与原始材料',
    icon: History,
    access: 'admin',
    component: () => import('../views/Updates.vue'),
  },
  {
    path: '/updates',
    title: '数据采集任务',
    group: '任务与权限',
    desc: '采集计划、任务执行、停止、重试与续跑',
    icon: Activity,
    access: 'admin',
    component: () => import('../views/Updates.vue'),
  },
  {
    path: '/users',
    title: '用户与审计',
    group: '任务与权限',
    desc: '账号、角色、启停状态与操作审计',
    icon: Users,
    access: 'admin',
    component: () => import('../views/Users.vue'),
  },
]

// 分析员在前台管理自己的数据集，管理员在后台审核全部数据资产。权限由各接口独立校验。
export function inBackOffice(path: string, admin: boolean) {
  return admin && (path === '/datasets' || sections.some((s) => s.path === path && s.access === 'admin'))
}

export function allowed(access: unknown) {
  if (!access) return true
  const session = useSession()
  if (access === 'admin') return session.admin
  if (access === 'analyst') return session.analyst
  return access === 'user' && session.signedIn
}

export const router = createRouter({
  history: createWebHashHistory(),
  scrollBehavior: (to, from, saved) => saved ?? (to.path !== from.path ? { top: 0 } : false),
  routes: [
    ...sections.map(({ path, component, title, group, desc, access }) => ({
      path,
      component,
      meta: { title, group, desc, access },
    })),
    {
      path: '/vehicle',
      meta: { title: '车型详情', group: '市场洞察', desc: '按月核对销量、同口径市场份额及车系排名' },
      component: () => import('../views/Vehicle.vue'),
    },
    { path: '/overview', redirect: '/' },
    { path: '/admin', redirect: '/versions' },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

// 只保留本次登录前请求的站内业务参数，不接受任意跳转地址。
function destination(to: RouteLocationNormalized) {
  const {
    path,
    query: { id, vehicle, q, algorithm, horizon, digest, energy, from },
  } = to
  const query: Record<string, string> = {}
  if (path === '/reports' && typeof id === 'string' && /^[1-9]\d{0,17}$/.test(id)) query.id = id
  if (
    ['/compare', '/forecast'].includes(path) &&
    typeof vehicle === 'string' &&
    vehicle.trim().length <= 100
  )
    query.vehicle = vehicle.trim()
  if (
    ['/compare', '/forecast'].includes(path) &&
    typeof horizon === 'string' &&
    ['1', '3', '6', '12'].includes(horizon)
  )
    query.horizon = horizon
  if (path === '/forecast' && typeof algorithm === 'string' && algorithm.trim().length <= 40)
    query.algorithm = algorithm.trim()
  // 登录流程不能丢掉比较页带来的版本和能源限制。
  if (path === '/forecast' && query.algorithm && query.vehicle) {
    if (typeof digest === 'string' && /^[a-f0-9]{64}$/.test(digest)) query.digest = digest
    if (typeof energy === 'string' && energy.length <= 40) query.energy = energy
    if (from === 'rolling') query.from = from
  }
  if (path === '/updates' && typeof q === 'string' && q.trim() && q.trim().length <= 60)
    query.q = q.trim()
  return { path, query }
}

function explain(access: unknown) {
  const required = access === 'admin' ? '管理员' : '分析员或管理员'
  useSession().notify(
    '此页需要' + required + '权限。你可以浏览市场数据，或前往报告中心查看可用报告。',
    'error',
  )
}

export function continueAfterLogin() {
  const session = useSession()
  const target = session.destination
  if (!target || !session.signedIn) return
  session.destination = undefined
  const entry = sections.find((item) => item.path === target.path)
  if (entry && allowed(entry.access)) return router.replace(target)
  explain(entry?.access)
}

router.beforeEach(async (to, from) => {
  const session = useSession()
  // 首次加载已在 bootstrap 恢复过身份。切换受限页面时重新核实权限。
  if (from.matched.length && to.meta.access && to.path !== from.path) await session.restore()
  if (allowed(to.meta.access)) return
  if (!session.user) {
    session.destination = destination(to)
    session.authOpen = true
  } else if (session.user.must_change_password) {
    session.destination = destination(to)
    session.authOpen = true
  } else {
    explain(to.meta.access)
  }
  return from.matched.length && allowed(from.meta.access) ? false : '/'
})

router.afterEach((to, _from, failure) => {
  if (!failure) document.title = to.meta.title + ' · NEV Intelligence'
})
