"""
Inline keyboard builder for the channel picker UI.

Layout (mimics Telegram's native channel chooser):

  ✅ Силиконовый Мешок
  ⬜ НейроПульс
  ⬜ theolefirenko
  ...
  ◀️  |  🔍 Поиск  |  ▶️
        💾 Сохранить
         ❌ Отмена

Callback data format (kept ≤ 64 bytes):
  cht:<idx>      — toggle channel at original-list index <idx>
  chp:<page>     — navigate to page <page>
  ch_search      — enter search mode
  ch_save        — persist selection
  ch_cancel      — discard and return
"""
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

PAGE_SIZE = 8


def channel_list_keyboard(
    channels: list[dict],
    page: int = 0,
    search: str = "",
) -> tuple[InlineKeyboardMarkup, int, int]:
    """
    Build the channel picker keyboard.

    Args:
        channels: Full list of dicts with keys ``username``, ``title``,
                  ``selected`` (bool). Index in this list is used as the
                  toggle callback payload.
        page:     Current page (0-based).
        search:   Active search filter (empty = no filter).

    Returns:
        (markup, clamped_page, total_pages)
    """
    # Apply search filter; keep original index for toggle callbacks.
    if search:
        q = search.lower()
        filtered: list[tuple[int, dict]] = [
            (i, ch)
            for i, ch in enumerate(channels)
            if q in ch["title"].lower() or q in (ch["username"] or "").lower()
        ]
    else:
        filtered = list(enumerate(channels))

    total_pages = max(1, (len(filtered) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)

    page_items = filtered[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

    builder = InlineKeyboardBuilder()

    # Channel toggle buttons — one per row
    for orig_idx, ch in page_items:
        mark = "✅" if ch["selected"] else "⬜"
        builder.button(
            text=f"{mark} {ch['title']}",
            callback_data=f"cht:{orig_idx}",
        )
    builder.adjust(1)

    # Navigation row
    nav_texts: list[str] = []
    nav_cbs: list[str] = []
    if page > 0:
        nav_texts.append("◀️")
        nav_cbs.append(f"chp:{page - 1}")
    nav_texts.append("🔍 Поиск")
    nav_cbs.append("ch_search")
    if page < total_pages - 1:
        nav_texts.append("▶️")
        nav_cbs.append(f"chp:{page + 1}")

    for text, cb in zip(nav_texts, nav_cbs):
        builder.button(text=text, callback_data=cb)
    builder.adjust(*([1] * len(page_items)), len(nav_texts))

    # Action buttons
    builder.button(text="💾 Сохранить", callback_data="ch_save")
    builder.button(text="❌ Отмена", callback_data="ch_cancel")
    builder.adjust(*([1] * len(page_items)), len(nav_texts), 2)

    return builder.as_markup(), page, total_pages
