<script setup lang="ts">
import { ref, watch, computed, nextTick, onScopeDispose, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Sparkles,
  PanelTopOpen,
  PanelTopClose,
  Menu,
  X,
  LogOut,
  UserRound,
  KeyRound,
  CalendarDays,
  ChevronDown,
  PanelsTopLeft,
  Settings2,
  ArrowUpRight,
  ChartNoAxesCombined,
} from '@lucide/vue'
import { message } from '../api'
import { useSession, roleName } from '../stores/session'
import { versionTitle } from '../api/terms'
import { sections, allowed, inBackOffice } from '../router'
import Auth from '../components/Auth.vue'

defineOptions({ name: 'AppShell' })

const LocalAssistant = defineAsyncComponent(() => import('../components/LocalAssistant.vue'))
const assistantOpen = ref(false)
const session = useSession()
const route = useRoute()
const router = useRouter()
watch([() => route.fullPath, () => session.authOpen], () => (assistantOpen.value = false))
const collapsed = ref(localStorage.getItem('nev_compact_nav') === '1')
const drawer = ref(false)
const openButton = ref<HTMLButtonElement>()
const closeButton = ref<HTMLButtonElement>()
const navigation = ref<HTMLElement>()
const heading = ref<HTMLHeadingElement>()
const compact = window.matchMedia('(max-width: 1000px)')
function closeDrawer() {
  drawer.value = false
}
function onNavigationBlur(event: FocusEvent) {
  // 缩到窄屏时桌面导航会立即隐藏，浏览器默认把焦点退回文档。
  if (!event.relatedTarget && compact.matches && !drawer.value && !session.authOpen)
    openButton.value?.focus({ preventScroll: true })
}
function keepDrawerFocus(event: KeyboardEvent) {
  if (!drawer.value || !navigation.value) return
  const links = navigation.value.querySelectorAll<HTMLElement>('nav a[href], nav button')
  const last = links[links.length - 1]
  if (event.shiftKey && event.target === closeButton.value) {
    event.preventDefault()
    last?.focus()
  } else if (!event.shiftKey && event.target === last) {
    event.preventDefault()
    closeButton.value?.focus()
  }
}
function skipToContent() {
  heading.value?.scrollIntoView({ block: 'start' })
  heading.value?.focus({ preventScroll: true })
}
compact.addEventListener('change', closeDrawer)
onScopeDispose(() => compact.removeEventListener('change', closeDrawer))
watch(drawer, async (open) => {
  await nextTick()
  if (open !== drawer.value || session.authOpen) return
  if (open) closeButton.value?.focus()
  else if (compact.matches) openButton.value?.focus({ preventScroll: true })
  else navigation.value?.querySelector<HTMLAnchorElement>('a.router-link-active')?.focus()
})
const backOffice = computed(() => inBackOffice(route.path, session.admin))
// 访客也可以发现预测和报告，点击受限入口后由路由守卫保留目标并引导登录。
const visible = computed(() =>
  sections.filter(
    (s) =>
      (allowed(s.access) ||
        (!session.user && ['/forecast', '/compare', '/research', '/reports'].includes(s.path))) &&
      inBackOffice(s.path, session.admin) === backOffice.value,
  ),
)
const quickLogin = ref(false)
// 只记住从总览进入预测时已应用的公开筛选。账号变更、过期或撤权时清除。
let forecastOrigin: string | undefined
const preview = computed(() => !session.user && session.showcase)
function visitRestricted(path: string) {
  closeDrawer()
  void router.push(path)
}
async function startForecast() {
  if (quickLogin.value) return
  const target = {
    path: '/forecast',
    query: {
      vehicle:
        typeof route.query.vehicle === 'string' ? route.query.vehicle.trim().slice(0, 100) : undefined,
    },
  }
  if (!preview.value) return router.push(target)
  // 仅在用户主动点击体验时使用公开分析员账号，正常入口不代替用户登录。
  quickLogin.value = true
  const origin = route.fullPath
  try {
    await session.loginDemo('analyst')
    if (route.fullPath === origin && !session.authOpen) {
      await router.push(target)
      if (route.path === '/forecast') forecastOrigin = origin
    }
  } catch (error) {
    if (route.fullPath === origin && !session.user) {
      session.authNotice = '未能进入演示。' + message(error)
      await router.push(target)
    }
  } finally {
    quickLogin.value = false
  }
}
// 能源范围在首页和市场分析中并入页面筛选栏，预测与模型比较仍显示在标题行。
const inlineEnergy = computed(() => ['/', '/analysis'].includes(route.path))
const showEnergy = computed(() => inlineEnergy.value || ['/forecast', '/compare'].includes(route.path))
const showVersion = computed(
  () => showEnergy.value || ['/quality', '/research', '/vehicle', '/reports'].includes(route.path),
)
const description = computed(() => String(route.meta.desc || ''))

