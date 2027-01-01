"""REST API routers, mounted under ``/api`` by the application."""
from __future__ import annotations

from fastapi import APIRouter

from . import (
    routes_alerts,
    routes_write_probe,
    routes_ai,
    routes_baseline,
    routes_allday,
    routes_first_look,
    routes_nas_trial,
    routes_line_up,
    routes_off_match,
    routes_stagger_trial,
    routes_devices,
    routes_duel,
    routes_explore,
    routes_config,
    routes_experiments,
    routes_field,
    routes_history,
    routes_lab,
    routes_lab_selftest,
    routes_jobs,
    routes_methodology,
    routes_metrics,
    routes_monitoring,
    routes_night,
    routes_testing_time,
    routes_overall,
    routes_plugins,
    routes_portable,
    routes_firewall,
    routes_results,
    routes_results_table,
    routes_spread_of_tests,
    routes_run,
    routes_score,
    routes_settings,
    routes_smoothness,
    routes_sweep,
    routes_trends,
    routes_verdict,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(routes_run.router, tags=["run"])
api_router.include_router(routes_lab.router, tags=["lab"])
api_router.include_router(routes_lab_selftest.router, tags=["lab"])
api_router.include_router(routes_devices.router, tags=["devices"])
api_router.include_router(routes_allday.router, tags=["devices"])
api_router.include_router(routes_first_look.router, tags=["devices"])
api_router.include_router(routes_nas_trial.router, tags=["devices"])
api_router.include_router(routes_stagger_trial.router, tags=["devices"])
api_router.include_router(routes_line_up.router, tags=["devices"])
api_router.include_router(routes_off_match.router, tags=["devices"])
api_router.include_router(routes_night.router, tags=["devices"])
api_router.include_router(routes_testing_time.router, tags=["devices"])
api_router.include_router(routes_results.router, tags=["results"])
api_router.include_router(routes_results_table.router, tags=["results"])
api_router.include_router(routes_spread_of_tests.router, tags=["results"])
api_router.include_router(routes_history.router, tags=["history"])
api_router.include_router(routes_score.router, tags=["score"])
api_router.include_router(routes_config.router, tags=["config"])
api_router.include_router(routes_settings.router, tags=["settings"])
api_router.include_router(routes_overall.router, tags=["overall"])
api_router.include_router(routes_smoothness.router, tags=["smoothness"])
api_router.include_router(routes_monitoring.router, tags=["monitoring"])
api_router.include_router(routes_plugins.router, tags=["plugins"])
api_router.include_router(routes_metrics.router, tags=["metrics"])
api_router.include_router(routes_methodology.router, tags=["methodology"])
api_router.include_router(routes_experiments.router, tags=["experiments"])
api_router.include_router(routes_trends.router, tags=["trends"])
api_router.include_router(routes_sweep.router, tags=["sweep"])
api_router.include_router(routes_jobs.router, tags=["jobs"])
api_router.include_router(routes_ai.router, tags=["ai"])
api_router.include_router(routes_baseline.router, tags=["baseline"])
api_router.include_router(routes_duel.router, tags=["duel"])
api_router.include_router(routes_explore.router, tags=["explore"])
api_router.include_router(routes_portable.router, tags=["portable"])
api_router.include_router(routes_firewall.router, tags=["firewall"])
api_router.include_router(routes_alerts.router, tags=["alerts"])
api_router.include_router(routes_write_probe.router, tags=["firewall"])
api_router.include_router(routes_field.router, tags=["field"])
api_router.include_router(routes_verdict.router, tags=["verdict"])
