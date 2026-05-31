"""
Launcher — validates API credentials, initialises DB, then runs both bots.
"""
import asyncio
import logging

from telethon import TelegramClient
from telethon.errors import ApiIdInvalidError

import database as db
import bot as user_bot_module
import admin_bot as admin_bot_module
from config import API_ID, API_HASH, SESSIONS_DIR

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(name)


async def validate_api_credentials() -> bool:
    """
    Connect a temporary Telethon client to verify API_ID + API_HASH are valid.
    Returns True if valid, False (and logs the problem) if not.
    """
    import os
    test_session = os.path.join(SESSIONS_DIR, "_cred_test")
    client = TelegramClient(test_session, API_ID, API_HASH)
    try:
        logger.info(f"Validating Telethon credentials (API_ID={API_ID})…")
        await client.connect()
        # A simple DC config request is enough to trigger ApiIdInvalidError
        await client.get_me()   # returns None for unauthenticated — that's fine
        logger.info("✅ API credentials are valid.")
        return True
    except ApiIdInvalidError:
        logger.error(
            "❌ TELEGRAM_API_ID / TELEGRAM_API_HASH are INVALID.\n"
            f"   API_ID in use : {API_ID}\n"
            "   Go to https://my.telegram.org → 'API development tools'\n"
            "   Copy the exact api_id (number) and api_hash (hex string)\n"
            "   and update the Replit secrets TELEGRAM_API_ID / TELEGRAM_API_HASH."
        )
        return False
    except Exception as ex:
        # Other errors (network, flood) are not credential problems
        logger.warning(f"Credential check skipped due to: {ex}")
        return True
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
        # Remove the temporary session file
        import glob, os
        for f in glob.glob(test_session + "*"):
            try:
                os.remove(f)
            except Exception:
                pass


async def main():
    # 1. Validate Telethon API credentials up-front
    ok = await validate_api_credentials()
    if not ok:
        logger.error("Bots will still start but 'Add Account' will fail until credentials are fixed.")

    # 2. Initialise DB tables before either bot starts handling updates
    await db.init_db()
    logger.info("Database initialised.")

    # 3. Load custom buttons into the user bot's in-memory cache
    await user_bot_module.reload_custom_buttons()
    logger.info("Custom buttons loaded.")

    user_app = user_bot_module.build_app()
    admin_app = admin_bot_module.build_app()

    await user_app.initialize()
    await admin_app.initialize()

    await user_app.start()
    await admin_app.start()

    await user_app.updater.start_polling(drop_pending_updates=True)
    await admin_app.updater.start_polling(drop_pending_updates=True)

    logger.info("Both bots are running…")

    try:
        await asyncio.Event().wait()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        logger.info("Shutting down…")
        await user_app.updater.stop()
        await admin_app.updater.stop()
        await user_app.stop()
        await admin_app.stop()
        await user_app.shutdown()
        await admin_app.shutdown()


if name == "main":
    asyncio.run(main())
