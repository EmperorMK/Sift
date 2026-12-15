"""MTProto upload fallback for files over the Bot API caps, via Telethon.

The Bot API caps an upload at 50 MB. MTProto has no such limit, so big files
(and only those) go out over it when the credentials are configured:

  SIFT_API_ID, SIFT_API_HASH   application credentials from my.telegram.org

The bot token is reused as the login, so nothing else is needed.
"""
import asyncio
import io
import os

# The Bot API document cap; anything at or under it stays on the Bot API.
BOT_API_CAP = 50 * 1024 * 1024


def available():
    return bool(os.environ.get("SIFT_API_ID") and os.environ.get("SIFT_API_HASH"))


async def _send(token, chat_id, filename, data, caption):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.types import DocumentAttributeFilename
    client = TelegramClient(StringSession(), int(os.environ["SIFT_API_ID"]),
                            os.environ["SIFT_API_HASH"])
    await client.start(bot_token=token)
    try:
        await client.send_file(chat_id, file=io.BytesIO(data), caption=caption or None,
                               attributes=[DocumentAttributeFilename(filename)])
    finally:
        await client.disconnect()


def send_media(token, chat_id, filename, data, caption=""):
    """Upload over MTProto. Raises when the credentials are not configured."""
    if not available():
        raise RuntimeError("MTProto credentials are not configured")
    asyncio.run(_send(token, chat_id, filename, data, caption))


async def _download(token, chat_id, message_id):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    client = TelegramClient(StringSession(), int(os.environ["SIFT_API_ID"]),
                            os.environ["SIFT_API_HASH"])
    await client.start(bot_token=token)
    try:
        message = await client.get_messages(chat_id, ids=message_id)
        if message is None or message.media is None:
            raise RuntimeError("no media on that message")
        buf = io.BytesIO()
        await client.download_media(message, file=buf)
        return buf.getvalue()
    finally:
        await client.disconnect()


def download_media(token, chat_id, message_id):
    """Download a message's media over MTProto, past the getFile cap."""
    if not available():
        raise RuntimeError("MTProto credentials are not configured")
    return asyncio.run(_download(token, chat_id, message_id))
