"""隔离预览和正式训练台共用的前端文件列表，不依赖可选模块。"""

SCRIPTS = (
    "appearance.js",
    "console.js",
    "datasets.js",
    "training.js",
    "jobs.js",
    "comparison.js",
    "experiments.js",
    "recordings.js",
    "collect.js",
    "exports.js",
    "live.js",
    "pipeline.js",
    "robot.js",
    "aspire-timeline.js",
    "aspire.js",
    "aspire3.js",
    "workflow.js",
    "workbench.js",
    "overview.js",
    "pose.js",
)
STYLES = (
    "workbench.css",
    "overview.css",
    "live-panel.css",
    "data-panel.css",
    "collect-panel.css",
    "task-panel.css",
    "aspire3.css",
    "workflow-panel.css",
    "experiments.css",
)
STATIC_TYPES = {
    "/aspire3.html": "text/html; charset=utf-8",
    **{"/" + name: "text/javascript; charset=utf-8" for name in SCRIPTS},
    **{"/" + name: "text/css; charset=utf-8" for name in STYLES},
    "/icons.svg": "image/svg+xml",
}
