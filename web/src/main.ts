import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { router } from './router'
import { useSession } from './stores/session'
import Shell from './layouts/Shell.vue'
import { message } from './api'
import './styles/app.css'

async function bootstrap() {
  const app = createApp(Shell)
  app.use(createPinia())
  const session = useSession()
  app.config.errorHandler = (error) => session.notify(message(error), 'error')
  await session.restore()
  app.use(router)
  await router.isReady()
  app.mount('#app')
}
void bootstrap().catch(() => {
  const root = document.getElementById('app')
  if (!root) return
  const status = document.createElement('p')
  status.setAttribute('role', 'alert')
  status.textContent = '工作区加载失败，请检查本机服务和前端文件。'
  const retry = document.createElement('button')
  retry.textContent = '重新加载'
  retry.addEventListener('click', () => window.location.reload())
  root.replaceChildren(status, retry)
})
