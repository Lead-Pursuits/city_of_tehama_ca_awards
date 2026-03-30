import logging
from typing import Any, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydoll.browser.options import ChromiumOptions
from tenacity import before_sleep_log, retry_if_exception_type, stop_after_attempt, wait_exponential


class ResourceExhausted(Exception):
    pass


class Settings(BaseSettings):
    INTERNAL_AGENCY_FK: int
    ENVIRONMENT: str = "production"
    GOOGLE_CLOUD_PROJECT: str = "leadpursuits"
    DEV_SCHEMA_PREFIX: Optional[str] = None
    PROXY: Optional[str] = None
    LOG_LEVEL: str = "INFO"
    CRAWLER_USERNAME: Optional[str] = None
    CRAWLER_PASSWORD: Optional[str] = None
    CHROME_BINARY_LOCATION: str = "/usr/bin/google-chrome"
    RETRY_MULTIPLIER: float = 1.0
    RETRY_MIN_WAIT: float = 10.0
    RETRY_MAX_WAIT: float = 120.0
    RETRY_MAX_ATTEMPTS: int = 15
    BACK_DAYS: list[int] = [1, 7, 21, 45]

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def retry_config(self) -> dict[str, Any]:
        """
        Returns a dictionary for Tenacity configuration.
        """
        return {
            "wait": wait_exponential(multiplier=self.RETRY_MULTIPLIER, min=self.RETRY_MIN_WAIT, max=self.RETRY_MAX_WAIT),
            "stop": stop_after_attempt(self.RETRY_MAX_ATTEMPTS),
            "retry": retry_if_exception_type(ResourceExhausted),
            "before_sleep": before_sleep_log(logging.getLogger(), logging.WARNING),
        }

    @property
    def chromium_options(self) -> ChromiumOptions:
        """
        Constructs and returns the ChromiumOptions object.
        """

        # https://pydoll.tech/docs/features/configuration/browser-options/
        # https://pydoll.tech/docs/features/configuration/browser-preferences/#stealth-fingerprinting
        # https://peter.sh/experiments/chromium-command-line-switches/
        options = ChromiumOptions()

        # Specifies the exact path to the Chromium executable.
        # Run 'which google-chrome' or 'which chromium'  in your terminal to find the path.
        options.binary_location = self.CHROME_BINARY_LOCATION

        # --- Command Line Arguments ---
        # These are flags passed directly to the Chromium process on launch.
        args = [
            # Disables the Chrome sandbox (which fails inside containers)
            "--no-sandbox",
            # Prevents crashing when /dev/shm is too small
            "--disable-dev-shm-usage",
            # Disables GPU hardware acceleration (software rendering is more stable in Docker)
            "--disable-gpu",
            # Disables the "Chrome is being controlled by automated software" infobar
            "--disable-infobars",
            "--disable-blink-features=AutomationControlled",
            # Sets the initial dimensions of the browser window.
            "--window-size=1920,1080",
            # Ensures the browser window opens maximized, filling the screen.
            "--start-maximized",
            # WebGL (software renderer to avoid unique GPU signatures)
            "--use-gl=swiftshader",
            "--disable-features=WebGLDraftExtensions",
            # WebRTC IP leak prevention
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            # Language and locale
            "--lang=en-US",
            "--accept-lang=en-US,en;q=0.9",
        ]

        for arg in args:
            options.add_argument(arg)

        if self.PROXY:
            # Routes all browser traffic through the specified SOCKS5 proxy server.
            options.add_argument(f"--proxy-server={self.PROXY}")

        # --- Browser Preferences ---
        # These settings control the browser's behavior, similar to changing
        # settings in the 'chrome://settings' page.
        options.browser_preferences = {
            "profile": {
                "default_content_setting_values": {
                    # Blocks websites from showing desktop notifications (1=Allow, 2=Block).
                    "notifications": 2,
                    # Blocks websites from asking for your physical location (1=Allow, 2=Block).
                    "geolocation": 2,
                    # Allows popup windows (0=Allow, 1=Default, 2=Block).
                    "popups": 2,
                    # Allows websites to download multiple files automatically (0=Ask, 1=Allow, 2=Block).
                    "automatic_downloads": 1,
                    # Blocks sites from accessing media devices (webcam/mic) (0=Ask, 1=Allow, 2=Block).
                    "media_stream": 2,
                    # Blocks sites from accessing the microphone (0=Ask, 1=Allow, 2=Block).
                    "media_stream_mic": 2,
                    # Blocks sites from accessing the camera (0=Ask, 1=Allow, 2=Block).
                    "media_stream_camera": 2,
                },
                # Enables the browser's built-in password manager.
                "password_manager_enabled": False,
            },
            "browser": {
                # Prevents the "Welcome to Chrome" or "What's New" page from appearing.
                "has_seen_welcome_page": True,
                # Stops Chrome from asking to be set as the default browser.
                "check_default_browser": False,
                # Defines the screen's workable area for window placement.
                "window_placement": {
                    "work_area_bottom": 1080,
                    "work_area_left": 0,
                    "work_area_right": 1920,
                    "work_area_top": 0,
                },
            },
            "download": {
                # Sets the default folder where all downloaded files will be saved.
                "default_directory": "/tmp/downloads",
                # Automatically downloads files to the default directory without asking.
                "prompt_for_download": False,
                # Ensures the default directory setting is respected.
                "directory_upgrade": True,
            },
            # Sends a "Do Not Track" header with all web requests.
            "enable_do_not_track": True,
            # Enables Google's Safe Browsing feature to block malicious sites.
            "safebrowsing": {"enabled": True},
            "session": {
                # Tells the browser what to do on startup.
                # (1 = Open the URLs specified in 'startup_urls').
                "restore_on_startup": 1,
                # Lists the specific URLs to open when the browser starts.
                "startup_urls": ["https://www.google.com"],
            },
        }

        return options

    def setup_logging(self):
        """
        Configures logging based on the environment.
        """
        log_level = getattr(logging, self.LOG_LEVEL.upper(), logging.INFO)

        logging.root.handlers = []

        if self.LOG_LEVEL.upper() == "DEBUG":
            from rich.logging import RichHandler

            logging.basicConfig(
                level=log_level,
                format="%(message)s",
                datefmt="[%Y-%m-%d %H:%M:%S]",
                handlers=[RichHandler(rich_tracebacks=True, markup=True)],
            )
        else:
            try:
                import google.cloud.logging

                client = google.cloud.logging.Client()
                client.setup_logging(log_level=log_level)
            except Exception as e:
                logging.basicConfig(level=log_level)
                logging.error(f"Failed to set up Google Cloud Logging: {e}")

        logging.getLogger("pymongo").setLevel(logging.WARNING)
        logging.getLogger("mongodb").setLevel(logging.WARNING)


settings = Settings()  # type: ignore
