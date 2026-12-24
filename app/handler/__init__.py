from aiogram import Router

from . import chat, client, connection, manager


def build_router() -> Router:
    root = Router(name="root")
    root.include_routers(manager.router, chat.router, client.router, connection.router)
    return root
