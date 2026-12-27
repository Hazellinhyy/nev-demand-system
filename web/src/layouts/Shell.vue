<script setup lang="ts">
import { ref, watch, computed, nextTick, onScopeDispose } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  PanelLeftOpen,
  PanelLeftClose,
  Menu,
  X,
  LogOut,
  LogIn,
  KeyRound,
  Layers,
  PanelsTopLeft,
  Settings2,
} from '@lucide/vue'
import { useSession, roleName } from '../stores/session'
import { versionTitle } from '../api/terms'
import { sections, allowed, inBackOffice } from '../router'
import Auth from '../components/Auth.vue'

defineOptions({ name: 'AppShell' })

const session = useSession()
const route = useRoute()
const router = useRouter()
const collapsed = ref(localStorage.getItem('nev_sidebar_collapsed') === '1')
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
  const links = navigation.value.querySelectorAll<HTMLAnchorElement>('nav a[href]')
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
const visible = computed(() =>
  sections
    .filter((s) => allowed(s.access) && inBackOffice(s.path, session.admin) === backOffice.value)
    .map((s) => (backOffice.value && s.path === '/datasets' ? { ...s, group: '数据管理' } : s)),
)
const currentGroup = computed(
  () => visible.value.find((s) => s.path === route.path)?.group ?? route.meta.group,
)
const groups = computed(() => [...new Set(visible.value.map((s) => s.group))])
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

watch(collapsed, (value) => localStorage.setItem('nev_sidebar_collapsed', value ? '1' : '0'))
watch(
  () => route.path,
  async () => {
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
      void router.replace('/')
    }
  },
)
</script>

<template>
  <div class="shell" :class="{ collapsed, drawer, backOffice }" @keydown.esc="drawer = false">
    <button v-if="!drawer" type="button" class="skip-content" @click="skipToContent">
      跳至页面内容
    </button>
    <div v-if="drawer" aria-hidden="true" class="scrim" @click="closeDrawer"></div>
    <aside
      ref="navigation"
      class="rail"
      id="navigation"
      aria-label="工作区导航"
      :role="drawer ? 'dialog' : undefined"
      :aria-modal="drawer || undefined"
      @keydown.tab="keepDrawerFocus"
      @focusout="onNavigationBlur"
    >
      <header class="brand">
        <svg viewBox="0 0 36 36" width="34" height="34" fill="none" aria-hidden="true">
          <rect rx="10" width="36" height="36" fill="#47dfba" />
          <path
            d="M8 26V10h3l14 16h3V10M8 26l7-8m6 0 7-8"
            stroke="#0b2f37"
            stroke-width="2.7"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <b
          >NEV <span>{{ backOffice ? '管理后台' : 'Intelligence' }}</span></b
        >
        <button ref="closeButton" class="mobile icon" aria-label="关闭导航" @click="drawer = false">
          <X :size="18" />
        </button>
      </header>
      <nav aria-label="主导航">
        <div v-for="group in groups" :key="group" class="rail-group">
          <small>{{ group }}</small>
          <RouterLink
            v-for="s in visible.filter((v) => v.group === group)"
            :key="s.path"
            :to="s.path"
            :title="s.title"
            :class="{ 'router-link-active': route.path === '/vehicle' && s.path === '/analysis' }"
            :aria-label="s.title"
            @click="drawer = false"
          >
            <component :is="s.icon" :size="18" :stroke-width="1.8" /><span>{{ s.title }}</span>
          </RouterLink>
        </div>
      </nav>
      <footer>
        <button
          class="desktop"
          :aria-label="collapsed ? '展开导航' : '折叠导航'"
          :aria-expanded="!collapsed"
          @click="collapsed = !collapsed"
          :title="collapsed ? '展开导航' : '折叠导航'"
        >
          <component :is="collapsed ? PanelLeftOpen : PanelLeftClose" :size="17" /><span>折叠导航</span>
        </button>
      </footer>
    </aside>
    <div class="workspace" :inert="drawer">
      <header class="topbar">
        <button
          ref="openButton"
          class="mobile icon"
          aria-label="打开导航"
          :aria-expanded="drawer"
          aria-controls="navigation"
          @click="drawer = true"
        >
          <Menu :size="20" />
        </button>
        <div class="breadcrumbs desktop">
          {{ currentGroup }} <span class="sep">/</span> <b>{{ route.meta.title }}</b>
        </div>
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
        <div class="version" v-if="showVersion">
          <Layers :size="16" />
          <select id="dataVersion" aria-label="数据版本" v-model="session.version">
            <option v-for="key in ['extended', 'baseline']" :key="key" :value="key">
              {{ versionTitle(key) }}
            </option>
          </select>
          <small v-if="session.cutoff && route.path !== '/quality'">{{ session.cutoff }}</small>
        </div>
        <span v-else class="edition-label desktop" title="分析工作区所选版本，历史报告按保存时的版本展示"
          ><Layers :size="15" />{{ versionTitle(session.version) }}</span
        >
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
            @click="session.logout"
          >
            <LogOut :size="16" />
          </button>
        </template>
        <template v-else>
          <span class="guest-label">游客浏览</span>
          <button id="openAuthBtn" class="primary" @click="session.authOpen = true">
            <LogIn :size="15" />登录 / 注册
          </button>
        </template>
      </header>
      <main>
        <p v-if="session.user?.must_change_password" class="notice password-reminder">
          首次登录需要修改密码。完成前只能浏览公开页面。
          <button class="link" @click="session.authOpen = true">立即修改</button>
        </p>
        <div class="section-head page-title">
          <div class="title-group">
            <h1 ref="heading" tabindex="-1">{{ route.meta.title }}</h1>
            <p v-if="description" class="page-desc">{{ description }}</p>
          </div>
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
      </main>
    </div>
    <Auth v-if="session.authOpen" :key="session.user?.id" />
    <div v-if="session.toast" role="status" class="toast" :class="session.toast.kind">
      {{ session.toast.message }}
    </div>
  </div>
</template>

<style scoped>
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
h1 {
  scroll-margin-top: 80px;
}
.backOffice .rail {
  background: #172b42;
}
.backOffice .rail .router-link-active {
  background: #284764;
}
.backOffice .brand span {
  font-size: 15px;
  letter-spacing: 0.06em;
}
.switch-area {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  font-weight: 560;
  font-size: 13px;
  min-height: 36px;
  color: var(--blue);
}
.edition-label {
  align-items: center;
  color: var(--muted);
  font-size: 13px;
  white-space: nowrap;
}
.edition-label svg {
  margin-right: 6px;
}
.topbar > .breadcrumbs {
  margin-right: auto;
}
.topbar > .version {
  margin-left: 0;
}
.breadcrumbs .sep {
  color: #9db0b6;
}
@media (max-width: 1000px) {
  .topbar > .mobile {
    margin-right: auto;
  }
}
@media (max-width: 560px) {
  .switch-area span {
    font-size: 12px;
  }
  .switch-area svg {
    display: none;
  }
  .switch-area {
    min-width: 48px;
    white-space: nowrap;
    line-height: 1.1;
  }
  .version select {
    font-size: 12px;
    width: 104px;
  }
  .identity b {
    max-width: 12vw;
  }
}
.title-group {
  display: flex;
  min-width: 0;
}
.guest-label {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: #536c74;
  white-space: nowrap;
}
.guest-label::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #0c8a7f;
}
@media (max-width: 700px) {
  .guest-label::before {
    display: none;
  }
  .guest-label {
    font-size: 12px;
  }
}
</style>
