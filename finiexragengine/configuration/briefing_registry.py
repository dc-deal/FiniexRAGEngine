"""Loads briefing JSONs through the three layers and serves them by id (the operator's briefing, step 2).

The same loader as the source sets (`configuration/config_layers.py`): a public template, a private briefing that
holds a deployment's own newsletters and labels, and the machine's overlay with the recipients and the switch.
Loading is the validation gate — a malformed briefing fails at boot, before anything is sent.
"""
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import ValidationError

from finiexragengine.configuration.config_layers import load_layered_documents
from finiexragengine.configuration.override_report import OverrideEntry, collect_overrides
from finiexragengine.exceptions.ragengine_errors import ConfigurationError
from finiexragengine.types.config_types.briefing_types import BriefingConfig

_OVERRIDE_LIST_KEYS = {'senders': 'sender'}


class BriefingRegistry:
    """Discovers and holds the configured briefings."""

    def __init__(self, briefings_dir: Path, user_overrides_dir: Optional[Path] = None,
                 private_dir: Optional[Path] = None) -> None:
        self._briefings_dir = briefings_dir
        self._user_overrides_dir = user_overrides_dir
        self._private_dir = private_dir
        self._briefings: Dict[str, BriefingConfig] = {}
        self._override_entries: Dict[str, List[OverrideEntry]] = {}

    def load(self) -> None:
        if not self._briefings_dir.is_dir():
            return
        documents = load_layered_documents(self._briefings_dir, self._private_dir,
                                           self._user_overrides_dir, _OVERRIDE_LIST_KEYS)
        for document in documents:
            try:
                config = BriefingConfig(**document.data)
            except ValidationError as exc:
                origin = (' (merged with ' + ', '.join(o.label for o in document.overlays) + ')'
                          if document.overlays else '')
                raise ConfigurationError(f'briefing {document.name}{origin} is invalid:\n{exc}') from exc
            validated = config.model_dump()
            for overlay in document.overlays:
                self._override_entries[overlay.label] = collect_overrides(
                    overlay.base, overlay.overlay, validated, _OVERRIDE_LIST_KEYS)
            if config.briefing_id in self._briefings:
                raise ConfigurationError(f"duplicate briefing_id '{config.briefing_id}' (from {document.name})")
            self._briefings[config.briefing_id] = config

    def override_entries(self) -> Dict[str, List[OverrideEntry]]:
        return self._override_entries

    def list_briefings(self) -> List[BriefingConfig]:
        return [self._briefings[key] for key in sorted(self._briefings)]

    def get(self, briefing_id: str) -> BriefingConfig:
        try:
            return self._briefings[briefing_id]
        except KeyError:
            raise ConfigurationError(f"no briefing '{briefing_id}' (configured: {sorted(self._briefings)})") from None
