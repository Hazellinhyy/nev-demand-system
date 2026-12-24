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
  app.config.errorHandler = error => session.notify(message(error), 'error')
  await session.restore()
  app.use(router)
  await router.isReady()
  app.mount('#app')
  void session.updateConfig()
}
void bootstrap()
