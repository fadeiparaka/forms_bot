from aiogram.fsm.state import State, StatesGroup


class AdminFlow(StatesGroup):
    upload = State()
    replace = State()
    user_lookup = State()
    create_desc = State()
    create_prize = State()
    edit_desc = State()
    edit_prize = State()
    delete_pick = State()
