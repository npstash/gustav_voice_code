"""Entry points: no argument starts the bot, "cli" starts the command-line mode, "download" only downloads the models."""
import sys


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "cli":
        from gustaw_voice_code_voice_client.cli import main as cli_main

        from . import settings as bot_settings
        return cli_main(load=bot_settings.load, user=bot_settings.user)
    if len(sys.argv) > 1 and sys.argv[1] == "download":
        from gustaw_voice_code_voice_client.client import download_main
        return download_main()
    from .bot import main as bot_main
    return bot_main()


sys.exit(main())
