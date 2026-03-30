import os
from unittest.mock import Mock, patch

import google.auth.credentials

os.environ["INTERNAL_AGENCY_FK"] = "999"

mock_creds = Mock(spec=google.auth.credentials.Credentials)

_patcher = patch("google.auth.default", return_value=(mock_creds, "dummy-ci-project"))
_patcher.start()
