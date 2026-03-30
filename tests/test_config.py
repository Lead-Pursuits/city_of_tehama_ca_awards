from unittest.mock import patch

from city_of_tehama_ca_awards.config import Settings, settings


def create_settings(**kwargs):
    """
    Helper to create a Settings instance with dummy required values.
    This ensures we don't depend on the actual .env file for unit tests.
    """
    defaults = {
        "INTERNAL_AGENCY_FK": 1045,
        "DEBUG": False,
        "LOG_LEVEL": "INFO",
    }
    defaults.update(kwargs)
    return Settings(**defaults)


def test_settings_load_defaults():
    """
    Test that the default values are set correctly on the global settings object.
    """
    # Ripped out the CHROME_BINARY_LOCATION assertion since paths vary by OS and architecture!
    assert settings.RETRY_MAX_ATTEMPTS == 15
    assert settings.RETRY_MIN_WAIT == 10.0


def test_retry_config_generation():
    """
    Verifies that the 'retry_config' property correctly translates
    settings values into a valid Tenacity configuration dictionary.
    """
    local_settings = create_settings(RETRY_MULTIPLIER=2.5, RETRY_MIN_WAIT=5.0, RETRY_MAX_WAIT=60.0, RETRY_MAX_ATTEMPTS=3)

    config = local_settings.retry_config
    assert "wait" in config
    assert "stop" in config
    assert "retry" in config
    assert "before_sleep" in config
    assert config["wait"].multiplier == 2.5
    assert config["wait"].min == 5.0
    assert config["wait"].max == 60.0
    assert config["stop"].max_attempt_number == 3


def test_configure_logging_debug_mode():
    """
    Test that RichHandler is used when DEBUG is True.
    """
    local_settings = create_settings(DEBUG=True, LOG_LEVEL="DEBUG")

    with (
        patch("logging.basicConfig") as mock_basic_config,
        patch("rich.logging.RichHandler") as MockRichHandler,
    ):
        local_settings.setup_logging()

        mock_basic_config.assert_called_once()
        call_args = mock_basic_config.call_args[1]

        assert "handlers" in call_args
        assert isinstance(call_args["handlers"][0], type(MockRichHandler.return_value))


def test_configure_logging_prod_mode():
    """
    Test that Google Cloud Logging is used when DEBUG is False.
    """
    local_settings = create_settings(DEBUG=False, LOG_LEVEL="INFO")

    with patch("google.cloud.logging.Client") as MockGCloudClient, patch("logging.basicConfig") as mock_basic_config:
        local_settings.setup_logging()
        MockGCloudClient.assert_called_once()
        mock_client_instance = MockGCloudClient.return_value
        mock_client_instance.setup_logging.assert_called_once()
        mock_basic_config.assert_not_called()


def test_configure_logging_prod_fallback():
    """
    Test fallback to basic logging if Google Cloud fails (e.g., auth error).
    """
    local_settings = create_settings(DEBUG=False)

    with (
        patch("google.cloud.logging.Client", side_effect=ImportError("No module")),
        patch("logging.error") as mock_log_error,
        patch("logging.basicConfig") as mock_basic_config,
    ):
        local_settings.setup_logging()
        mock_basic_config.assert_called_once()
        mock_log_error.assert_called_once()


def test_chromium_options_defaults():
    """
    Verify critical default command line arguments.
    """
    local_settings = create_settings()
    options = local_settings.chromium_options

    args = options.arguments
    assert "--no-sandbox" in args
    assert "--disable-dev-shm-usage" in args
    assert "--disable-gpu" in args
    assert "--window-size=1920,1080" in args


def test_chromium_options_proxy():
    """
    Verify that setting PROXY in settings adds the correct argument
    to chromium_options.
    """
    proxy_url = "http://user:pass@1.2.3.4:8080"
    local_settings = create_settings(PROXY=proxy_url)

    options = local_settings.chromium_options

    expected_arg = f"--proxy-server={proxy_url}"
    assert expected_arg in options.arguments


def test_chromium_preferences_structure():
    """
    Verify browser preferences structure (security, downloads, etc).
    """
    local_settings = create_settings()
    prefs = local_settings.chromium_options.browser_preferences

    assert "profile" in prefs
    assert "default_content_setting_values" in prefs["profile"]

    content_settings = prefs["profile"]["default_content_setting_values"]
    assert content_settings["notifications"] == 2
    assert content_settings["geolocation"] == 2

    assert prefs["download"]["default_directory"] == "/tmp/downloads"
