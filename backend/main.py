from __future__ import annotations

from .api.dependencies import (
    current_user,
    require_admin,
    require_analyst,
    require_roles,
)
from .api.routers import (
    auth_router,
    datasets_router,
    experiments_router,
    forecast_router,
    health_router,
    history_update_router,
    market_router,
    reports_router,
    update_center_router,
    users_router,
)
from .api.routers.auth import login, logout, me, register
from .api.routers.datasets import (
    dataset_detail,
    delete_dataset,
    list_datasets,
    review_dataset,
    upload_dataset,
)
from .api.routers.experiments import (
    compare_models,
    forecast_runs,
    publish_forecast_run,
    save_forecast_run,
)
from .api.routers.forecast import forecast
from .api.routers.health import health
from .api.routers.market import (
    data_quality,
    energy_distribution,
    filters,
    monthly,
    overview,
    top,
    vehicles,
    versions,
)
from .api.routers.research import router as research_router
from .api.routers.reports import experiment_report, export_experiment
from .api.routers.users import admin_audit_logs, admin_users, update_user
from .app import app, create_app, lifespan
from .core.config import (
    ALLOWED_ROLES,
    DATA,
    DB_FILE,
    FRONTEND,
    MAX_UPLOAD_BYTES,
    ROOT,
    SALES_FILE,
    SPECS_FILE,
    UPLOAD_DIR,
    get_sales_file,
    get_specs_file,
    get_upload_dir,
)
from .core.database import db_conn, init_db
from .core.security import (
    _password_hash,
    create_session,
    extract_bearer_token,
    password_hash,
    revoke_session_token,
    token_digest,
    verify_password,
)
from .core.version_context import ACTIVE, version_scope_middleware
from .domain.forecasting import (
    ALGORITHM_NAMES,
    _lag_matrix,
    _metrics,
    _predict_named,
    _recursive_ml,
    fit_forecast,
)
from .energy import label, series_key as clean_name
from .services.forecast_service import (
    _series_for_vehicle,
    observation_log,
    time_scope,
)
from .services.market_service import (
    APPROVED_SPEC_COUNT,
    EXTENDED,
    NEV_TYPES,
    RAW_SALES,
    SALES_COLUMNS,
    SPECS,
    SPEC_REV,
    UNRESOLVED,
    USING_TEACHER,
    annotate,
    data_label,
    filtered_sales,
    load_data,
    month_text,
    parse_price,
    query_name,
    resolve_energy,
    view,
)

scope = version_scope_middleware

init_db()

# 挂载全部已拆分的模块化路由
app.include_router(health_router)
app.include_router(market_router)
app.include_router(forecast_router)
app.include_router(experiments_router)
app.include_router(reports_router)
app.include_router(research_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(datasets_router)
app.include_router(update_center_router)
app.include_router(history_update_router)

# Import after core app/auth/database initialization to register update-centre routes.
from . import full_api as _full_api  # noqa: F401
from . import update_center as _update_center