// 任务与历史页的汇总已经包含版本，直接从这两个页面进入时复用该响应。
watch(
  [() => route.path, () => session.version, () => session.user],
  () => {
    if (!session.versions && showVersion.value) void session.updateConfig()
  },
  { immediate: true },
)

// 已打开的报告和后台也要响应其他终端的权限变动。回到标签页时立即核对。
function checkPublication() {
  if (document.hidden) return
  void session.restore()
  if (showVersion.value) void session.updateConfig(undefined, true)
}
const publicationTimer = window.setInterval(checkPublication, 30000)
document.addEventListener('visibilitychange', checkPublication)
onScopeDispose(() => {
  window.clearInterval(publicationTimer)
  document.removeEventListener('visibilitychange', checkPublication)
})

watch(collapsed, (value) => localStorage.setItem('nev_compact_nav', value ? '1' : '0'))
watch(
  () => route.path,
  async () => {
    if (route.path !== '/forecast') forecastOrigin = undefined
    closeDrawer()
    await nextTick()
    // 仅在切换页面时移到正文，筛选与翻页改变查询参数时保留当前控件。
    if (!session.authOpen && !drawer.value) heading.value?.focus({ preventScroll: true })
  },
)
watch(
  () => session.user,
  () => {
    closeDrawer()
    if (!allowed(route.meta.access)) {
      if (session.authNotice) session.authOpen = true
      const returnToOverview = !session.user && !session.authNotice && forecastOrigin
      void router.replace(returnToOverview || '/')
    }
    forecastOrigin = undefined
  },
)
</script>

