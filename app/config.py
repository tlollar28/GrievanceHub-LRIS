from pathlib import Path

from app.settings import PROJECT_ROOT

# Runtime data
DATA_DIR = PROJECT_ROOT / "data"

# Local source document directory.
APP_SOURCES_DIR = PROJECT_ROOT / "app" / "sources"

PROCESSED_DIR = DATA_DIR / "processed"
INDEX_DIR = DATA_DIR / "indexes"
LOG_DIR = DATA_DIR / "logs"
BACKUP_DIR = DATA_DIR / "backups"
REPORT_DIR = DATA_DIR / "reports"
REPORT_TEMPLATE_DIR = PROJECT_ROOT / "app" / "templates" / "reports"
REPORT_STATIC_DIR = PROJECT_ROOT / "app" / "static" / "reports"

# Local blank grievance form templates, separate from runtime output.
GRIEVANCE_TEMPLATE_DIR = PROJECT_ROOT / "app" / "assets" / "grievance_templates"

# Generated filled grievance forms — never commit; never write under GRIEVANCE_TEMPLATE_DIR
GENERATED_FORM_OUTPUT_DIR = DATA_DIR / "generated" / "forms"
CASE_FORM_OUTPUT_DIR = DATA_DIR / "case_forms"

# Local storage for case-owned uploads and generated artifacts.
CASE_ASSET_DIR = DATA_DIR / "case_assets"

# Global assistant attachments are stored separately from case-owned assets.
GLOBAL_ASSISTANT_ASSET_DIR = DATA_DIR / "global_assistant_assets"

FORBIDDEN_GENERATED_FORM_PATH_PREFIXES: tuple[Path, ...] = (
    GRIEVANCE_TEMPLATE_DIR,
    PROJECT_ROOT / "app" / "static",
    DATA_DIR / "templates",
)
