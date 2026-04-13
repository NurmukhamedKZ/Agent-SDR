from aiogram.fsm.state import State, StatesGroup


class ChannelPicker(StatesGroup):
    """FSM states for the interactive channel picker flow."""

    browsing = State()   # Showing paginated channel list
    searching = State()  # Waiting for user to type a search query
