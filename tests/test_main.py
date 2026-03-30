import runpy
from unittest.mock import MagicMock, patch

from city_of_tehama_ca_awards.__main__ import main


def test_main_function():
    """
    Test that main() creates the crawler coroutine and passes it to asyncio.run.
    """
    with (
        patch("city_of_tehama_ca_awards.__main__.asyncio") as mock_asyncio,
        patch("city_of_tehama_ca_awards.__main__.run", new_callable=MagicMock) as mock_crawler,
    ):
        main()
        mock_crawler.assert_called_once()
        mock_asyncio.run.assert_called_once_with(mock_crawler.return_value)


def test_script_execution():
    """
    Test that the if __name__ == "__main__": block works.
    """
    import sys

    sys.modules.pop("city_of_tehama_ca_awards.__main__", None)

    with patch("city_of_tehama_ca_awards.core.run") as mock_crawler:
        with patch("asyncio.run", side_effect=lambda coro: coro.close()):
            runpy.run_module("city_of_tehama_ca_awards.__main__", run_name="__main__")

        mock_crawler.assert_called_once()
