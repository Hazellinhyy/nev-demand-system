from .auth import router as auth_router
from .autohome import router as autohome_router
from .datasets import router as datasets_router
from .experiments import router as experiments_router
from .forecast import router as forecast_router
from .health import router as health_router
from .history_update import router as history_update_router
from .market import router as market_router
from .recommendation import router as recommendation_router
from .reports import router as reports_router
from .research import router as research_router
from .research_comparison import router as research_comparison_router
from .update_center import router as update_center_router
from .users import router as users_router

ROUTERS = (
    health_router,
    market_router,
    forecast_router,
    recommendation_router,
    experiments_router,
    reports_router,
    research_router,
    research_comparison_router,
    auth_router,
    users_router,
    datasets_router,
    update_center_router,
    history_update_router,
    autohome_router,
)
