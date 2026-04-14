"""
Streamlit UI for manually testing AI agent tools.
Run: uv run streamlit run tool_tester.py
"""
import asyncio
import streamlit as st
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl import types
from telethon.tl.functions.messages import GetRepliesRequest

from app.config import get_config

config = get_config()

st.set_page_config(page_title="Tool Tester", layout="wide")
st.title("Agent Tool Tester")
st.caption("Manually test each Telegram tool against a real account.")


# ── helpers ──────────────────────────────────────────────────────────────────

def make_client() -> TelegramClient:
    return TelegramClient(
        StringSession(config.telegram_session),
        config.telegram_api_id,
        config.telegram_api_hash,
    )


async def run_get_channels() -> list[str]:
    client = make_client()
    await client.connect()
    channels = []
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, "broadcast") and entity.broadcast:
                channels.append(
                    f"Channel: {dialog.name} | id: {entity.id}"
                )
    except Exception as e:
        channels.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return channels


async def run_get_groups() -> list[str]:
    client = make_client()
    await client.connect()
    groups = []
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, "megagroup") and entity.megagroup:
                groups.append(f"Supergroup: {dialog.name} | id: {entity.id}")
    except Exception as e:
        groups.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return groups


async def run_read_channel_posts(channel_id: int, limit: int) -> str:
    client = make_client()
    await client.connect()
    lines = []
    try:
        entity = await client.get_entity(types.PeerChannel(channel_id))
        posts = []
        async for msg in client.iter_messages(entity, limit=limit):
            posts.append(msg)

        for post in reversed(posts):
            lines.append(f"\n--- Post {post.id} [{post.date}] ---")
            lines.append(post.text or "(no text)")

            if not post.replies or post.replies.replies == 0:
                lines.append("  (no comments)")
                continue

            try:
                replies = await client(
                    GetRepliesRequest(
                        peer=entity,
                        msg_id=post.id,
                        offset_id=0,
                        offset_date=None,
                        add_offset=0,
                        limit=100,
                        max_id=0,
                        min_id=0,
                        hash=0,
                    )
                )
                lines.append(f"  {len(replies.messages)} comment(s):")
                for comment in replies.messages[::-1]:
                    text = comment.message or "(media/sticker)"
                    lines.append(f"  [{comment.date}] {comment.sender_id}: {text}")
            except Exception as e:
                lines.append(f"  (could not fetch comments: {e})")
    except Exception as e:
        lines.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(lines)


async def run_read_group_messages(group_id: int, limit: int) -> str:
    client = make_client()
    await client.connect()
    lines = []
    try:
        entity = await client.get_entity(types.PeerChannel(group_id))
        messages = []
        async for message in client.iter_messages(entity, limit=limit):
            messages.append(message)
        messages.reverse()
        for msg in messages:
            lines.append(f"[{msg.date}] {msg.sender_id}: {msg.text}")
    except Exception as e:
        lines.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(lines)


# ── UI ───────────────────────────────────────────────────────────────────────

tab1, tab2, tab3, tab4 = st.tabs(
    ["get_channels", "get_groups", "read_channel_posts", "read_group_messages"]
)

# ── Tab 1: get_channels ───────────────────────────────────────────────────────
with tab1:
    st.subheader("get_channels")
    st.markdown("Returns all broadcast channels the Telegram account follows.")
    if st.button("Run", key="btn_channels"):
        with st.spinner("Connecting to Telegram…"):
            result = asyncio.run(run_get_channels())
        st.success(f"{len(result)} channel(s) found")
        st.code("\n".join(result) if result else "(empty)")

# ── Tab 2: get_groups ─────────────────────────────────────────────────────────
with tab2:
    st.subheader("get_groups")
    st.markdown("Returns all supergroups (megagroups) the account is a member of.")
    if st.button("Run", key="btn_groups"):
        with st.spinner("Connecting to Telegram…"):
            result = asyncio.run(run_get_groups())
        st.success(f"{len(result)} group(s) found")
        st.code("\n".join(result) if result else "(empty)")

# ── Tab 3: read_channel_posts ─────────────────────────────────────────────────
with tab3:
    st.subheader("read_channel_posts")
    st.markdown("Fetches the last N posts **with comments** from a channel.")
    channel_id = st.number_input("channel_id (integer)", value=0, step=1, key="cid")
    limit = st.slider("limit (number of posts)", min_value=1, max_value=50, value=5, key="climit")
    if st.button("Run", key="btn_chan_posts"):
        if channel_id == 0:
            st.warning("Enter a valid channel_id first.")
        else:
            with st.spinner("Fetching posts…"):
                result = asyncio.run(run_read_channel_posts(int(channel_id), limit))
            st.text_area("Output", value=result, height=400)

# ── Tab 4: read_group_messages ────────────────────────────────────────────────
with tab4:
    st.subheader("read_group_messages")
    st.markdown("Fetches the last N messages from a supergroup.")
    group_id = st.number_input("group_id (integer)", value=0, step=1, key="gid")
    glimit = st.slider("limit (number of messages)", min_value=1, max_value=200, value=100, key="glimit")
    if st.button("Run", key="btn_group_msgs"):
        if group_id == 0:
            st.warning("Enter a valid group_id first.")
        else:
            with st.spinner("Fetching messages…"):
                result = asyncio.run(run_read_group_messages(int(group_id), glimit))
            st.text_area("Output", value=result, height=400)
