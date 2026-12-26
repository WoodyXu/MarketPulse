import html
import json
import logging
from pathlib import Path

from .paths import resolve_project_path

LOGGER = logging.getLogger(__name__)
HTML_TEMPLATE = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")


def generate_html(payload: dict, output_dir: str, output_name: str) -> Path:
    out_dir = resolve_project_path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path = out_dir / output_name
    payload_json = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    safe_title = html.escape("资本市场脉搏")
    output_path.write_text(
        HTML_TEMPLATE.replace("__PAYLOAD__", payload_json).replace("__TITLE__", safe_title),
        encoding="utf-8",
    )
    LOGGER.info("交互网页已生成：%s", output_path)
    return output_path