<template>
  <div class="shell" :class="{ collapsed, drawer, backOffice }" @keydown.esc="drawer = false">
    <button v-if="!drawer" type="button" class="skip-content" @click="skipToContent">
      跳至页面内容
    </button>
    <div v-if="drawer" aria-hidden="true" class="scrim" @click="closeDrawer"></div>
    <header class="topbar">
      <div class="topbar-inner">
        <div class="brand-cluster" :inert="drawer">
          <button
            ref="openButton"
            class="mobile icon"
            aria-label="打开导航"
            :aria-expanded="drawer"
            aria-controls="navigation"
            @click="drawer = true"
          >
            <Menu :size="21" />
          </button>
          <RouterLink
            class="brand"
            to="/"
            :aria-label="backOffice ? '从管理后台返回新能源车市首页' : '新能源车市首页'"
          >
            <img src="/nev.svg" alt="" width="36" height="36" />
            <b>{{ backOffice ? '管理后台' : '新能源车市' }}</b>
          </RouterLink>
        </div>
        <div
          ref="navigation"
          class="rail"
          id="navigation"
          aria-label="工作区导航"
          :role="drawer ? 'dialog' : 'group'"
          :aria-modal="drawer || undefined"
          @keydown.tab="keepDrawerFocus"
          @focusout="onNavigationBlur"
        >
          <div class="drawer-head mobile">
            <strong>{{ backOffice ? '管理后台' : '新能源车市' }}</strong>
            <button ref="closeButton" class="icon" aria-label="关闭导航" @click="closeDrawer">
              <X :size="20" />
            </button>
          </div>
          <nav aria-label="主导航">
            <template v-for="s in visible" :key="s.path">
              <RouterLink
                v-if="allowed(s.access)"
                :to="s.path"
                :title="s.title"
                :class="{ 'router-link-active': route.path === '/vehicle' && s.path === '/analysis' }"
                :aria-label="s.title"
                @click="closeDrawer"
              >
                <component :is="s.icon" :size="19" :stroke-width="1.8" />
                <span>{{ s.path === '/compare' ? '模型评估' : s.title }}</span>
              </RouterLink>
              <button
                v-else
                type="button"
                :title="s.title + ' · 登录后使用'"
                :aria-label="s.title"
                aria-haspopup="dialog"
                :disabled="quickLogin"
                @click="visitRestricted(s.path)"
              >
                <component :is="s.icon" :size="19" :stroke-width="1.8" />
                <span>{{ s.path === '/compare' ? '模型评估' : s.title }}</span>
              </button>
            </template>
          </nav>
          <button
            class="desktop icon nav-compact"
            :aria-label="collapsed ? '展开导航' : '折叠导航'"
            :aria-expanded="!collapsed"
            @click="collapsed = !collapsed"
            :title="collapsed ? '展开导航' : '折叠导航'"
          >
            <component :is="collapsed ? PanelTopOpen : PanelTopClose" :size="16" />
          </button>
        </div>
        <div class="account" :inert="drawer">
          <RouterLink
            v-if="session.admin"
            id="switchWorkspace"
            :to="backOffice ? '/' : '/admin'"
            :aria-label="backOffice ? '返回分析前台' : '进入管理后台'"
            class="switch-area"
          >
            <component :is="backOffice ? PanelsTopLeft : Settings2" :size="16" />
            <span>{{ backOffice ? '分析前台' : '管理后台' }}</span>
          </RouterLink>
          <template v-if="session.user">
            <div class="identity" :title="session.user.username">
              <b>{{ session.user.username }}</b><small>{{ roleName[session.user.role] }}</small>
            </div>
            <button
              class="icon"
              id="changePasswordBtn"
              title="修改密码"
              aria-label="修改密码"
              @click="session.authOpen = true"
            >
              <KeyRound :size="16" />
            </button>
            <button
              id="logoutBtn"
              :disabled="session.loggingOut"
              class="icon"
              title="退出登录"
              aria-label="退出登录"
              @click="session.logout"
            >
              <LogOut :size="17" />
            </button>
          </template>
          <template v-else>
            <span class="sr-only">游客浏览，可直接查看市场数据</span>
            <button
              id="openAuthBtn"
              :disabled="quickLogin"
              aria-haspopup="dialog"
              @click="session.authOpen = true"
            >
              <UserRound :size="16" />登录
            </button>
          </template>
        </div>
      </div>
    </header>
    <div class="workspace" :inert="drawer">
      <main>
        <p v-if="session.user?.must_change_password" class="notice password-reminder">
          首次登录需要修改密码。完成前只能浏览公开页面。
          <button class="link" @click="session.authOpen = true">立即修改</button>
        </p>
        <div class="section-head page-title">
          <div class="title-group">
            <h1 ref="heading" tabindex="-1">{{ route.meta.title }}</h1>
            <p v-if="description" class="page-desc">
              {{ route.path === '/' ? '以月度销量观察市场需求变化' : description }}
            </p>
          </div>
          <div class="page-actions">
            <button
              v-if="['/', '/analysis', '/forecast', '/vehicle'].includes(route.path)"
              id="askMarket"
              type="button"
              aria-haspopup="dialog"
              aria-label="车市 AI 助手"
              @click="assistantOpen = true"
            >
              <Sparkles :size="16" aria-hidden="true" /> AI<span>助手</span>
            </button>
            <label
              class="version"
              v-if="showVersion"
              :title="versionTitle(session.version) + ' · 切换数据截止月'"
            >
              <CalendarDays :size="16" aria-hidden="true" />
              <span>{{ session.version === 'baseline' ? '基准' : '截至' }}</span>
              <small>{{ session.cutoff || '读取中' }}</small>
              <ChevronDown :size="14" aria-hidden="true" />
              <select id="dataVersion" aria-label="数据版本" v-model="session.version">
                <option v-for="key in ['extended', 'baseline'] as const" :key="key" :value="key">
                  {{ versionTitle(key) }} · {{ session.versions?.[key] || '读取中' }}
                </option>
              </select>
            </label>
            <button
              v-if="route.path === '/' && (session.analyst || !session.user)"
              class="primary predict-now"
              id="startForecast"
              :title="preview ? '以临时演示分析员身份进入需求预测，停服前请导出报告' : '进入需求预测'"
              :disabled="quickLogin"
              @click="startForecast"
            >
              <ChartNoAxesCombined :size="17" />{{
                quickLogin ? '进入中…' : preview ? '体验预测' : '开始预测'
              }}
              <ArrowUpRight :size="15" />
            </button>
            <RouterLink
              v-else-if="route.path === '/' && session.signedIn"
              to="/reports"
              class="button primary"
            >
              查看报告 <ArrowUpRight :size="15" />
            </RouterLink>
            <select
              id="energyFilter"
              v-if="showEnergy && !inlineEnergy"
              v-model="session.energy"
              aria-label="能源类型"
            >
              <option v-for="t in session.filters.length ? session.filters : [session.energy]" :key="t">
                {{ t }}
              </option>
            </select>
          </div>
        </div>
        <p v-if="session.configError" class="error">
          版本信息读取失败 · {{ session.configError }}
          <button @click="session.updateConfig()">重试</button>
        </p>
        <RouterView
          v-if="allowed(route.meta.access)"
          :key="
            [
              route.path,
              route.path !== '/reports' && session.version,
              route.path !== '/reports' && showVersion && session.revision,
              session.user?.id,
              session.user?.role,
              session.user?.must_change_password,
              showEnergy && !inlineEnergy && session.energy,
            ].join('-')
          "
        />
        <footer class="site-note">
          <span>新能源汽车市场需求预测系统</span>
          <span v-if="session.showcase">临时演示 · 停服前请导出报告</span>
        </footer>
      </main>
    </div>
    <LocalAssistant v-if="assistantOpen" @close="assistantOpen = false" />
    <Auth v-if="session.authOpen" :key="session.user?.id" />
    <div v-if="session.toast" role="status" class="toast" :class="session.toast.kind">
      {{ session.toast.message }}
    </div>
  </div>
