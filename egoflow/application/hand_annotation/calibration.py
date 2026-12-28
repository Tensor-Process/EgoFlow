"""Register the exact intrinsics document used by EgoHand; never guess missing metadata."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from egoflow.core.contracts import canonical_json
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.calibration_contracts import CalibrationRegistration
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.calibration import CalibrationRepository


def register_calibration(
    settings: LocalStorageConfig,
    request: CalibrationRegistration,
) -> dict[str, Any]:
    # A managed copy remains reproducible even if the user's original JSON changes.
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "intrinsics.json"
        path.write_text(
            canonical_json(request.intrinsics.model_dump(mode="json")), encoding="utf-8"
        )
        asset = publish_file(settings, path, "application/json")
    with closing(CalibrationRepository(settings)) as repository:
        return repository.register(request, asset)
