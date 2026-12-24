<script setup lang="ts">
import { ref, watch, computed } from 'vue'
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
  ChevronRight,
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
const backOffice = computed(() => inBackOffice(route.path, session.admin))
const visible = computed(() =>
  sections.filter((s) => allowed(s.access) && inBackOffice(s.path, session.admin) === backOffice.value),
)
const groups = computed(() => [...new Set(visible.value.map((s) => s.group))])
const showEnergy = computed(() => ['/', '/analysis', '/forecast', '/compare'].includes(route.path))

const showVersion = computed(() => showEnergy.value || ['/quality', '/research'].includes(route.path))

// 任务与历史页的汇总已经包含版本，直接从这两个页面进入时复用该响应。
watch(
  [() => route.path, () => session.version, () => session.user],
  () => {
    if (!session.versions && showVersion.value) void session.updateConfig()
  },
  { immediate: true },
)

watch(collapsed, (value) => localStorage.setItem('nev_sidebar_collapsed', value ? '1' : '0'))
watch(
  () => route.path,
  () => {
    drawer.value = false
  },
)
watch(
  () => session.user,
  () => {
    if (!allowed(route.meta.access)) {
      if (session.authNotice) session.authOpen = true
      void router.replace('/')
    }
  },
)
</script>

<template>
  <div class="shell" :class="{ collapsed, drawer, backOffice }" @keydown.esc="drawer = false">
    <button v-if="drawer" aria-label="收起导航" class="scrim" @click="drawer = false"></button>
    <aside class="rail">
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
        <button class="mobile icon" aria-label="关闭导航" @click="drawer = false">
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
            @click="drawer = false"
          >
            <component :is="s.icon" :size="18" :stroke-width="1.8" /><span>{{ s.title }}</span>
          </RouterLink>
        </div>
      </nav>
      <footer>
        <button
          class="desktop"
          @click="collapsed = !collapsed"
          :title="collapsed ? '展开导航' : '折叠导航'"
        >
          <component :is="collapsed ? PanelLeftOpen : PanelLeftClose" :size="17" /><span>折叠导航</span>
        </button>
      </footer>
    </aside>
    <div class="workspace">
      <header class="topbar">
        <button class="mobile icon" aria-label="打开导航" @click="drawer = true">
          <Menu :size="20" />
        </button>
        <div class="breadcrumbs desktop">
          {{ route.meta.group }} <ChevronRight :size="14" /> <b>{{ route.meta.title }}</b>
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
          <small v-if="session.cutoff && route.path !== '/' && route.path !== '/quality'">{{
            session.cutoff
          }}</small>
        </div>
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
            <h1>{{ route.meta.title }}</h1>
            <span v-if="route.path === '/'">新能源汽车市场分析与需求预测</span>
          </div>
          <select id="energyFilter" v-if="showEnergy" v-model="session.energy" aria-label="能源类型">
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
              session.version,
              session.user?.id,
              session.user?.role,
              session.user?.must_change_password,
              showEnergy && session.energy,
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
.topbar > .breadcrumbs {
  margin-right: auto;
}
.topbar > .version {
  margin-left: 0;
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
  align-items: center;
  gap: 15px;
}
.title-group span {
  font-size: 13px;
  color: var(--muted);
  border-left: 1px solid #cedadd;
  padding-left: 15px;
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
  .title-group span,
  .guest-label::before {
    display: none;
  }
  .guest-label {
    font-size: 12px;
  }
}
</style>
