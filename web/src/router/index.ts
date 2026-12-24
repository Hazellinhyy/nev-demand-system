import { createRouter, createWebHashHistory, type RouteLocationNormalized } from 'vue-router'
import {
  Activity,
  BarChart3,
  BookOpenCheck,
  ChartNoAxesCombined,
  Database,
  FileStack,
  Gauge,
  GitCompareArrows,
  History,
  ListChecks,
  Users,
} from '@lucide/vue'
import { useSession } from '../stores/session'

export const sections = [
  {
    path: '/',
    title: '市场总览',
    group: '市场洞察',
    icon: Gauge,
    component: () => import('../views/Market.vue'),
  },
  {
    path: '/analysis',
    title: '市场分析',
    group: '市场洞察',
    icon: BarChart3,
    component: () => import('../views/Market.vue'),
  },
  {
    path: '/quality',
    title: '数据质量',
    group: '市场洞察',
    icon: ListChecks,
    component: () => import('../views/Quality.vue'),
  },
  {
    path: '/forecast',
    title: '销量预测',
    group: '预测与实验',
    icon: ChartNoAxesCombined,
    access: 'analyst',
    component: () => import('../views/Prediction.vue'),
  },
  {
    path: '/compare',
    title: '多模型对比',
    group: '预测与实验',
    icon: GitCompareArrows,
    access: 'analyst',
    component: () => import('../views/Prediction.vue'),
  },
  {
    path: '/research',
    title: '教师数据与需求预测',
    group: '预测与实验',
    icon: BookOpenCheck,
    access: 'analyst',
    component: () => import('../views/Research.vue'),
  },
  {
    path: '/reports',
    title: '报告中心',
    group: '预测与实验',
    icon: FileStack,
    access: 'user',
    component: () => import('../views/Reports.vue'),
  },
  {
    path: '/datasets',
    title: '数据资产',
    group: '数据与系统',
    icon: Database,
    access: 'analyst',
    component: () => import('../views/Datasets.vue'),
  },
  {
    path: '/updates',
    title: '任务与运行监控',
    group: '数据与系统',
    icon: Activity,
    access: 'admin',
    component: () => import('../views/Updates.vue'),
  },
  {
    path: '/history',
    title: '历史年款核验',
    group: '数据与系统',
    icon: History,
    access: 'admin',
    component: () => import('../views/Updates.vue'),
  },
  {
    path: '/users',
    title: '用户与权限',
    group: '系统管理',
    icon: Users,
    access: 'admin',
    component: () => import('../views/Users.vue'),
  },
]

export function allowed(access: unknown) {
  if (!access) return true
  const session = useSession()
  if (access === 'admin') return session.admin
  if (access === 'analyst') return session.analyst
  return access === 'user' && session.signedIn
}

export const router = createRouter({
  history: createWebHashHistory(),
  scrollBehavior: () => ({ top: 0 }),
  routes: [
    ...sections.map(({ path, component, title, group, access }) => ({
      path,
      component,
      meta: { title, group, access },
    })),
    { path: '/overview', redirect: '/' },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

// 只保留本次登录前请求的站内业务参数，不接受任意跳转地址。
function destination(to: RouteLocationNormalized) {
  const {
    path,
    query: { id, vehicle, q },
  } = to
  const query: Record<string, string> = {}
  if (path === '/reports' && typeof id === 'string' && /^[1-9]\d{0,17}$/.test(id)) query.id = id
  if (
    ['/compare', '/forecast'].includes(path) &&
    typeof vehicle === 'string' &&
    vehicle.trim().length <= 100
  )
    query.vehicle = vehicle.trim()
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
