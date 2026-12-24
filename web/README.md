# NEV 浏览器端

运行 FastAPI 后可直接访问 `/` 或 `/web/`。自动更新版和清洗主表共用同一套 API。应用使用哈希路由，可直接访问 `/web/#/reports` 或以实验编号打开详情，例如 `/web/#/reports?id=123`。

## 开发和构建

在 `web/` 目录运行以下命令。构建需要 Node.js 20.19+ 或 22.12+，已构建的静态目录运行时无需 Node.js。

```sh
npm ci
npm run lint
npm run format:check
npm run typecheck
npm run build
```

ESLint 检查 Vue、TypeScript 和构建配置。Prettier 检查手写源码及入口文件格式，可用 `npm run format` 修正。

构建会先运行 `vue-tsc --noEmit`，再生成包含哈希资源名的 `dist/` 目录。仅修改 `src/`、`public/` 和构建配置，从锁文件安装后提交完整的 `dist/`，包括移除失去引用的旧哈希资源。打包时同时保留 `dist/.vite/manifest.json`，启动校验会读取清单中的路由分块。

若资源缺失或损坏，在 `web/` 中执行 `npm ci` 和 `npm run build`，回到项目根目录执行 `python start.py check --profile demo` 并重新启动。可直接重新取得完整发布包以免安装 Node.js。

开发时先运行本机 FastAPI 服务（8000 端口），再在 `web/` 执行 `npm run dev`。Vite 默认监听 5173 端口，从终端显示的 `/web/` 地址进入，`/api` 请求转发至本机 8000 端口。

## 页面和状态

- `src/router` 定义 Vue Router 哈希路径与页面访问级别。访客可看市场和质量页，登录后增加报告，分析员可做实验、查看研究和管理归档，管理员还可操作任务、年款核验和账号。权限最终由后端检查。
- `src/stores/session.ts` 使用 Pinia 管理登录、能源范围和数据版本。会话凭据和版本选择分别存入 `localStorage.nev_auth_token` 和 `sessionStorage['nev-version']`。会话过期会清除登录信息并打开登录窗口。
- `src/api` 统一处理鉴权、版本请求头、文件下载和请求取消。候选车系由 `api/market.ts` 统一查询，切换市场版本会按会话重新创建当前视图。任务刷新复用汇总响应中的版本信息。历史报告读取保存时的输入与输出。
- 折线图采用响应式 SVG，鼠标、触屏和左右方向键均可逐月查看。中断月份保留缺口。外推虚线连接最后一条实际观测，连接点不重复显示预测值。
- 榜内厂商销量只汇总所选榜单中的车系。能源结构使用完整数据集的累计分布，独立于能源筛选。历史报告预览使用沙箱载入离线 HTML，仅允许在独立来源内执行本地交互脚本。

## 隔离浏览器验收

在仓库根目录，使用已安装后端依赖的 Python 环境，浏览器测试另需 Python Playwright 和本机 Chrome。脚本不会被 pytest 默认收集。

```sh
python -m pip install playwright
python web/tests/browser_vue.py
python web/tests/browser_research.py
python web/tests/browser_concurrency.py
```

可选参数 `--channel msedge` 使用本机 Edge，或先运行 `python -m playwright install chromium` 后传入 `--channel chromium`。前两个脚本传入 `--shots 新目录路径` 可保留页面截图，每次运行使用不同目录。截图仅取自临时测试账号和随包数据。

脚本启动独立随机端口和临时 SQLite、上传、更新、备份、日志目录，生成一次性随机密码，结束时关闭服务并清除临时状态。测试使用生产构建，任务按钮调用外站采集前由测试固定响应拦截，不触发公开网站采集。

- 固定能源、版本、车型和期数，根据随包样本核对市场指标、能源分布、逐月销量、单车预测及多模型对比。核对 API、SVG 提示值和页面表格。显示的整车销量和指标须一致，未取整的浮点数组允许相对误差 1e-12 或绝对误差 1e-9。
- 检查认证与版本请求头、四类菜单、角色变更、快照保存及导出、发布前后只读账号所见范围、归档上传审核删除、关闭定时调度、配置详情与文件、历史报告、账号退出。
- `browser_vue.py` 在 1440、1024、768、390 像素下检查 11 个路由是否出现页面级横向溢出，表格可在内部横向滚动。遇到未处理异常、控制台错误或失败的 HTTP 请求时测试失败。
- `browser_research.py` 单独检查教师四车逐月对账、滚动预测、电池需求情景、快照导出和重跑。
- `browser_concurrency.py` 用真实接口延迟返回，验证版本切换、搜索、离页、角色编辑、跨标签登录与会话失效。同时使用固定任务响应检查停止、续跑、重试和关联记录。
