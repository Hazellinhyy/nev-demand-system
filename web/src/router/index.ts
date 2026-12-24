import { createRouter, createWebHashHistory } from 'vue-router'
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
    group: '数据与系统',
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
  return !!session.user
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

router.beforeEach((to) => {
  if (!allowed(to.meta.access)) {
    const session = useSession()
    if (!session.user) session.authOpen = true
    else session.notify('当前账号没有此页的使用权限', 'error')
    return '/'
  }
})

router.afterEach((to) => {
  document.title = to.meta.title + ' · NEV Intelligence'
})
