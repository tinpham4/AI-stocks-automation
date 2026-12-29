from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from stock_intelligence.config import ConfigurationError, Settings


class SettingsTests(unittest.TestCase):
    def test_whitespace_api_key_is_treated_as_missing(self) -> None:
        with (
            patch.dict(os.environ, {"ALPHA_VANTAGE_API_KEY": "   "}, clear=False),
            self.assertRaisesRegex(ConfigurationError, "ALPHA_VANTAGE_API_KEY"),
        ):
            Settings.from_env(require_alpha_vantage_key=True)


if __name__ == "__main__":
    unittest.main()