</template>

<style scoped>
.shell {
  min-height: 100dvh;
}
.skip-content {
  position: fixed;
  z-index: 50;
  top: 10px;
  left: 10px;
  transform: translateY(-160%);
}
.skip-content:focus {
  transform: none;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
h1 {
  scroll-margin-top: 88px;
}
h1:focus {
  outline: none;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background: #fff;
  border-bottom: 1px solid var(--line);
}
.topbar-inner,
.brand-cluster,
.brand,
.account,
.rail,
.rail nav,
.switch-area,
.page-actions {
  display: flex;
  align-items: center;
}
.topbar-inner {
  min-height: 70px;
  width: min(100%, 1480px);
  padding-inline: clamp(20px, 3.6vw, 56px);
  margin-inline: auto;
  justify-content: space-between;
  gap: clamp(16px, 2.3vw, 45px);
}
.brand {
  gap: 10px;
  white-space: nowrap;
  color: var(--ink);
  text-decoration: none;
}
.brand b {
  font-size: 19px;
  letter-spacing: -0.03em;
  font-weight: 740;
}
.rail {
  min-width: 0;
  gap: 10px;
}
.rail nav {
  gap: clamp(15px, 2vw, 37px);
}
.rail nav a,
.rail nav button {
  display: flex;
  align-items: center;
  gap: 8px;
  position: relative;
  height: 70px;
  color: #52617a;
  border: 0;
  border-radius: 0;
  background: none;
  white-space: nowrap;
  font-size: 14px;
  font-weight: 540;
  padding: 0;
}
.rail nav a:hover,
.rail nav button:hover,
.rail nav .router-link-active {
  text-decoration: none;
  color: var(--blue);
}
.rail nav .router-link-active {
  font-weight: 680;
}
.rail nav .router-link-active::after {
  content: '';
  position: absolute;
  inset: auto 5px 0;
  height: 3px;
  background: var(--blue);
  border-radius: 4px 4px 0 0;
}
.nav-compact {
  min-width: 28px;
}
.account {
  gap: 3px;
  white-space: nowrap;
}
#openAuthBtn {
  border: 1px solid #d6e0f5;
  min-height: 36px;
  padding: 7px 17px;
  color: #244aab;
  font-weight: 600;
  border-radius: 10px;
}
.switch-area {
  gap: 5px;
  color: var(--blue);
  font-size: 13px;
  font-weight: 600;
  padding-right: 12px;
  margin-right: 9px;
  border-right: 1px solid var(--line);
  min-height: 30px;
}
.identity {
  display: grid;
  gap: 2px;
  line-height: 1.3;
  padding-inline: 4px;
}
.identity b {
  font-size: 13px;
  max-width: 9em;
  overflow: hidden;
  text-overflow: ellipsis;
}
.identity small {
  font-size: 11px;
}
.title-group {
  display: flex;
  min-width: 0;
}
.page-actions {
  gap: 12px;
  flex-wrap: wrap;
}
.page-actions > select {
  width: min(172px, 43vw);
}
.version {
  position: relative;
  flex-direction: row;
  align-items: center;
  gap: 7px;
  min-height: 38px;
  padding: 6px 11px;
  font-size: 13px;
  font-weight: 500;
  color: #4d5d76;
  background: white;
  border: 1px solid #dce2ef;
  border-radius: 9px;
}
.version small {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.version select {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
}
.version:focus-within {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.version:hover {
  border-color: #9cb4f6;
}
#askMarket {
  border-radius: 9px;
  min-height: 38px;
  background: linear-gradient(105deg, #fff, #f1efff);
  color: #5141b1;
  border: 1px solid #d5d1f8;
  gap: 4px;
  font-weight: 600;
}
#askMarket:hover {
  border-color: #7667dc;
}
#askMarket svg {
  margin-right: 3px;
}
.predict-now {
  min-height: 38px;
  gap: 8px;
  border-radius: 9px;
}
.site-note {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 5px;
  margin-top: 30px;
  font-size: 12px;
  color: var(--muted);
}
@media (min-width: 1001px) {
  .shell:not(.collapsed) nav svg,
  .collapsed nav span {
    display: none;
  }
  .collapsed nav :is(a, button) {
    justify-content: center;
    width: 38px;
  }
  .collapsed nav {
    gap: 10px;
  }
}
@media (min-width: 1001px) and (max-width: 1249px) {
  .topbar-inner {
    gap: 13px;
    padding-inline: 18px;
  }
  .rail {
    gap: 4px;
  }
  .rail nav {
    gap: clamp(11px, 1.4vw, 18px);
  }
  .rail nav :is(a, button) {
    font-size: 13px;
  }
  .brand b {
    font-size: 17px;
  }
  .brand img {
    width: 30px;
    height: 30px;
  }
  .identity b {
    max-width: 68px;
  }
  .switch-area svg {
    display: none;
  }
  .switch-area {
    padding-right: 9px;
    margin-right: 2px;
  }
}
@media (max-width: 1000px) {
  .topbar-inner {
    min-height: 60px;
    gap: 8px;
  }
  .brand-cluster {
    gap: 8px;
  }
  .brand-cluster > button {
    margin-left: -5px;
  }
  .brand img {
    width: 30px;
    height: 30px;
  }
  .brand b {
    font-size: 17px;
  }
  .rail {
    display: none;
  }
  .drawer .rail {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    position: fixed;
    background: white;
    box-shadow: 0 10px 35px #1a264129;
    inset: 0 auto 0 0;
    width: min(320px, 85vw);
    padding: 15px;
    overflow: auto;
    z-index: 30;
  }
  .drawer-head {
    align-items: center;
    justify-content: space-between;
    padding: 0 2px 13px 10px;
    border-bottom: 1px solid var(--line-soft);
    font-size: 17px;
  }
  .rail nav {
    align-items: stretch;
    flex-direction: column;
    gap: 5px;
  }
  .rail nav :is(a, button) {
    height: 46px;
    border-radius: 9px;
    padding: 0 12px;
    gap: 11px;
    justify-content: start;
  }
  .rail nav .router-link-active {
    background: #edf2ff;
  }
  .rail nav .router-link-active::after {
    display: none;
  }
  .scrim {
    position: fixed;
    inset: 0;
    background: #10244e61;
    z-index: 19;
  }
}
@media (max-width: 740px) {
  .topbar-inner {
    padding-inline: 12px;
  }
  .page-actions {
    gap: 7px;
  }
  .page-actions > select {
    width: 135px;
  }
  .page-title {
    row-gap: 10px;
  }
  .version,
  .predict-now {
    gap: 5px;
    padding-inline: 9px;
    min-height: 36px;
  }
  .predict-now svg:last-child,
  .version span {
    display: none;
  }
  .identity b {
    max-width: 17vw;
  }
  .account {
    gap: 0;
  }
  .brand {
    gap: 7px;
  }
  .switch-area {
    padding-right: 8px;
    margin-right: 5px;
  }
}
@media (max-width: 560px) {
  #askMarket {
    padding: 6px 9px;
    min-height: 36px;
  }
  #askMarket span {
    display: none;
  }
  #askMarket svg {
    margin-right: 0;
  }
  .page-title:has(.predict-now) .page-actions {
    gap: 5px;
  }
  .brand-cluster {
    gap: 4px;
  }
  .brand b {
    font-size: 16px;
  }
  .topbar:has(.identity) .brand b,
  .switch-area svg {
    display: none;
  }
  #openAuthBtn {
    padding-inline: 12px;
  }
  h1 {
    font-size: 21px;
  }
  .version {
    padding-inline: 7px;
  }
  .version small {
    font-size: 12px;
  }
  .page-title:has(> .page-actions > select) .page-actions {
    width: 100%;
  }
  .page-actions > select {
    flex: 1;
  }
  .page-title:has(.predict-now) {
    column-gap: 4px;
  }
}
@media (max-width: 388px) {
  .page-title:has(.predict-now) .page-actions {
    width: 100%;
    justify-content: space-between;
  }
  #askMarket span {
    display: inline;
  }
}
@media (max-width: 355px) {
  .version > svg:first-child {
    display: none;
  }
  .switch-area {
    font-size: 12px;
  }
  .identity b {
    max-width: 13vw;
  }
}
</style>
