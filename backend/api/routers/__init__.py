from .auth import router as auth_router
from .datasets import router as datasets_router
from .experiments import router as experiments_router
from .forecast import router as forecast_router
from .health import router as health_router
from .history_update import router as history_update_router
from .market import router as market_router
from .reports import router as reports_router
from .update_center import router as update_center_router
from .users import router as users_router

__all__ = [
    "auth_router",
    "datasets_router",
    "experiments_router",
    "forecast_router",
    "health_router",
    "history_update_router",
    "market_router",
    "reports_router",
    "update_center_router",
    "users_router",
]
