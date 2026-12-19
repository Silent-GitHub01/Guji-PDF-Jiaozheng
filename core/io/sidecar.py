"""sidecar：记录可回溯参数，原子写，扩展名 ``<输出文件>.deskew.json``。"""

from __future__ import annotations

import json
import time
from pathlib import Path

from core.models import (DeskewPlan, ExportOptions, ImageProbe, PageAnalysis,
                         plan_to_dict)

APP_VERSION = "1.0.0-mvp"


def _quick_fingerprint(path: Path) -> str:
    import hashlib
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            h.update(fh.read(1024 * 1024))
        st = path.stat()
        h.update(str(st.st_size).encode())
        h.update(str(int(st.st_mtime)).encode())
    except OSError:
        pass
    return h.hexdigest()


def write_sidecar(output: Path, source: Path, probe: ImageProbe,
                  plan: DeskewPlan, analysis: PageAnalysis,
                  fmt: str, options: ExportOptions) -> Path:
    from core.io.export import atomic_write_bytes
    path = output.with_name(output.name + ".deskew.json")
    payload = {
        "version": APP_VERSION,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": {
            "path": str(source),
            "size": probe.file_size,
            "fingerprint": _quick_fingerprint(source),
            "width": probe.width,
            "height": probe.height,
            "dpi": probe.dpi,
            "bit_depth": probe.bit_depth,
            "color": probe.color,
            "exif_orientation": probe.exif_orientation,
        },
        "output": {
            "path": str(output),
            "format": fmt,
            "jpeg_quality": options.jpeg_quality,
            "tiff_lzw": options.tiff_lzw,
            "keep_dpi": options.keep_dpi,
        },
        "analysis": {
            "auto_angle_deg": analysis.estimate.angle_deg,
            "confidence": analysis.estimate.confidence,
            "method": analysis.estimate.method,
            "n_columns": analysis.estimate.n_columns,
            "mad_deg": analysis.estimate.mad_deg,
            "out_of_range": analysis.estimate.out_of_range,
            "layout": analysis.estimate.layout,
            "needs_review": analysis.estimate.needs_review,
            "review_reasons": list(analysis.estimate.review_reasons),
            "page_angle_deg": analysis.page_frame.angle_deg,
            "page_source": analysis.page_frame.source,
            "page_area_ratio": analysis.page_frame.area_ratio,
            "paper_bgr": list(analysis.paper_bgr),
            "content_bbox": analysis.content_bbox,
            "warnings": list(analysis.estimate.warnings),
            "timings_ms": analysis.timings_ms,
        },
        "plan": plan_to_dict(plan),
        "result": {
            "total_angle_deg": round(plan.total_angle_deg, 4),
            "reconstruct_source": plan.reconstruct_source,
        },
    }
    atomic_write_bytes(path, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    return path
